"""文件记忆的授权、混合检索及版本写入。REST 和 MCP 共用本模块。"""

import base64
import hashlib
import json
import re
import threading
import time
import unicodedata
import uuid
from pathlib import Path

from . import file_ingest, file_store, project_spaces
from .errors import Problem, require
from .storage import insert_row

PREVIEW_SLOTS = threading.BoundedSemaphore(2)
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})

CURRENT = """files f JOIN file_versions v ON v.file_id=f.file_id AND v.version=f.latest"""
FIELDS = """f.owner,f.project,f.project_path,f.layer,f.latest,f.revision,f.updated_at,f.preview_shared,v.*,
    NOT EXISTS(SELECT 1 FROM file_chunks p WHERE p.file_id=v.file_id AND p.version=v.version
    AND p.vector IS NULL) AS indexed"""


def project_path(value):
    """逻辑路径只用于项目内定位。统一 Unicode 表示，拒绝含糊的空段、父目录和盘符。"""
    require(isinstance(value, str), "项目文件路径无效")
    path = unicodedata.normalize("NFC", value)
    require(
        0 < len(path) <= 512
        and not re.search(r'[\\:*?"<>|]', path)
        and all(not unicodedata.category(ch).startswith("C") for ch in path)
        and all(part not in ("", ".", "..") and part == part.strip() for part in path.split("/")),
        "项目文件路径必须为安全的相对路径",
    )
    return path


def archived_projects(c):
    """单独初始化文件库时还没有项目目录。宿主目录就绪后与项目空间共用归档规则。"""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='managed_project_spaces'").fetchone():
        return set()
    return project_spaces.archived_projects(c)


def scope(c, user, d, by_id=False):
    """项目共享必须显式指定项目。已撤销授权的作者也不能再读该项目内的私有文档。"""
    project = user.normalize_project(d.get("project"))
    require(not project or user.allowed(project), "项目未授权", 403)
    where = ["1=1"]
    args = []
    library = d.get("library")
    require(library in (None, "personal", "project"), "文件库无效")
    if library == "personal":
        where.append("f.project_path IS NULL")
    if library == "project":
        where.append("f.project_path IS NOT NULL")
    if d.get("project_path") is not None:
        where.append("f.project_path=?")
        args.append(project_path(d["project_path"]))
    archived = archived_projects(c) if project or user.admin else set()
    if project:
        where.append("f.project=?")
        args.append(project)
    if not user.admin:
        # 项目文件不随创建人出现在默认私有列表中。归档后保留原有个人文件访问规则。
        if not project or project in archived:
            where.append("f.project_path IS NULL")
        if not project and "*" not in user.projects:
            visible = "f.project IN (" + ",".join("?" for _ in range(1 + len(user.projects))) + ")"
            args.extend(["", *user.projects])
            if user.desktop_projects:
                # 与 Principal.allowed 的大小写敏感前缀一致，仍须满足下方的作者条件。
                visible += " OR f.project GLOB 'codex-local-*'"
            where.append("(" + visible + ")")
        grants = []
        if not user.reader:
            grants.append("f.owner=?")
            args.append(user.name)
        if project:
            grants.append("f.layer='project'")
        where.append("(" + (" OR ".join(grants) or "0") + ")")
    if by_id:
        require(isinstance(d.get("file_id"), str) and d["file_id"], "请指定文件 ID")
        where.append("f.file_id=?")
        args.append(d["file_id"])
    if d.get("layer") and not by_id:
        where.append("f.layer=?")
        args.append(d["layer"])
    if user.admin and d.get("agent"):
        where.append("f.owner=?")
        args.append(d["agent"])
    return " AND ".join(where), args, archived


def can_manage(user, row):
    """项目库原件和历史含其他作者上传的内容，创建人没有额外管理权限。"""
    return user.admin or (
        row["project_path"] is None and user.writable(row["project"]) and row["owner"] == user.name
    )


def can_write(user, row, archived):
    if row["project_path"] is None:
        return can_manage(user, row)
    return user.writable(row["project"]) and row["project"] not in archived


def is_image(row):
    """只允许已经通过文件上传校验的光栅图片进入预览流程。"""
    return Path(row["filename"]).suffix.lower() in IMAGE_EXTENSIONS


def metadata(user, row, archived=()):
    result = dict(row)
    result["keywords"] = json.loads(result["keywords"])
    result["library"] = "project" if row["project_path"] is not None else "personal"
    result["updated_by"] = row["updated_by"] or row["owner"]
    result["can_manage"] = can_manage(user, row)
    result["can_write"] = can_write(user, row, archived)
    result["can_preview"] = is_image(row) and (
        result["can_manage"]
        or (row["project_path"] is None and row["layer"] == "project"
            and bool(row["preview_shared"]) and row["version"] == row["latest"])
    )
    result["untrusted"] = True
    if not (result["can_manage"] or result["can_write"]):
        for key in ("sha256", "revision", "latest"):
            result.pop(key, None)
    return result


def one(c, user, d, write=False):
    """对文件 ID 的直接访问和下载也走相同权限条件，写操作额外核对当前修订号。"""
    cond, args, archived = scope(c, user, d, True)
    row = c.execute(f"SELECT {FIELDS} FROM {CURRENT} WHERE {cond}", args).fetchone()
    require(row and (not write or can_write(user, row, archived)), "文件不存在或无权限", 404)
    if write:
        require(row["revision"] == d.get("expected_revision"), "文件已变更，请重新读取", 409)
    return row


def page(d, default=24):
    return max(1, min(60, int(d.get("limit", default)))), max(0, int(d.get("offset", 0)))


def listing(c, user, d):
    cond, args, archived = scope(c, user, d)
    total = c.execute(f"SELECT count(*) FROM {CURRENT} WHERE {cond}", args).fetchone()[0]
    rows = c.execute(
        f"""SELECT {FIELDS} FROM {CURRENT} WHERE {cond}
        ORDER BY f.updated_at DESC,f.file_id LIMIT ? OFFSET ?""",
        [*args, *page(d)],
    )
    return {"ok": True, "total": total, "files": [metadata(user, row, archived) for row in rows]}


def search(c, user, d, encoder, query_vectors=None):
    """先限定可见的当前版本，再合并文件名、精确正文和本地向量。每份文件返回最佳证据。"""
    q = d.get("q", "").strip()
    require(0 < len(q) <= 2000, "请填写检索内容")
    cond, args, archived = scope(c, user, d)
    vectors = encoder.embed([q]) if query_vectors is None else query_vectors
    # sqlite-vec 标量距离只在授权分块内计算，避免未授权文档挤占排名。
    sql = f"""WITH matches AS MATERIALIZED (
        SELECT f.file_id,b.position,b.location,b.text,
          instr(lower(b.text),lower(?))>0 AS exact,
          instr(lower(v.filename),lower(?))>0 AS named,
          CASE WHEN b.vector IS NOT NULL AND ? IS NOT NULL
            THEN vec_distance_cosine(b.vector,?) ELSE 2 END AS distance
        FROM {CURRENT} JOIN file_chunks b ON b.file_id=f.file_id AND b.version=f.latest
        WHERE {cond}
    ), ranked AS (
        SELECT *,row_number() OVER(PARTITION BY file_id ORDER BY exact DESC,distance,position) AS rn
        FROM matches WHERE exact OR named OR distance<=0.39
    )
    SELECT {FIELDS},r.position,r.location,r.text,r.exact,r.named,r.distance,count(*) OVER() AS total
    FROM {CURRENT} JOIN ranked r ON f.file_id=r.file_id
    WHERE rn=1 ORDER BY exact DESC,named DESC,distance,v.importance DESC,f.file_id LIMIT ? OFFSET ?"""
    vector = vectors[0] if vectors else None
    limit, offset = page(d, 8)
    params = [q, q, vector, vector, *args]
    rows = c.execute(sql, [*params, limit, offset]).fetchall()
    # 窗口计数需要至少一行。仅空的后续页用相同授权与匹配条件取回总量。
    first = rows[0] if rows else None
    if first is None and offset:
        first = c.execute(sql, [*params, 1, 0]).fetchone()
    items = []
    for row in rows:
        item = metadata(user, row, archived)
        item.pop("total")
        item["match"] = "正文" if item.pop("exact") else "文件名" if item["named"] else "语义"
        item.pop("named")
        item["excerpt"] = item.pop("text")
        items.append(item)
    return {
        "ok": True,
        "files": items,
        "total": first["total"] if first else 0,
        "vector_ready": bool(vectors),
    }


def read(c, user, d, base):
    """预览不持有原件锁进行耗时渲染。渲染前后复核身份和版本。"""
    if d.get("document_preview") != "1":
        return _read(c, user, d, base)
    number = int(d.get("preview_page", 1))
    require(1 <= number <= 120, "页码超出范围")
    with file_store.OBJECTS_LOCK:
        result = _read(c, user, dict(d, include_original=False, include_preview=False), base)
        meta = result["file"]
        require(meta["can_manage"], "无权预览文档原件", 403)
        ext = Path(meta["filename"]).suffix.lower().lstrip(".")
        require(ext in ("pdf", "doc", "docx", "xls", "xlsx"), "暂不支持此文档")
        raw = file_store.original(base, meta["sha256"])
    require(PREVIEW_SLOTS.acquire(blocking=False), "预览繁忙，请稍后重试", 429)
    try:
        result["document"] = file_ingest.parse(raw, f"preview:{ext}:{number}")
    finally:
        PREVIEW_SLOTS.release()
    current = one(c, user, d)
    require(can_manage(user, current) and current["revision"] == meta["revision"], "文件已变化，请重新打开", 409)
    return result


def _read(c, user, d, base):
    """仅文件管理者可读历史和原件。个人库共享图片可单独开放当前版本预览。"""
    with file_store.OBJECTS_LOCK:
        current = one(c, user, d)
        manage = can_manage(user, current)
        version = int(d.get("version", current["latest"]))
        file_id = current["file_id"]
        row = current
        if version != current["latest"]:
            require(manage, "历史版本不可见", 404)
            row = c.execute(
                f"""SELECT {FIELDS} FROM files f JOIN file_versions v USING(file_id)
                WHERE f.file_id=? AND v.version=?""",
                (file_id, version),
            ).fetchone()
            require(row, "版本不存在", 404)
        versions = []
        if manage:
            versions = [
                dict(r)
                for r in c.execute(
                    """SELECT version,filename,size,created_at,coalesce(updated_by,?) AS updated_by FROM file_versions
                WHERE file_id=? ORDER BY version DESC""",
                    (current["owner"], file_id),
                )
            ]
        rows = c.execute(
            """SELECT position,location,text FROM file_chunks
            WHERE file_id=? AND version=? ORDER BY position LIMIT ? OFFSET ?""",
            (file_id, version, *page(d, 8)),
        )
        result = {
            "ok": True,
            "file": metadata(user, row, archived_projects(c) if user.admin else ()),
            "versions": versions,
            "chunks": [dict(r) for r in rows],
        }
        if version != current["latest"] and row["project_path"] is None:
            result["file"]["layer"] = "agent"
        if d.get("include_original") in (True, "1", "true"):
            require(manage, "无权读取文件原件", 403)
            result["content_base64"] = base64.b64encode(file_store.original(base, row["sha256"])).decode()
        elif d.get("include_preview") in (True, "1", "true"):
            require(result["file"]["can_preview"], "无权预览原图", 403)
            result["content_base64"] = base64.b64encode(file_store.original(base, row["sha256"])).decode()
        return result


def duplicate(c, owner, project, digest, file_id):
    """仅在同作者同项目内去重，绝不通过重复提示透露他人的文件。"""
    row = c.execute(
        f"""SELECT {FIELDS} FROM {CURRENT}
        WHERE f.project_path IS NULL AND f.owner=? AND f.project=? AND v.sha256=?
        ORDER BY (f.file_id=?) DESC,f.file_id LIMIT 1""",
        (owner, project, digest, file_id),
    ).fetchone()
    require(not row or not file_id or file_id == row["file_id"], "该内容已属于当前项目的另一份文件", 409)
    return row


def historical_upload(c, current, version, base):
    """从指定文件的历史记录取得原件，重新校验摘要，再走常规解析和提交。"""
    require(type(version) is int and 0 < version < current["latest"], "请选择历史版本")
    with file_store.OBJECTS_LOCK:
        old = c.execute(
            "SELECT filename,sha256 FROM file_versions WHERE file_id=? AND version=?",
            (current["file_id"], version),
        ).fetchone()
        require(old, "历史版本不存在", 404)
        name = old["filename"]
        raw = file_store.original(base, old["sha256"])
        return name, Path(name).suffix[1:].lower(), raw, old["sha256"]


def upload(c, user, d, encoder, base, *, restore=False):
    """解析和推理不占用数据库写锁。提交前在同一事务内复核项目、路径和修订号。"""
    project = user.normalize_project(d.get("project"))
    require(user.writable(project), "项目没有写权限", 403)
    require(not project or user.allowed(project), "项目未授权", 403)
    file_id = d.get("file_id")
    owner = user.name
    require(not d.get("agent") or d["agent"] == owner, "上传者由凭据确定", 403)
    source = d.get("source_id")
    library = d.get("library", "project" if restore else "personal")
    require(library in ("personal", "project"), "文件库无效")
    if restore:
        require(user.admin, "仅管理员可以恢复项目文件", 403)
        require(library == "project" and file_id, "请指定项目库文件")
    if library == "project":
        require(
            isinstance(d.get("project"), str)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", project)
            and project != project_spaces.PERSONAL,
            "请指定有效项目",
        )
        require(project not in archived_projects(c), "归档项目不可写入", 409)
        require(source is None, "项目库不支持来源标识")
        require(d.get("layer", "project") == "project", "项目库文件不能设为私有")
        require(file_id or "expected_revision" not in d, "更新项目文件需要文件 ID", 409)
        requested = "project"
    else:
        require(d.get("project_path") is None, "请指定项目文件库")
        requested = d.get("layer", "agent")
        require(requested in ("agent", "project"), "仅支持私有或项目共享")
    # 即使管理员提供了另一文件库的 ID，也不能隐式转换归属。
    d = dict(d, library=library)
    source_key = None
    if source is not None:
        require(
            isinstance(source, str) and 0 < len(source.strip()) <= 256 and not file_id,
            "使用稳定来源标识时请勿同时指定文件 ID",
        )
        source_key = hashlib.sha256(source.encode()).hexdigest()
    if file_id:
        current = one(c, user, d, True)
        owner, project = current["owner"], current["project"]
    require(requested != "project" or project, "共享需要指定项目")
    require(file_ingest.INGEST_LOCK.acquire(blocking=False), "正在解析其他文件，请稍后重试", 429)
    try:
        if restore:
            name, ext, raw, digest = historical_upload(c, current, d.get("version"), base)
        else:
            name, ext, raw, digest = file_ingest.decode(d)
        path = None
        if library == "project":
            name = unicodedata.normalize("NFC", name)
            path = project_path(d.get("project_path", current["project_path"] if file_id else name))
            require(path.rsplit("/", 1)[-1] == name, "项目路径末段必须与文件名一致")
        with file_store.OBJECTS_LOCK:
            if source_key:
                # 稳定来源仅在同一作者和项目下关联。迟到的重复事件不能覆盖新版本。
                current = c.execute(
                    f"""SELECT {FIELDS} FROM {CURRENT}
                        WHERE f.project_path IS NULL AND f.owner=? AND f.project=? AND f.source_key=?""",
                    (owner, project, source_key),
                ).fetchone()
                if current:
                    file_id = current["file_id"]
                    if c.execute(
                        "SELECT 1 FROM file_versions WHERE file_id=? AND sha256=?", (file_id, digest)
                    ).fetchone():
                        # 重传的字节已通过哈希校验，先修复缺失原件再确认重复。
                        file_store.put(base, digest, raw, repair=True)
                        return {
                            "ok": True,
                            "duplicate": True,
                            "source_duplicate": True,
                            # 回执保留客户端使用的别名，file.project 仍是授权后的实际项目。
                            "source_project": str(d.get("project") or "").strip(),
                            "file": metadata(user, current),
                        }
                    d = dict(d, file_id=file_id, expected_revision=current["revision"])
            elif path is None:
                # 个人库按作者、项目和内容摘要去重。项目库按路径定位，允许不同路径引用相同字节。
                found = duplicate(c, owner, project, digest, file_id)
                if found:
                    file_store.put(base, digest, raw, repair=True)
                    return {"ok": True, "duplicate": True, "file": metadata(user, found)}
        # 项目库的目录名也会共享，须和正文一起检查。命中限制时拒绝发布，个人库则转为私有。
        fields, parts = file_ingest.analyze(encoder, path or name, raw, ext)
        require(path is None or not fields["blocked"], "含隐私风险或不支持项目共享", 403)
        layer = "agent" if fields["blocked"] else requested
        now = int(time.time())
        revision = uuid.uuid4().hex
        with file_store.OBJECTS_LOCK, c:
            c.execute("BEGIN IMMEDIATE")
            if file_id:
                current = one(c, user, d, True)
            if path is not None:
                require(project not in archived_projects(c), "归档项目不可写入", 409)
                if not file_id:
                    current = c.execute(
                        f"SELECT {FIELDS} FROM {CURRENT} WHERE f.project=? AND f.project_path=?",
                        (project, path),
                    ).fetchone()
                if current and current["sha256"] == digest and not restore:
                    file_store.put(base, digest, raw, repair=True)
                    return {"ok": True, "duplicate": True, "file": metadata(user, current)}
                require(file_id or not current, "项目路径已存在，请提供文件 ID 和当前修订号", 409)
            if file_id:
                version = current["latest"] + 1
                c.execute(
                    "UPDATE files SET latest=?,revision=?,layer=?,updated_at=?,preview_shared=0 WHERE file_id=?",
                    (version, revision, layer, now, file_id),
                )
            else:
                file_id = uuid.uuid4().hex
                version = 1
                c.execute(
                    """INSERT INTO files(file_id,owner,project,project_path,layer,latest,revision,updated_at,source_key)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (file_id, owner, project, path, layer, version, revision, now, source_key),
                )
            insert_row(
                c,
                "file_versions",
                dict(
                    fields,
                    file_id=file_id,
                    version=version,
                    filename=name,
                    sha256=digest,
                    size=len(raw),
                    created_at=now,
                    updated_by=user.name,
                ),
            )
            c.executemany(
                "INSERT INTO file_chunks VALUES(?,?,?,?,?,?)",
                [(file_id, version, i, *part) for i, part in enumerate(parts)],
            )
            file_store.put(base, digest, raw)
            result = metadata(user, one(c, user, {"file_id": file_id, "project": project}))
        return {"ok": True, "duplicate": False, "file": result}
    finally:
        file_ingest.INGEST_LOCK.release()


def change(c, user, d, base, delete):
    """共享只作用于本版。删除级联移除全部版本和向量，随后按引用清理原件。"""
    with file_store.OBJECTS_LOCK:
        with c:
            c.execute("BEGIN IMMEDIATE")
            row = one(c, user, d, True)
            file_id = row["file_id"]
            if row["project_path"] is not None:
                require(delete, "项目文件的共享范围不可修改", 403)
                require(user.admin, "仅管理员可以删除项目文件", 403)
            if delete:
                hashes = [
                    r[0] for r in c.execute("SELECT sha256 FROM file_versions WHERE file_id=?", (file_id,))
                ]
                c.execute("DELETE FROM files WHERE file_id=?", (file_id,))
            else:
                layer = d["layer"]
                require(layer in ("agent", "project"), "仅支持私有或项目共享")
                if layer == "project":
                    require(row["project"], "请在指定项目下上传")
                    require(not row["blocked"], "含隐私风险或不支持共享，请先上传脱敏新版", 403)
                preview_shared = d.get("share_preview", False)
                require(isinstance(preview_shared, bool), "原图预览权限必须为布尔值")
                require(not preview_shared or (layer == "project" and is_image(row)),
                        "仅项目共享图片可开放原图预览")
                c.execute(
                    "UPDATE files SET layer=?,preview_shared=?,revision=?,updated_at=unixepoch() WHERE file_id=?",
                    (layer, preview_shared, uuid.uuid4().hex, file_id),
                )
                return {"ok": True, "file": metadata(user, one(c, user, d))}
        file_store.collect(c, base, set(hashes))
        return {"ok": True, "deleted_versions": len(hashes)}


def dispatch(c, user, op, d, encoder, base):
    if op == "file_list":
        return listing(c, user, d)
    if op == "file_read":
        return read(c, user, d, base)
    if op == "file_search":
        return search(c, user, d, encoder)
    require(not user.reader, "只读凭据不能管理文件", 403)
    if op in ("file_upload", "file_restore"):
        return upload(c, user, d, encoder, base, restore=op == "file_restore")
    if op in ("file_update", "file_delete"):
        return change(c, user, d, base, op == "file_delete")
    raise Problem("接口不存在", 404)
