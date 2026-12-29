"""自动整理的调度和存储。保留原始记忆，基于批次指针发布整理结果。"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import struct
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from memory_policy import Decision, Policy, plan

LOG = logging.getLogger("memory.jobs")
BEIJING = timezone(timedelta(hours=8))
POLL_SECONDS = 30
RETAIN_SNAPSHOTS = 4
DEEP_JOBS = {"startup", "night", "weekly", "monthly", "manual"}
# 生效条件同时绑定原文和目标的业务版本。目标被删除、过期或修改时原记录自动可见。
VISIBLE = """NOT EXISTS (SELECT 1 FROM org_live o WHERE o.mid=m.id
              AND o.state IN ('merged','replaced','cold'))"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_config(
 id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL,
 batch INTEGER NOT NULL DEFAULT 0, previous INTEGER, last_hour INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS org_run(
 id INTEGER PRIMARY KEY, started INTEGER NOT NULL, job TEXT NOT NULL,
 status TEXT NOT NULL, summary TEXT NOT NULL, slot TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS org_slot ON org_run(slot) WHERE status='success';
CREATE TABLE IF NOT EXISTS org_item(
 batch INTEGER NOT NULL,mid INTEGER NOT NULL,generation INTEGER NOT NULL,
 value REAL NOT NULL,low_since INTEGER,category TEXT NOT NULL,labels TEXT NOT NULL,
 state TEXT NOT NULL,target INTEGER,target_generation INTEGER,similar INTEGER,
 position INTEGER NOT NULL,excerpt TEXT NOT NULL,PRIMARY KEY(batch,mid));
CREATE TABLE IF NOT EXISTS org_reader(
 mid INTEGER NOT NULL,reader TEXT NOT NULL,seen INTEGER NOT NULL, PRIMARY KEY(mid,reader));
CREATE VIEW IF NOT EXISTS org_live AS
 SELECT i.* FROM org_item i JOIN org_config cfg ON cfg.id=1 AND cfg.batch=i.batch
 JOIN memories r ON r.id=i.mid AND r.generation=i.generation
 LEFT JOIN memories t ON t.id=i.target AND t.generation=i.target_generation
 WHERE r.deleted=0 AND r.superseded_by IS NULL
 AND (i.target IS NULL OR (t.id IS NOT NULL AND t.deleted=0 AND t.superseded_by IS NULL
 AND (t.expires_at IS NULL OR t.expires_at>unixepoch()) AND t.layer=r.layer
 AND t.project=r.project AND t.agent=r.agent AND t.session_id=r.session_id));
"""


def initialize(c: sqlite3.Connection) -> None:
    """首次启动初始化旁表，重复启动不覆盖管理员配置。"""
    c.executescript(SCHEMA)
    with c:
        c.execute(
            "INSERT OR IGNORE INTO org_config(id,policy) VALUES(1,?)", (json.dumps(asdict(Policy())),)
        )


def record_access(c: sqlite3.Connection, reader: str, results: list[dict]) -> None:
    """仅记录身份和最近访问时间，和检索计数共用事务，不保存查询文本。"""
    c.executemany(
        """INSERT INTO org_reader(mid,reader,seen) VALUES(?,?,unixepoch())
                      ON CONFLICT(mid,reader) DO UPDATE SET seen=excluded.seen""",
        [(row["id"], reader) for row in results],
    )


def enrich(c: sqlite3.Connection, results: list[dict]) -> dict:
    """只向已通过权限检查的结果附加标签与分数，不返回其他记录的内容。"""
    if not results:
        return {}
    keys = [r["id"] for r in results]
    placeholders = ",".join("?" for _ in keys)
    info = {x["mid"]: x for x in c.execute(f"SELECT * FROM org_live WHERE mid IN ({placeholders})", keys)}
    for r in results:
        row = info.get(r["id"])
        if row and row["generation"] == r["generation"]:
            r.update(
                value_score=row["value"],
                auto_tags=json.loads(row["labels"]),
                classification=row["category"],
                organization=row["state"],
            )
    return info


def project_summary(c: sqlite3.Connection, project: str, allowed: str, args: list) -> list:
    """按当前权限重新检查摘要来源，禁止跨项目、私有层及过期记录进入摘要。"""
    if not project:
        return []
    return [
        dict(x)
        for x in c.execute(
            f"""SELECT m.id,m.agent,o.excerpt FROM org_live o
        JOIN memories m ON m.id=o.mid WHERE {allowed} AND m.layer='project'
        AND m.project=? AND o.position>0 AND o.state='active'
        AND instr(','||lower(m.tags)||',', ',auto-session,')=0 ORDER BY o.position LIMIT 6""",
            [*args, project],
        )
    ]


def schedule(now: int) -> list[tuple[str, str]]:
    """按北京时间计算任务标识。在同一自然日内补跑，重启不会重复发布已完成的任务。"""
    local = datetime.fromtimestamp(now, BEIJING)
    day = local.date().isoformat()
    minutes = local.hour * 60 + local.minute
    slots = []
    for name, start, due in (
        ("backup", 120, True),
        ("night", 130, True),
        ("score", 180, True),
        ("weekly", 240, local.weekday() == 6),
        ("monthly", 300, local.day == 1),
    ):
        if due and minutes >= start:
            slots.append((name, f"{day}/{name}"))
    slots.append(("hourly", f"{day}/{local.hour}"))
    return slots


def snapshot(c: sqlite3.Connection, folder: Path) -> None:
    """用 SQLite 在线备份获取原子快照。仅轮换本模块创建的快照。"""
    folder.mkdir(mode=0o700, exist_ok=True)
    stamp = f"{time.time_ns()}-{uuid.uuid4().hex}"
    temporary = folder / (stamp + ".pending")
    try:
        with closing(sqlite3.connect(temporary)) as copy:
            c.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("快照完整性校验失败")
        os.replace(temporary, folder / (stamp + ".db"))
        for old in sorted(folder.glob("*-????????????????????????????????.db"))[:-RETAIN_SNAPSHOTS]:
            if old.is_file() and not old.is_symlink():
                old.unlink()
    finally:
        temporary.unlink(missing_ok=True)


def rows_for_plan(c: sqlite3.Connection) -> list[dict]:
    """一次只读快照读取所需的原文和向量。"""
    return [
        dict(r)
        for r in c.execute("""SELECT m.*, v.embedding,
            (SELECT count(*) FROM org_reader a WHERE a.mid=m.id) readers
            FROM memories m LEFT JOIN vec_mem v ON v.rowid=m.id
            WHERE m.deleted=0 AND m.superseded_by IS NULL ORDER BY m.id""")
    ]


def signature(c: sqlite3.Connection) -> list:
    """比较快照与提交时的业务版本和引用次数，避免归档并发使用中的记忆。"""
    return [
        tuple(r)
        for r in c.execute("""SELECT id,generation,access_count FROM memories
               WHERE deleted=0 AND superseded_by IS NULL ORDER BY id""")
    ]


def publish(
    c: sqlite3.Connection, items: dict[int, Decision], job: str, slot: str | None, now: int, expected: list
) -> int:
    """在同一事务提交批次、明细和当前指针。任何失败都由调用方回滚。"""
    c.execute("BEGIN IMMEDIATE")
    if signature(c) != expected:
        raise RuntimeError("记忆发生并发更新，下轮自动重算")
    counts = Counter(x.state for x in items.values())
    counts["classified"] = sum(bool(x.category) for x in items.values())
    counts["excerpts"] = sum(x.position > 0 for x in items.values())
    counts["similar"] = sum(bool(x.similar) for x in items.values())
    batch = c.execute(
        """INSERT INTO org_run(started,job,status,summary,slot)
                  VALUES(?,?,'success',?,?)""",
        (now, job, json.dumps(counts), slot),
    ).lastrowid
    c.executemany(
        """INSERT INTO org_item(batch,mid,generation,value,low_since,category,labels,state,
                  target,target_generation,similar,position,excerpt)
                  VALUES(:batch,:mid,:generation,:value,:low_since,:category,:labels,:state,
                  :target,:target_generation,:similar,:position,:excerpt)""",
        (dict(batch=batch, **asdict(x)) for x in items.values()),
    )
    c.execute("UPDATE org_config SET previous=batch,batch=?,last_hour=? WHERE id=1", (batch, now))
    if c.execute("SELECT count(*) FROM org_live").fetchone()[0] != len(items):
        raise RuntimeError("整理前后记录数量不一致")
    c.execute(
        "DELETE FROM org_item WHERE batch NOT IN (SELECT batch FROM org_config UNION SELECT previous FROM org_config)"
    )
    c.execute(
        "DELETE FROM org_run WHERE started<? AND id NOT IN (SELECT batch FROM org_config UNION SELECT previous FROM org_config)",
        (now - 180 * 86400,),
    )
    return batch


class Organizer:
    """串行化调度、策略保存和撤回。故障只影响本轮，独立于正常的读写请求。"""

    def __init__(self, connect: Callable, base: Path, suggest: Callable, on_publish: Callable | None = None):
        self.connect = connect
        self.folder = base / "organization-backups"
        self.suggest = suggest
        self.on_publish = on_publish
        self.lock = threading.Lock()
        self.wake = threading.Event()

    def execute(self, job: str, slot: str | None = None, now: int | None = None) -> int | None:
        """先在写锁外计算，生成可回退的快照后再进行短事务发布。"""
        now = int(time.time()) if now is None else now
        with self.lock, closing(self.connect()) as c:
            if (
                slot
                and c.execute("SELECT 1 FROM org_run WHERE slot=? AND status='success'", (slot,)).fetchone()
            ):
                return None
            cfg = c.execute("SELECT * FROM org_config WHERE id=1").fetchone()
            policy = Policy(**json.loads(cfg["policy"]))
            if not policy.enabled and job != "backup":
                return None
            try:
                if job == "backup":
                    snapshot(c, self.folder)
                    with c:
                        c.execute(
                            "INSERT INTO org_run(started,job,status,summary,slot) VALUES(?,?,'success','{}',?)",
                            (now, job, slot),
                        )
                    return None
                previous = {
                    (x["mid"], x["generation"]): dict(x) for x in c.execute("SELECT * FROM org_live")
                }
                rows = rows_for_plan(c)
                expected = [(r["id"], r["generation"], r["access_count"]) for r in rows]
                items = plan(rows, previous, policy, now, self.suggest, job in DEEP_JOBS)
                snapshot(c, self.folder)
                with c:
                    batch = publish(c, items, job, slot, now, expected)
                LOG.info("整理已完成 job=%s batch=%d count=%d", job, batch, len(items))
                return batch
            except Exception as error:
                # 边界捕获用于记录失败；不记录正文、密钥、查询或数据库异常中的敏感参数。
                c.rollback()
                LOG.error("整理回滚 job=%s error_type=%s", job, type(error).__name__)
                with c:
                    c.execute(
                        "INSERT INTO org_run(started,job,status,summary) VALUES(?,?,'failed',?)",
                        (now, job, json.dumps({"error": type(error).__name__})),
                    )
                raise

    def tick(self, now: int) -> None:
        """执行应到期的任务。首次启用时先完成全量分类和项目摘录。"""
        with closing(self.connect()) as c:
            cfg = c.execute("SELECT * FROM org_config WHERE id=1").fetchone()
            done = {
                x[0]
                for x in c.execute(
                    "SELECT slot FROM org_run WHERE status='success' AND started>?", (now - 2 * 86400,)
                )
            }
        if not cfg["batch"] and json.loads(cfg["policy"])["enabled"]:
            # 首次全量整理包含各类计算，不再回放安装前的定时任务。
            batch = self.execute("startup", now=now)
            if batch and self.on_publish:
                self.on_publish()
            with closing(self.connect()) as c, c:
                c.executemany(
                    """INSERT OR IGNORE INTO org_run(started,job,status,summary,slot)
                    VALUES(?,'initial-slot','success','{}',?)""",
                    [(now, s) for _, s in schedule(now)],
                )
            return
        for name, slot in schedule(now):
            if slot not in done:
                batch = self.execute(name, slot, now)
                if batch and self.on_publish:
                    self.on_publish()

    def serve(self) -> None:
        """每 30 秒检查一次持久化任务标识，异常退避后重试。"""
        while True:
            try:
                self.tick(int(time.time()))
                delay = POLL_SECONDS
            except (
                sqlite3.Error,
                OSError,
                RuntimeError,
                ValueError,
                ArithmeticError,
                struct.error,
                TypeError,
            ) as error:
                LOG.error("定时任务将在下轮重试 error_type=%s", type(error).__name__)
                delay = 120
            self.wake.wait(delay)
            self.wake.clear()

    def configure(self, settings: dict) -> None:
        """保存通过白名单校验的策略，重新启用后主动重算。"""
        policy = Policy(**settings)
        with self.lock, closing(self.connect()) as c, c:
            c.execute("UPDATE org_config SET policy=? WHERE id=1", (json.dumps(asdict(policy)),))
        if policy.enabled:
            self.execute("manual")
        self.wake.set()

    def undo(self, batch: int) -> None:
        """只退回最后一轮派生状态；暂停后续调度，保留期间用户新增和编辑的内容。"""
        with self.lock, closing(self.connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            cfg = c.execute("SELECT * FROM org_config WHERE id=1").fetchone()
            if cfg["batch"] != batch or cfg["previous"] is None:
                raise ValueError("没有可撤回的批次或批次已变化")
            policy = json.loads(cfg["policy"])
            policy["enabled"] = False
            c.execute(
                "UPDATE org_config SET batch=previous,previous=NULL,policy=? WHERE id=1",
                (json.dumps(policy),),
            )
            c.execute("UPDATE org_run SET status='undone' WHERE id=?", (batch,))

    def status(self, c: sqlite3.Connection) -> dict:
        """仅供管理端访问。日志不附原文，项目摘录按有效版本实时读取。"""
        c.execute("BEGIN")
        cfg = c.execute("SELECT * FROM org_config WHERE id=1").fetchone()
        counts = dict(c.execute("SELECT state,count(*) FROM org_live GROUP BY state"))
        watching = c.execute(
            "SELECT count(*) FROM org_live WHERE state='active' AND low_since IS NOT NULL"
        ).fetchone()[0]
        total = sum(counts.values())
        issues = counts.get("disputed", 0)
        events = [
            dict(r)
            for r in c.execute("SELECT * FROM org_run WHERE job<>'initial-slot' ORDER BY id DESC LIMIT 30")
        ]
        briefs = [
            dict(r)
            for r in c.execute("""SELECT o.mid,m.project,o.excerpt FROM org_live o JOIN memories m
            ON m.id=o.mid WHERE o.position>0 AND o.state='active' AND m.layer='project'
            AND instr(','||lower(m.tags)||',', ',auto-session,')=0
            AND (m.expires_at IS NULL OR m.expires_at>unixepoch()) ORDER BY m.project,o.position LIMIT 120""")
        ]
        changes = [
            dict(r)
            for r in c.execute("""SELECT mid,state,target,value,category,similar,low_since FROM org_live
                   WHERE state<>'active' OR similar IS NOT NULL OR low_since IS NOT NULL
                   ORDER BY (low_since IS NOT NULL) DESC,mid DESC LIMIT 150""")
        ]
        return {
            "ok": True,
            "policy": json.loads(cfg["policy"]),
            "batch": cfg["batch"],
            "can_undo": cfg["previous"] is not None,
            "counts": counts,
            "watching": watching,
            "total": total,
            "health": round(100 * (total - issues) / total, 1) if total else None,
            "events": events,
            "briefs": briefs,
            "changes": changes,
            "running": self.lock.locked(),
        }
