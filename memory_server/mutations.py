"""写入和版本变更。所有调用方共用相同的授权检查、去重和事务边界。"""

import time
from contextlib import nullcontext

import memory_policy as policy

from . import storage
from .access import ACTIVE, suggest
from .errors import Problem, require
from .queries import hints
from .records import FIELDS, prepare, revision, row_out, scope_id


def mutate(c, user, action, d, encoder):
    """交接强制使用项目层，普通新增和变更各自管理事务。"""
    require(not user.reader, "旧共享凭据仅支持读取，请切换专用凭据", 403)
    if action == "handoff":
        require(d.get("project"), "交接必须指定项目")
        d = dict(d, layer="project", tags=["handoff"] + list(d.get("tags", [])))
        action = "write"
    if action == "write":
        return _create(c, user, d, encoder)
    return _change(c, user, action, d, encoder)


def _create(c, user, d, encoder):
    """先确定可见范围再去重和落库，钩子调用沿用外部事务。"""
    row = prepare(d, user)
    # 统一标签大小写及空白；自动补充的标签只用于派生索引。
    row["tags"] = policy.normalize_tags(row["tags"])
    # 自动提取的分类只参与索引与召回，永不根据正文推断新的共享权限。
    auto_tags = policy.tags_for(row)
    category = row["project"] or suggest(row["content"], user.aliases)
    vectors = encoder.encode(row)
    # 在相似提示、去重、入库和变更通知之前完成收窄，避免先共享后修正。
    encoder.refine_new_memory(row, d, vectors)
    similar = hints(c, row, vectors[0]) if vectors else []
    now = int(time.time())
    # 钩子已开启事务时由外层同时提交成果、任务引用与变更事件。
    with nullcontext() if c.in_transaction else c:
        if not c.in_transaction:
            c.execute("BEGIN IMMEDIATE")
        existing = storage.duplicate(c, row)
        if existing:
            # 同一作者再次提交冷藏正文时复用编号，保留人工设置；旧整理批次随版本失效。
            if existing["agent"] == user.name and c.execute(
                "SELECT 1 FROM org_live WHERE mid=? AND state='cold'", (existing["id"],)
            ).fetchone():
                mid = existing["id"]
                c.execute("UPDATE memories SET generation=generation+1,updated_at=unixepoch() WHERE id=?", (mid,))
                c.execute("UPDATE indexed SET generation=generation+1 WHERE mid=?", (mid,))
                current = c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
                return {"ok": True, "reactivated": True, "memory": row_out(current)}
            return {
                "ok": True,
                "duplicate": True,
                "memory": row_out(existing),
                "metadata_changed": False,
            }
        mid = storage.insert_row(c, "memories", dict(row, created_at=now, updated_at=now))
        storage.index(c, mid, vectors)
        item = row_out(c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone())
    return {
        "ok": True,
        "memory": item,
        "similar": similar,
        "suggested_project": "" if row["project"] else category,
        "classification": category,
        "auto_tags": auto_tags,
    }


def _change(c, user, action, d, encoder):
    """事务前执行耗时的向量计算，持有写锁后再次校验版本与归属。"""
    if action == "supersede":
        d = dict(d, id=d["old_id"])
    deleted = int(action == "restore")
    old = user.own(c, d, deleted)
    if action == "update" or "expected_revision" in d:
        require(d.get("expected_revision") == revision(old), "记忆已更新，请重新加载", 409)
    row = dict(old)
    vectors = None
    if action == "update":
        row = prepare(d, user, old)
        if "tags" in d:
            row["tags"] = policy.normalize_tags(row["tags"])
        require(
            scope_id(old) == scope_id(row)
            or (
                old["superseded_by"] is None
                and not c.execute("SELECT 1 FROM memories WHERE superseded_by=?", (old["id"],)).fetchone()
            ),
            "有替代关系的记忆不能变更所属范围",
            409,
        )
        if row["content"] != old["content"] or row["tags"] != old["tags"]:
            vectors = encoder.encode(row)
    elif action == "restore":
        row["deleted"] = 0
        vectors = encoder.encode(row)
    elif action == "delete":
        row["deleted"] = 1
    elif action == "pin":
        row["pinned"] = int(bool(d.get("pinned", True)))
    elif action != "supersede":
        raise Problem("未知操作")
    mid = old["id"]
    with c:
        c.execute("BEGIN IMMEDIATE")
        current = user.own(c, d, deleted)
        require(revision(current) == revision(old), "记忆已更新", 409)
        if action == "supersede":
            target = c.execute(
                f"SELECT * FROM memories m WHERE {ACTIVE} AND m.id=?", (int(d["new_id"]),)
            ).fetchone()
            require(
                target
                and target["id"] != mid
                and scope_id(target) == scope_id(old)
                and not old["pinned"]
                and old["superseded_by"] is None
                and (not old["expires_at"] or old["expires_at"] > time.time()),
                "替代目标无效、跨范围或旧记录置顶",
                409,
            )
            row["superseded_by"] = target["id"]
        if action in ("restore", "update"):
            require(not storage.duplicate(c, row, mid), "范围内已有相同内容", 409)
        if action == "update" and scope_id(old) != scope_id(row):
            require(
                not c.execute("SELECT 1 FROM memories WHERE superseded_by=?", (mid,)).fetchone(),
                "存在历史关联",
                409,
            )
        keys = FIELDS + ("content_digest", "deleted", "superseded_by")
        c.execute(
            "UPDATE memories SET "
            + ",".join(k + "=?" for k in keys)
            + ",generation=generation+1,updated_at=unixepoch() WHERE id=?",
            [*(row[k] for k in keys), mid],
        )
        if row["deleted"]:
            storage.clear_index(c, mid)
        elif vectors is not None:
            storage.index(c, mid, vectors)
        else:
            c.execute("UPDATE indexed SET generation=generation+1 WHERE mid=?", (mid,))
        result = row_out(c.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone())
    return {"ok": True, "deleted": row["deleted"], "memory": result}
