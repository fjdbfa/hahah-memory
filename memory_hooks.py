"""会话、变更通知和可靠投递。钩子与记忆写入共用事务，不在写锁内调用外部地址。"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from hook_summary import recheck_summary, summarize

LOG = logging.getLogger("memory.hooks")
IDLE_SECONDS = 1800
POLL_SECONDS = 15
RETAIN_SECONDS = 30 * 86400
PAGE_SIZE = 50
MAX_BACKOFF = 3600
EVENT_FIELDS = "seq,project,mid,kind,created"
# 私有、会话和公共层不进项目事件流。跨范围移动只对旧项目发出移出信号。
SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS hook_event(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, mid INTEGER NOT NULL,
 kind TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (unixepoch()));
CREATE INDEX IF NOT EXISTS hook_project_seq ON hook_event(project,seq);
CREATE INDEX IF NOT EXISTS hook_created ON hook_event(created);
CREATE TRIGGER IF NOT EXISTS hook_insert AFTER INSERT ON memories
 WHEN new.layer='project' AND new.deleted=0 AND new.superseded_by IS NULL
 AND (new.expires_at IS NULL OR new.expires_at>unixepoch())
 BEGIN
 INSERT INTO hook_event(project,mid,kind) VALUES(new.project,new.id,'created');
 END;
CREATE TRIGGER IF NOT EXISTS hook_update AFTER UPDATE OF generation ON memories
 WHEN new.generation<>old.generation
 BEGIN
 INSERT INTO hook_event(project,mid,kind)
 SELECT old.project,old.id,'removed' WHERE old.layer='project'
 AND (new.layer<>'project' OR old.project<>new.project);
 INSERT INTO hook_event(project,mid,kind)
 SELECT new.project,new.id,CASE
 WHEN new.deleted=1 THEN 'deleted'
 WHEN old.deleted=1 THEN 'restored'
 WHEN new.superseded_by IS NOT NULL THEN 'superseded'
 WHEN new.layer<>old.layer OR old.project<>new.project THEN 'created'
 WHEN old.pinned<>new.pinned THEN 'pin_changed'
 ELSE 'updated' END WHERE new.layer='project';
 END;
CREATE TABLE IF NOT EXISTS hook_session(
 sid TEXT PRIMARY KEY, actor TEXT NOT NULL, project TEXT NOT NULL,
 touched INTEGER NOT NULL, cursor INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
 dirty INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS hook_idle ON hook_session(closed,touched);
CREATE TABLE IF NOT EXISTS hook_task(
 id INTEGER PRIMARY KEY, sid TEXT NOT NULL REFERENCES hook_session(sid) ON DELETE CASCADE,
 turn TEXT NOT NULL, mid INTEGER NOT NULL, generation INTEGER NOT NULL,
 turn_at INTEGER NOT NULL DEFAULT 0, UNIQUE(sid,turn));
CREATE INDEX IF NOT EXISTS hook_recent ON hook_task(sid,id);
CREATE INDEX IF NOT EXISTS hook_source ON hook_task(mid,generation);
CREATE TABLE IF NOT EXISTS hook_sink(
 target TEXT PRIMARY KEY, cursor INTEGER NOT NULL, retries INTEGER NOT NULL DEFAULT 0,
 due INTEGER NOT NULL DEFAULT 0);
COMMIT;
"""


def initialize(c: sqlite3.Connection) -> None:
    """只安装派生表和触发器，旧库升级不会批量投递历史数据。"""
    c.executescript(SCHEMA)
    with c:
        c.execute("BEGIN IMMEDIATE")
        if "turn_at" not in {r[1] for r in c.execute("PRAGMA table_info(hook_task)")}:
            c.execute("ALTER TABLE hook_task ADD COLUMN turn_at INTEGER NOT NULL DEFAULT 0")


def fingerprint(*parts: str) -> str:
    """会话和轮次使用分段摘要，原始标识不写入项目记忆、通知或日志。"""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def identifier(value: str) -> str:
    """只接受宿主提供的非空标识。没有标识时拒绝推断会话。"""
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("缺少有效标识")
    return value


def latest(c: sqlite3.Connection, project: str) -> int:
    return c.execute("SELECT coalesce(max(seq),0) FROM hook_event WHERE project=?", (project,)).fetchone()[
        0
    ]


def changes(c: sqlite3.Connection, project: str, cursor: int, limit: int = PAGE_SIZE) -> dict:
    """调用处先校验当前项目授权。各客户端独立保存游标，重复拉取不消费别人的消息。"""
    if not 0 <= cursor < 2**63:
        raise ValueError("游标越界")
    events = [
        dict(r)
        for r in c.execute(
            f"SELECT {EVENT_FIELDS} FROM hook_event WHERE project=? AND seq>? ORDER BY seq LIMIT ?",
            (project, cursor, limit + 1),
        )
    ]
    page = events[:limit]
    return {
        "ok": True,
        "changes": page,
        "cursor": page[-1]["seq"] if page else cursor,
        "more": len(events) > limit,
    }


def recent(c: sqlite3.Connection, project: str) -> list:
    """兼容只调用已有 MCP 工具的客户端。返回最新变更提示，不传递私有信息。"""
    return [
        dict(r)
        for r in c.execute(
            f"SELECT {EVENT_FIELDS} FROM hook_event WHERE project=? ORDER BY seq DESC LIMIT 5", (project,)
        )
    ]


def open_session(c, sid, actor, project, context, start, file_page):
    """开始或恢复时取一致快照，后续只有收到变更才重新加载上下文。"""
    with c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT cursor,closed,file_cursor FROM hook_session WHERE sid=?", (sid,)).fetchone()
        head = latest(c, project)
        opening = start or not row or row["closed"]
        updates = file_page(None if opening else row["file_cursor"])
        refresh = opening or head != row["cursor"] or bool(updates["project_files"])
        out = context() if refresh else {"ok": True}
        out.update(updates)
        # 增量过多时逐页推进，避免一次提示词提交跳过尚未消费的通知。
        if row and row["cursor"] <= head:
            page = changes(c, project, row["cursor"], limit=5)
            out["changes"] = page["changes"]
            head = page["cursor"]
            out["more"] = page["more"]
        else:
            out["changes"] = recent(c, project)
        out["cursor"] = head
        out["refreshed"] = bool(refresh)
        c.execute(
            """INSERT INTO hook_session(sid,actor,project,touched,cursor,file_cursor)
          VALUES(?,?,?,unixepoch(),?,?) ON CONFLICT(sid) DO UPDATE SET
          touched=unixepoch(),cursor=excluded.cursor,file_cursor=excluded.file_cursor,closed=0""",
            (sid, actor, project, head, updates["file_cursor"]),
        )
        return out


def complete(c, sid, turn, text, write, include_general=False, *, selected=False, routed_scope=None,
             turn_at=0):
    """每个宿主轮次只提交一次。任务引用与原文一起提交，失败一起回滚。"""
    turn = fingerprint(identifier(turn))
    summary = recheck_summary(text) if selected else summarize(text, include_general=include_general)
    if not summary:
        return {"ok": True, "saved": False, "reason": "filtered"}
    with c:
        c.execute("BEGIN IMMEDIATE")
        registered = c.execute("SELECT 1 FROM hook_session WHERE sid=?", (sid,)).fetchone()
        if not registered and routed_scope is not None:
            # 分组写入只能补建目标空间。已存在的会话只在实际读取通知时推进游标。
            actor, project = routed_scope
            c.execute("INSERT INTO hook_session(sid,actor,project,touched,cursor) VALUES (?,?,?,unixepoch(),?)",
                      (sid, actor, project, latest(c, project)))
        elif not registered:
            raise ValueError("未开始会话")
        existing = c.execute("SELECT mid FROM hook_task WHERE sid=? AND turn=?", (sid, turn)).fetchone()
        if existing:
            return {"ok": True, "saved": False, "duplicate": True, "id": existing[0]}
        result = write(summary, ["auto-task"])
        m = result["memory"]
        c.execute(
            "INSERT INTO hook_task(sid,turn,mid,generation,turn_at) VALUES(?,?,?,?,?)",
            (sid, turn, m["id"], m["generation"], turn_at or time.time_ns()),
        )
        c.execute("UPDATE hook_session SET touched=unixepoch(),dirty=1 WHERE sid=? AND closed=0", (sid,))
        return {"ok": True, "saved": not result.get("duplicate", False), "id": m["id"]}


def close_revoked(c, row):
    """授权已撤销时只关闭空闲会话，跳过总结和成果写入。"""
    with c:
        c.execute("UPDATE hook_session SET closed=1,dirty=0 WHERE sid=?", (row["sid"],))


def finish(c, sid, user, project, idle=False):
    """收尾只返回有效来源编号，不再复制正文。下次加载按当前权限和来源版本取交接。"""
    cond, args = user.scope({"project": project, "layer": "project"})
    with c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM hook_session WHERE sid=?", (sid,)).fetchone()
        if not row or row["closed"] or (idle and row["touched"] > time.time() - IDLE_SECONDS):
            return {"ok": True, "saved": False}
        c.execute("UPDATE hook_session SET closed=1,dirty=0,touched=unixepoch() WHERE sid=?", (sid,))
        if not row["dirty"]:
            return {"ok": True, "saved": False}
        sources = c.execute(
            f"""SELECT m.id FROM hook_task t
          JOIN memories m ON m.id=t.mid AND m.generation=t.generation
          WHERE t.sid=? AND {cond} AND m.project=? AND m.agent=?
            AND instr(','||lower(m.tags)||',', ',auto-session,')=0
            AND NOT EXISTS (SELECT 1 FROM org_live o WHERE o.mid=m.id AND o.state='disputed')
          GROUP BY m.id ORDER BY max(t.turn_at) DESC,max(t.id) DESC LIMIT 6""",
            [sid, *args, project, user.name],
        ).fetchall()
        return {"ok": True, "saved": False, "source_ids": [r["id"] for r in sources]}


def status(c, sinks):
    """管理页只读指标不返回目标地址、会话标识、正文或凭据。"""
    return {
        "open": c.execute("SELECT count(*) FROM hook_session WHERE closed=0").fetchone()[0],
        "tasks": c.execute("SELECT count(*) FROM hook_task").fetchone()[0],
        "events": c.execute("SELECT count(*) FROM hook_event").fetchone()[0],
        "webhooks": len(sinks),
        "retrying": sum(
            1
            for key in sinks
            if c.execute("SELECT 1 FROM hook_sink WHERE target=? AND retries>0", (key,)).fetchone()
        ),
        "recent": [
            dict(r) for r in c.execute(f"SELECT {EVENT_FIELDS} FROM hook_event ORDER BY seq DESC LIMIT 5")
        ],
    }


def configure(c, base: Path) -> dict:
    """订阅只能由服务器文件指定，文件权限需为仅属主可读写。新订阅从当前游标开始。"""
    path = base / "webhooks.json"
    if not path.exists():
        return {}
    if path.is_symlink() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError("请限制订阅文件权限")
    sinks = {}
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or len(entries) > 16:
        raise ValueError("订阅应为列表，最多 16 项")
    with c:
        c.execute("BEGIN IMMEDIATE")
        for entry in entries:
            project, url, secret = entry["project"], entry["url"], entry["secret"]
            dest = urlsplit(url)
            if (
                dest.scheme != "https"
                or not dest.hostname
                or dest.username is not None
                or dest.query
                or dest.fragment
                or dest.port not in (None, 443)
                or not url.isascii()
                or any(ord(ch) < 33 for ch in url)
                or not isinstance(secret, str)
                or len(secret) < 32
                or not identifier(project)
            ):
                raise ValueError("订阅配置无效")
            key = fingerprint(project, url)
            sinks[key] = entry
            c.execute(
                "INSERT OR IGNORE INTO hook_sink(target,cursor) VALUES(?,?)", (key, latest(c, project))
            )
    return sinks


def send(entry, data, headers):
    """使用系统 CA 校验证书，不跟随跳转，不把鉴权信息转发给其他主机。"""
    dest = urlsplit(entry["url"])
    with closing(http.client.HTTPSConnection(dest.hostname, timeout=3)) as conn:
        conn.request("POST", dest.path or "/", data, headers)
        with conn.getresponse() as res:
            return 200 <= res.status < 300


def deliver(c, key, entry, transport=send):
    """一次最多投递一页。失败时保留游标指数退避，接收方按事件 seq 幂等消费。"""
    row = c.execute("SELECT * FROM hook_sink WHERE target=? AND due<=unixepoch()", (key,)).fetchone()
    if not row:
        return
    page = changes(c, entry["project"], row["cursor"])
    if not page["changes"]:
        return
    data = json.dumps({"events": page["changes"]}, separators=(",", ":")).encode()
    ts = str(int(time.time()))
    sig = hmac.digest(entry["secret"].encode(), ts.encode() + b"." + data, "sha256").hex()
    headers = {
        "Content-Type": "application/json",
        "X-Memory-Time": ts,
        "X-Memory-Signature": "sha256=" + sig,
    }
    try:
        ok = transport(entry, data, headers)
    except (OSError, http.client.HTTPException, ValueError):
        ok = False
    with c:
        if ok:
            c.execute("UPDATE hook_sink SET cursor=?,retries=0,due=0 WHERE target=?", (page["cursor"], key))
        else:
            delay = min(MAX_BACKOFF, POLL_SECONDS * 2 ** min(row["retries"], 8))
            c.execute(
                "UPDATE hook_sink SET retries=retries+1,due=unixepoch()+? WHERE target=?", (delay, key)
            )


def sweep(c, close_session, sinks):
    """自动收尾中断会话，清理过期元数据，保留仍待投递的变更。"""
    for row in c.execute(
        """SELECT sid,actor,project FROM hook_session
        WHERE closed=0 AND touched<=unixepoch()-? ORDER BY touched LIMIT 32""",
        (IDLE_SECONDS,),
    ).fetchall():
        close_session(c, row)
    cutoff = int(time.time()) - RETAIN_SECONDS
    with c:
        c.execute("DELETE FROM hook_session WHERE closed=1 AND touched<?", (cutoff,))
        c.execute("DELETE FROM project_file_event WHERE kind='deleted' AND created<?", (cutoff,))
        floor = min(
            (
                c.execute("SELECT cursor FROM hook_sink WHERE target=?", (key,)).fetchone()[0]
                for key in sinks
            ),
            default=2**63 - 1,
        )
        c.execute("DELETE FROM hook_event WHERE created<? AND seq<=?", (cutoff, floor))
    for key, entry in sinks.items():
        deliver(c, key, entry)


def serve(db, close_session, sinks):
    """单进程后台维护。局部故障记录类型并在下轮重试。"""
    while True:
        try:
            with closing(db()) as c:
                sweep(c, close_session, sinks)
        except (OSError, sqlite3.Error, ValueError, KeyError, RuntimeError, TypeError) as error:
            LOG.error("钩子维护失败 error_type=%s", type(error).__name__)
        time.sleep(POLL_SECONDS)
