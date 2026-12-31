"""连接、原有迁移流程、向量索引与备份。连接和路径由启动入口提供。"""

import os
import re
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import date

import memory_hooks as hooks
import memory_jobs as jobs

from .access import ACTIVE
from .errors import require
from .file_store import backup_objects
from .records import VERSIONED, digest, scope_id


def connect(path):
    """仅在打开服务连接时加载扩展，便于脱离运行环境验证纯逻辑。"""
    import sqlite_vec

    conn = sqlite3.connect(path, timeout=15, uri=True)
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def create_base(c):
    """新安装建立基础表，随后与旧库共用一条迁移路径。"""
    c.execute("""CREATE TABLE memories(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT NOT NULL DEFAULT 'unknown', content TEXT NOT NULL,
        tags TEXT NOT NULL DEFAULT '', hash TEXT UNIQUE, created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
        importance REAL NOT NULL DEFAULT 0.5, access_count INTEGER NOT NULL DEFAULT 0,
        last_accessed_at INTEGER, superseded_by INTEGER, expires_at INTEGER,
        pinned INTEGER NOT NULL DEFAULT 0, layer TEXT NOT NULL DEFAULT 'agent',
        project TEXT NOT NULL DEFAULT '')""")
    c.execute("CREATE INDEX idx_mem_agent ON memories(agent,deleted,id DESC)")
    c.execute(
        "CREATE TABLE memory_versions AS SELECT *,CAST(NULL AS INTEGER) AS archived_at FROM memories WHERE 0"
    )
    c.execute("CREATE INDEX memory_versions_id ON memory_versions(id,archived_at)")
    c.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(content,tags,agent,tokenize='trigram')")
    c.execute("""CREATE TRIGGER memory_fts_insert AFTER INSERT ON memories BEGIN
        INSERT INTO memory_fts(rowid,content,tags,agent) VALUES(new.id,new.content,new.tags,new.agent); END""")
    c.execute("CREATE VIRTUAL TABLE vec_mem USING vec0(embedding float[512] distance_metric=cosine)")


def migrate(db):
    """保留已有版本迁移步骤，单独初始化可撤销的整理状态表。"""
    _migrate_base(db)
    with closing(db()) as connection:
        jobs.initialize(connection)
        hooks.initialize(connection)


def _migrate_base(db):
    # 旧库升级前应备份，迁移保留原始行、主键和历史快照。
    with closing(db()) as c, c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("BEGIN IMMEDIATE")
        version = c.execute("PRAGMA user_version").fetchone()[0]
        if version == 5:
            return
        require(version == 0, "不支持的数据库版本")
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'").fetchone():
            create_base(c)
        for name in ("memories", "memory_versions"):
            cols = {r[1] for r in c.execute("pragma table_info(" + name + ")")}
            for key, definition in {
                "layer": "TEXT NOT NULL DEFAULT 'agent'",
                "project": "TEXT NOT NULL DEFAULT ''",
                "session_id": "TEXT NOT NULL DEFAULT ''",
                "generation": "INTEGER NOT NULL DEFAULT 1",
                "content_digest": "TEXT",
            }.items():
                if key not in cols:
                    c.execute(f"ALTER TABLE {name} ADD COLUMN {key} {definition}")
        c.execute("DROP TRIGGER IF EXISTS memory_fts_update")
        c.execute("UPDATE memories SET layer='project' WHERE layer='agent' AND project<>''")
        cols = [r[1] for r in c.execute("pragma table_info(memories)")]
        c.execute(
            "CREATE TRIGGER v5_history BEFORE UPDATE OF "
            + ",".join(VERSIONED)
            + " ON memories BEGIN INSERT INTO memory_versions("
            + ",".join(cols)
            + ",archived_at) VALUES("
            + ",".join("old." + k for k in cols)
            + ",unixepoch()); END"
        )
        c.execute("""CREATE TRIGGER memory_fts_update AFTER UPDATE OF content,tags,agent ON memories BEGIN
                     DELETE FROM memory_fts WHERE rowid=old.id;
                     INSERT INTO memory_fts(rowid,content,tags,agent) VALUES(new.id,new.content,new.tags,new.agent); END""")
        c.execute(
            "CREATE INDEX idx_scope ON memories(layer,project,agent,deleted,superseded_by,expires_at)"
        )
        c.execute("CREATE INDEX idx_uniq_content ON memories(content_digest,deleted)")
        c.execute(
            "CREATE TABLE chunks(id INTEGER PRIMARY KEY,mid INTEGER NOT NULL REFERENCES memories(id),pos INTEGER,UNIQUE(mid,pos))"
        )
        c.execute("CREATE VIRTUAL TABLE chunk_vec USING vec0(embedding float[512] distance_metric=cosine)")
        c.execute("CREATE TABLE indexed(mid INTEGER PRIMARY KEY,generation INTEGER NOT NULL)")
        for row in c.execute("SELECT id,content FROM memories").fetchall():
            c.execute(
                "UPDATE memories SET content_digest=? WHERE id=?", (digest(row["content"]), row["id"])
            )
        c.execute("PRAGMA user_version=5")


def clear_index(c, mid):
    c.execute("DELETE FROM vec_mem WHERE rowid=?", (mid,))
    for r in c.execute("SELECT id FROM chunks WHERE mid=?", (mid,)).fetchall():
        c.execute("DELETE FROM chunk_vec WHERE rowid=?", (r[0],))
    c.execute("DELETE FROM chunks WHERE mid=?", (mid,))
    c.execute("DELETE FROM indexed WHERE mid=?", (mid,))


def index(c, mid, vectors):
    clear_index(c, mid)
    if not vectors:
        # 正文更新后不可继续使用旧向量。维护任务按缺失索引补算。
        return
    c.execute("INSERT INTO vec_mem(rowid,embedding) VALUES(?,?)", (mid, vectors[0]))
    for pos, v in enumerate(vectors[1:]):
        cid = c.execute("INSERT INTO chunks(mid,pos) VALUES(?,?)", (mid, pos)).lastrowid
        c.execute("INSERT INTO chunk_vec(rowid,embedding) VALUES(?,?)", (cid, v))
    c.execute("INSERT INTO indexed SELECT id,generation FROM memories WHERE id=?", (mid,))


def backfill(db, encode):
    updated = 0
    with closing(db()) as c:
        missing = c.execute("""SELECT m.* FROM memories m LEFT JOIN indexed i ON i.mid=m.id
           LEFT JOIN vec_mem v ON v.rowid=m.id WHERE m.deleted=0 AND
           (v.rowid IS NULL OR i.mid IS NULL OR i.generation<>m.generation)""").fetchall()
        for row in missing:
            vectors = encode(row)
            if not vectors:
                break
            with c:
                c.execute("BEGIN IMMEDIATE")
                if c.execute(
                    "SELECT id FROM memories WHERE id=? AND generation=? AND deleted=0",
                    (row["id"], row["generation"]),
                ).fetchone():
                    index(c, row["id"], vectors)
                    updated += 1
    return updated


def duplicate(c, r, exclude=0):
    for item in c.execute(
        f"SELECT * FROM memories m WHERE {ACTIVE} AND content_digest=? AND id<>?",
        (r["content_digest"], exclude),
    ):
        if scope_id(item) == scope_id(r) and item["content"] == r["content"]:
            return item


def insert_row(c, table, data):
    # 字段仅来自固定白名单
    return c.execute(
        f"INSERT INTO {table}(" + ",".join(data) + ") VALUES(" + ",".join("?" * len(data)) + ")",
        list(data.values()),
    ).lastrowid


def backup(base, db):
    folder = base / "backups"
    folder.mkdir(exist_ok=True, mode=0o700)
    target = folder / f"v5-{date.today()}.db"
    if not target.exists():
        temp = folder / (uuid.uuid4().hex + ".pending")
        try:
            with closing(db()) as src, closing(sqlite3.connect(temp)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                require(dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "备份校验失败")
            backup_objects(base, temp, target)
            os.replace(temp, target)
        finally:
            # 只清理本次未发布的快照，原件缺失时下次维护仍可重试。
            temp.unlink(missing_ok=True)
    # 每次维护都重试过期快照清理。数据库已删除但原件仍被占用的旧快照也会被发现。
    snapshots = sorted(f for f in folder.glob("v5-????-??-??.db")
                       if re.fullmatch(r"v5-\d{4}-\d\d-\d\d\.db", f.name) and not f.is_symlink() and f.is_file())
    if len(snapshots) < 14:
        return
    for expired in snapshots[:-14]:
        try:
            expired.unlink(missing_ok=True)
        except PermissionError:
            continue
    for objects in folder.glob("v5-????-??-??.objects"):
        if (re.fullmatch(r"v5-\d{4}-\d\d-\d\d\.objects", objects.name)
                and objects.stem < snapshots[-14].stem and not objects.with_suffix(".db").exists()
                and not objects.is_symlink() and objects.is_dir()):
            try:
                shutil.rmtree(objects)
            except PermissionError:
                continue
