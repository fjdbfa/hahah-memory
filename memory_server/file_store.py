"""文件版本、私有原件和分块索引。原件按内容寻址，授权只按逻辑文件判断。"""

import hashlib
import os
import re
import shutil
import tempfile
import threading
import uuid
from contextlib import closing
from pathlib import Path

from .errors import Problem, require

OBJECTS_LOCK = threading.RLock()


def initialize(c):
    """增量建表，不修改普通记忆、版本历史或原有迁移编号。"""
    with c:
        c.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS files(
            file_id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL,
            layer TEXT NOT NULL CHECK(layer IN ('agent','project')),
            latest INTEGER NOT NULL, revision TEXT NOT NULL, updated_at INTEGER NOT NULL,
            source_key TEXT, UNIQUE(owner, project, source_key));
        CREATE INDEX IF NOT EXISTS files_scope ON files(project,layer,owner,updated_at);
        CREATE TABLE IF NOT EXISTS file_versions(
            file_id TEXT NOT NULL REFERENCES files ON DELETE CASCADE, version INTEGER NOT NULL,
            filename TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL, created_at INTEGER NOT NULL,
            summary TEXT NOT NULL, keywords TEXT NOT NULL, blocked TEXT NOT NULL, importance REAL NOT NULL,
            importance_reason TEXT NOT NULL, chunks INTEGER NOT NULL, characters INTEGER NOT NULL,
            PRIMARY KEY(file_id,version));
        CREATE INDEX IF NOT EXISTS file_hash ON file_versions(sha256);
        CREATE TABLE IF NOT EXISTS file_chunks(
            file_id TEXT NOT NULL, version INTEGER NOT NULL, position INTEGER NOT NULL,
            location TEXT NOT NULL, text TEXT NOT NULL, vector BLOB,
            PRIMARY KEY(file_id,version,position),
            FOREIGN KEY(file_id,version) REFERENCES file_versions ON DELETE CASCADE);
        CREATE INDEX IF NOT EXISTS file_pending ON file_chunks(file_id,version) WHERE vector IS NULL;
        COMMIT;
        """)
        c.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in c.execute("PRAGMA table_info(files)")}
        if "preview_shared" not in columns:
            c.execute("ALTER TABLE files ADD COLUMN preview_shared INTEGER NOT NULL DEFAULT 0")
        # 旧文件即使已共享也仍归作者。只有项目库的逻辑路径参与唯一性约束。
        if "project_path" not in columns:
            c.execute("ALTER TABLE files ADD COLUMN project_path TEXT")
        c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS files_project_path
                     ON files(project,project_path) WHERE project_path IS NOT NULL""")
        if "updated_by" not in {row[1] for row in c.execute("PRAGMA table_info(file_versions)")}:
            c.execute("ALTER TABLE file_versions ADD COLUMN updated_by TEXT")


def folder(base):
    root = base / "file-objects"
    require(not root.is_symlink(), "原件目录无效", 500)
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def path_for(base, digest):
    """永不接受来自请求的原件路径。"""
    require(re.fullmatch("[0-9a-f]{64}", digest), "原件标识无效", 500)
    path = folder(base) / digest
    require(not path.is_symlink(), "原件路径无效", 500)
    return path


def original(base, digest):
    path = path_for(base, digest)
    require(path.is_file(), "原件缺失，请检查备份", 503)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "原件校验失败", 503)
    return raw


def put(base, digest, raw, *, repair=False):
    """原子落盘后才允许提交数据库，内容相同的逻辑文件共享不可变原件。"""
    path = path_for(base, digest)
    if path.exists():
        try:
            original(base, digest)
            return
        except Problem as error:
            if not repair or error.status != 503 or hashlib.sha256(raw).hexdigest() != digest:
                raise
    tmp = None
    try:
        # Windows 必须在关闭句柄后才可删除临时文件，保留最初的写盘错误。
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".pending", delete=False) as f:
            tmp = Path(f.name)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            _reclaim(tmp)


def _reclaim(path):
    """已提交的删除不可回滚。暂被占用的孤立原件由后续维护再次回收。"""
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        return False
    return True


def collect(c, base, hashes=None):
    """删除最后一个引用后才回收原件。每日补偿清理中途退出留下的孤立对象。"""
    with OBJECTS_LOCK:
        if hashes is None:
            for tmp in folder(base).glob("tmp*.pending"):
                if re.fullmatch(r"tmp[a-z0-9_]{8}\.pending", tmp.name) and not tmp.is_symlink() and tmp.is_file():
                    _reclaim(tmp)
            hashes = [p.name for p in folder(base).iterdir() if re.fullmatch("[0-9a-f]{64}", p.name)]
        for digest in hashes:
            if not c.execute("SELECT 1 FROM file_versions WHERE sha256=? LIMIT 1", (digest,)).fetchone():
                _reclaim(path_for(base, digest))


def backup_objects(base, snapshot, final):
    """复制并校验本次快照引用的原件，发布后与在线原件互相独立。"""
    import sqlite3

    target = final.with_suffix(".objects")
    if target.is_dir() and not target.is_symlink() and not final.exists():
        shutil.rmtree(target)
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as c:
        if not c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_versions'"
        ).fetchone():
            return
        hashes = [r[0] for r in c.execute("SELECT DISTINCT sha256 FROM file_versions")]
    if not hashes:
        return
    pending = target.parent / (uuid.uuid4().hex + ".pending")
    pending.mkdir(mode=0o700)
    try:
        for digest in hashes:
            src = path_for(base, digest)
            out = pending / digest
            shutil.copyfile(src, out)
            with out.open("rb") as stream:
                require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                        "快照原件校验失败", 503)
        os.replace(pending, target)
    finally:
        if pending.exists():
            shutil.rmtree(pending)


def backfill(db, encoder):
    """向量服务恢复后按批补索引，版本可能在推理期间被删除。"""
    updated = 0
    with closing(db()) as c:
        while True:
            rows = c.execute(
                "SELECT file_id,version,position,text FROM file_chunks WHERE vector IS NULL LIMIT 16"
            ).fetchall()
            if not rows:
                break
            vectors = encoder.embed([row["text"] for row in rows])
            if not vectors:
                break
            with c:
                result = c.executemany(
                    """UPDATE file_chunks SET vector=? WHERE file_id=? AND version=?
                    AND position=? AND vector IS NULL""",
                    [(v, *r[:3]) for r, v in zip(rows, vectors, strict=True)],
                )
            updated += result.rowcount
    return updated
