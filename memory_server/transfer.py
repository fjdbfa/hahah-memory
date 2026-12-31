"""整库 JSON 导入导出。保留历史和替代关系，导入时先验证再整批提交。"""

import struct
import tempfile
import time

from .errors import Problem, require
from .records import VERSIONED, prepare, row_out, scope_id
from .storage import duplicate, index, insert_row


def _parse_item(item, user, schema, now):
    require(isinstance(item, dict))
    if schema != 5 and item.get("project") and item.get("layer") != "public":
        item = dict(item, layer="project")
    r = prepare(item, user, importing=True)
    for k, default in (
        ("created_at", now),
        ("updated_at", now),
        ("last_accessed_at", None),
        ("access_count", 0),
        ("generation", 1),
        ("deleted", 0),
        ("superseded_by", None),
    ):
        v = item.get(k, default)
        require(isinstance(v, int) or (v is None and default is None), "无效时间或状态")
        r[k] = v
    require(r["deleted"] in (0, 1) and r["generation"] > 0 and r["access_count"] >= 0)
    return r


def export_json(c):
    # 单一读快照，包含回收站、历史和替代关系，密钥不参与导出
    c.execute("BEGIN")
    memories = [row_out(r) for r in c.execute("SELECT * FROM memories ORDER BY id")]
    versions = [
        dict(row_out(r), archived_at=r["archived_at"])
        for r in c.execute("SELECT * FROM memory_versions ORDER BY rowid")
    ]
    return {
        "ok": True,
        "schema": 5,
        "count": len(memories),
        "exported_at": int(time.time()),
        "memories": memories,
        "versions": versions,
    }


def _parse_snapshot(user, d):
    """解析记录并检查替代链和历史引用，禁止跨作用域关联。"""
    items = d["memories"]
    versions = d.get("versions", [])
    require(
        isinstance(items, list) and isinstance(versions, list) and len(items) + len(versions) <= 50000,
        "导入条数超限",
    )
    now = int(time.time())

    def parse(item):
        return _parse_item(item, user, d.get("schema"), now)

    ids = [int(item.get("id", -(i + 1))) for i, item in enumerate(items)]
    require(len(set(ids)) == len(ids), "重复的来源 ID")
    records = dict(zip(ids, map(parse, items)))
    archived = [(int(x["id"]), int(x["archived_at"]), parse(x)) for x in versions]
    for rid, r in records.items():
        seen = {rid}
        while r["superseded_by"] is not None:
            ref = r["superseded_by"]
            require(
                ref in records and ref not in seen and scope_id(records[ref]) == scope_id(r), "无效替代链"
            )
            seen.add(ref)
            r = records[ref]
    require(all(i in records for i, _, _ in archived), "历史记录缺少主记录")
    return records, archived


def _check_conflicts(c, records, schema):
    """区分原样重放与 ID/内容冲突，共用于预览和正式导入。"""
    existing = {r["id"]: r for r in c.execute("SELECT * FROM memories")}
    # 同一导入批次的可见正文也参与查重。旧格式用来源映射保留替代链指向。
    skipped = set()
    pending = {}
    resolved = {}
    aliases = {}
    now = int(time.time())
    for i, r in records.items():
        if i in existing and all(existing[i][k] == r[k] for k in VERSIONED):
            skipped.add(i)
            continue
        if i in existing and schema == 5:
            raise Problem("目标 ID 与现存数据冲突，已取消整批导入", 409)
        if (r["deleted"] or r["superseded_by"] is not None
                or (r["expires_at"] is not None and r["expires_at"] <= now)):
            continue
        key = (scope_id(r), r["content_digest"], r["content"])
        match = duplicate(c, r)
        if match or key in pending:
            require(schema != 5, "目标库或快照中已存在同范围记忆", 409)
            skipped.add(i)
            if match:
                resolved[i] = match["id"]
            else:
                aliases[i] = pending[key]
        else:
            pending[key] = i
    return existing, skipped, resolved, aliases


def _id_mapping(records, existing, skipped):
    """为旧格式记录分配可用编号，相同记录沿用已有编号。"""
    mapping = {i: i for i in skipped}
    # 版本 5 保留原 ID；旧 JSON 合并时为冲突的 ID 重新分配编号
    top = max([0, *existing, *records])
    for i in records:
        if i not in skipped:
            if i <= 0 or i in existing:
                top += 1
                mapping[i] = top
            else:
                mapping[i] = i
    return mapping


def import_json(c, user, d, base, encoder):
    """先验证完整快照，预览不计算向量。实际写入前在同一事务中重验业务版本。"""
    records, archived = _parse_snapshot(user, d)
    existing, skipped, resolved, aliases = _check_conflicts(c, records, d.get("schema"))
    if d.get("dry_run"):
        return {
            "ok": True,
            "added": len(records) - len(skipped),
            "skipped": len(skipped),
            "versions": len(archived),
        }
    # 允许并发访问计数变化，但写入前必须重验全部业务版本。
    generations = {i: r["generation"] for i, r in existing.items()}
    # 在写锁外分批计算。临时文件仅存向量，退出自动清理。
    with tempfile.TemporaryFile(dir=base) as cache:
        for i, r in records.items():
            if i not in skipped and not r["deleted"]:
                vs = encoder.encode(r)
                cache.write(struct.pack("<I", len(vs)))
                cache.writelines(vs)
        cache.seek(0)
        with c:
            c.execute("BEGIN IMMEDIATE")
            require(
                dict(c.execute("SELECT id,generation FROM memories")) == generations,
                "导入时数据已变化，请重试",
                409,
            )
            require(
                not existing
                or all(i in skipped or i not in existing for i in records)
                or d.get("schema") != 5
            )
            mapping = _id_mapping(records, existing, skipped)
            mapping.update(resolved)
            mapping.update({i: mapping[source] for i, source in aliases.items()})

            def remap(i, r):
                return dict(
                    r,
                    id=mapping[i],
                    superseded_by=mapping[r["superseded_by"]] if r["superseded_by"] is not None else None,
                )

            for i, r in records.items():
                if i in skipped:
                    continue
                mid = insert_row(c, "memories", remap(i, r))
                if not r["deleted"]:
                    n = struct.unpack("<I", cache.read(4))[0]
                    index(c, mid, [cache.read(2048) for _ in range(n)])
            for i, ts, r in archived:
                if i not in skipped:
                    insert_row(c, "memory_versions", dict(remap(i, r), archived_at=ts))
    return {"ok": True, "added": len(records) - len(skipped), "skipped": len(skipped)}
