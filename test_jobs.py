"""使用隔离 SQLite 和真实 sqlite-vec 测试事务、调度、权限及自动恢复。"""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import memory_jobs as jobs
import memory_policy as policy
import memory_service as service

NOW = int(datetime(2026, 11, 1, 5, 10, tzinfo=jobs.BEIJING).timestamp())
DAY = policy.DAY


class OrganizerTest(unittest.TestCase):
    """测试库只包含合成记录，用固定时间避免依赖线上数据和网络。"""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        for key, value in (("BASE", base), ("DB", base / "test.db")):
            change = patch.object(service, key, value)
            change.start()
            self.addCleanup(change.stop)
        self.jobs = jobs.Organizer(service.db, base, lambda t: "demo" if "测试" in t else "")
        replacement = patch.object(service, "organizer", self.jobs)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.c = service.db()
        self.addCleanup(self.c.close)
        self.c.executescript("""
        CREATE TABLE memories(id INTEGER PRIMARY KEY,agent TEXT DEFAULT 'a',project TEXT DEFAULT 'demo',
        layer TEXT DEFAULT 'project',session_id TEXT DEFAULT '',tags TEXT DEFAULT '',
        content TEXT NOT NULL,importance REAL DEFAULT 0.5,created_at INTEGER DEFAULT 1,updated_at INTEGER DEFAULT 1,
        pinned INTEGER DEFAULT 0,deleted INTEGER DEFAULT 0,access_count INTEGER DEFAULT 0,
        generation INTEGER DEFAULT 1,expires_at INTEGER,last_accessed_at INTEGER,superseded_by INTEGER);
        CREATE VIRTUAL TABLE vec_mem USING vec0(embedding float[512] distance_metric=cosine);
        """)
        jobs.initialize(self.c)
        service.hooks.initialize(self.c)
        # context 同时返回项目文件节选，夹具按服务端的迁移顺序初始化关联表。
        service.file_store.initialize(self.c)
        service.project_spaces.initialize(self.c)
        service.file_feed.initialize(self.c)
        self.author = service.Principal("a", {"role": "writer", "projects": ["demo"]})
        self.admin = service.Principal("admin", {"role": "admin"})

    def add(self, text, **kwargs):
        with self.c:
            mid = service.insert_row(self.c, "memories", dict(content=text, **kwargs))
            vector = policy.VECTOR.pack(1, *([0] * 511))
            self.c.execute("INSERT INTO vec_mem(rowid,embedding) VALUES(?,?)", (mid, vector))
            return mid

    def states(self):
        return dict(self.c.execute("SELECT mid,state FROM org_live"))

    def test_schedule_is_unique_in_beijing(self):
        self.assertEqual(
            [x[0] for x in jobs.schedule(NOW)], ["backup", "night", "score", "weekly", "monthly", "hourly"]
        )
        self.jobs.tick(NOW)
        self.jobs.tick(NOW + 10)
        self.jobs.tick(NOW + 3600)
        self.jobs.tick(NOW + 3610)
        events = self.jobs.status(self.c)["events"]
        self.assertEqual([e["job"] for e in events], ["hourly", "startup"])
        self.c.rollback()
        self.assertIsNotNone(self.jobs.execute("night", "day/night", NOW + 10))
        self.assertIsNone(self.jobs.execute("night", "day/night", NOW + 12))

    def test_single_value_and_ambiguous_rules(self):
        self.add("端口:8000", tags="single-value", updated_at=NOW - 1)
        self.add("端口:9000", tags="single-value", updated_at=NOW)
        self.add("配色:蓝色")
        self.add("配色:绿色")
        self.add("项目：演示")
        self.add("项目: 演示")
        self.jobs.execute("night", now=NOW)
        self.assertEqual(
            self.states(),
            {1: "replaced", 2: "active", 3: "disputed", 4: "disputed", 5: "merged", 6: "active"},
        )
        result = service.listing(self.c, self.author, {"project": "demo"})["memories"]
        self.assertEqual({r["id"] for r in result}, {2, 3, 4, 6})
        self.assertLess(policy.ranking_factor({"organization": "disputed"}), 1)
        with self.c:
            self.c.execute("UPDATE memories SET generation=generation+1 WHERE id=2")
        self.assertNotIn(1, self.states())
        self.assertIn(
            1, [r["id"] for r in service.listing(self.c, self.author, {"project": "demo"})["memories"]]
        )

    def test_scope_and_retention(self):
        self.add("测试", layer="agent", project="")
        self.add("测试", agent="b", layer="agent", project="")
        self.add("测试", agent="b", project="other")
        self.add("测试", pinned=1)
        self.add("测试", layer="public", project="")
        self.add("测试", tags="keep")
        self.add("过期", expires_at=NOW - 1, layer="session", session_id="x")
        self.add("低价值", importance=0)
        self.jobs.execute("night", now=NOW)
        self.assertEqual(self.states()[7], "expired")
        self.assertEqual(self.states()[8], "active")
        self.jobs.execute("score", now=NOW + 89 * DAY)
        self.assertEqual(self.states()[8], "active")
        self.jobs.execute("monthly", now=NOW + 90 * DAY)
        self.assertEqual(self.states()[8], "cold")
        self.assertTrue(all(self.states()[i] == "active" for i in (4, 5, 6)))
        self.assertEqual(self.c.execute("SELECT count(*) FROM memories").fetchone()[0], 8)
        self.assertEqual(self.c.execute("SELECT project FROM memories WHERE id=1").fetchone()[0], "")
        self.assertEqual(self.c.execute("SELECT category FROM org_live WHERE mid=1").fetchone()[0], "demo")

    def test_decay_protection_and_reuse(self):
        """活跃项目中的完整旧记录也能进入观察期，引用复位，重要度和原文保持不变。"""
        self.add("旧配置对应的业务记录保留完整的描述", tags="auto-task")
        self.add("仍然有人使用的项目", updated_at=NOW)
        for options in (dict(pinned=1), dict(tags="keep"), dict(importance=0.85), dict(layer="public")):
            self.add("长期约束", **options)
        self.jobs.execute("night", now=NOW)
        self.assertEqual(self.jobs.status(self.c)["watching"], 1)
        self.c.rollback()
        self.assertEqual(self.states()[1], "active")
        with self.c:
            self.c.execute("UPDATE memories SET last_accessed_at=?,access_count=1 WHERE id=1", (NOW+89*DAY,))
        self.jobs.execute("hourly", now=NOW + 90 * DAY)
        self.assertIsNone(self.c.execute("SELECT low_since FROM org_live WHERE mid=1").fetchone()[0])
        self.jobs.execute("night", now=NOW + 400 * DAY)
        self.assertEqual(self.states()[1], "active")
        self.jobs.execute("night", now=NOW + 490 * DAY)
        self.assertEqual(self.states()[1], "cold")
        with self.assertRaises(service.Problem):
            service.dispatch(self.author, "organization-cold", {})
        archived = service.dispatch(self.admin, "organization-cold", {})["memories"]
        self.assertIn(1, [r["id"] for r in archived])
        self.assertNotIn(1, [r["id"] for r in service.listing(self.c, self.author, {"project": "demo"})["memories"]])
        self.assertTrue(all(self.states()[i] == "active" for i in range(3, 7)))
        self.assertEqual(self.c.execute("SELECT importance FROM memories WHERE id=1").fetchone()[0], 0.5)

    def test_changed_fact_drops_stale_excerpt(self):
        self.add("生产端口:8000", updated_at=NOW-1)
        self.jobs.execute("night", now=NOW)
        self.add("生产端口已切换为9000。", updated_at=NOW)
        self.add("测试端口现为8000", updated_at=NOW)
        self.add("生产端口已更新为7000？", updated_at=NOW)
        self.add("生产端口已改为1234", agent="b")
        self.jobs.execute("hourly", now=NOW+1)
        self.assertEqual(self.states(), {1: "disputed", 2: "disputed", 3: "active", 4: "active", 5: "active"})
        result = service.listing(self.c, self.author, {"project": "demo"}, True)
        self.assertEqual(result["project_summary"], [])
        self.assertEqual({r["id"] for r in result["memories"]}, {3, 4, 5})
        self.assertEqual(len(service.listing(self.c, self.author, {"project": "demo"})["memories"]), 5)

    def test_context_balance_and_isolation(self):
        """高频对话不挤掉长期约束。旧交接、重复、其他项目和他人私有内容不占槽位。"""
        self.add("第一条规范", pinned=1)
        self.add("第二条约束", importance=0.85)
        for i in range(82):
            self.add("近况 " + str(i), updated_at=i+10)
        self.add("下一步完成验收", tags="auto-task", updated_at=100)
        self.add("已完成构建", tags="auto-task", updated_at=101)
        self.add("已完成部署", importance=0.7, updated_at=102)
        self.add("已完成部署", agent="b", tags="auto-task", updated_at=103)
        self.add("旧交接", tags="handoff,auto-session", updated_at=104)
        self.add("他人私有", agent="b", layer="agent", updated_at=105)
        self.add("项目外", project="other", updated_at=106)
        data = {"project": "demo", "limit": 6}
        context = service.listing(self.c, self.author, data, True)
        self.assertEqual([r["content"] for r in context["memories"]],
                         ["第一条规范", "第二条约束", "已完成部署", "已完成构建", "下一步完成验收", "近况 81"])
        self.assertEqual(len(service.listing(self.c, self.author, dict(data, limit=1), True)["memories"]), 1)
        self.assertEqual(len(service.listing(self.c, self.author, dict(data, tag="auto-session"))["memories"]), 1)

    def test_scheduled_publish_notifies_once(self):
        signals = []
        self.jobs.on_publish = lambda: signals.append(True)
        self.jobs.tick(NOW)
        self.jobs.tick(NOW)
        self.assertEqual(signals, [True])

    def test_failure_and_rollback(self):
        self.add("第一条")
        first = self.jobs.execute("night", now=NOW)
        original = jobs.publish

        def broken(*args):
            original(*args)
            raise RuntimeError("模拟提交前故障")

        with patch.object(jobs, "publish", broken), self.assertRaises(RuntimeError):
            self.jobs.execute("manual", now=NOW)
        self.assertEqual(self.c.execute("SELECT batch FROM org_config").fetchone()[0], first)
        self.assertEqual(
            self.c.execute("SELECT status FROM org_run ORDER BY id DESC LIMIT 1").fetchone()[0], "failed"
        )
        second = self.jobs.execute("manual", now=NOW + 1)
        self.add("批次后新增")
        self.jobs.undo(second)
        self.assertEqual(self.c.execute("SELECT count(*) FROM memories").fetchone()[0], 2)
        self.assertIsNone(self.jobs.execute("night", now=NOW + 2))
        with self.assertRaises(ValueError):
            self.jobs.undo(second)

    def test_conflicting_write(self):
        self.add("并发校验")
        real = jobs.snapshot

        def conflict(c, folder):
            real(c, folder)
            self.add("并发新增")

        with patch.object(jobs, "snapshot", conflict), self.assertRaises(RuntimeError):
            self.jobs.execute("manual", now=NOW)
        self.assertFalse(self.states())
        self.assertEqual(self.c.execute("select count(*) from memories").fetchone()[0], 2)

    def test_permission_and_summary(self):
        self.add("共享资料：演示", tags="SQL,sql")
        self.add("私有资料", layer="agent", agent="b")
        self.add("跨项目", project="other")
        with self.c:
            jobs.record_access(self.c, "a", [{"id": 1}])
            jobs.record_access(self.c, "b", [{"id": 1}])
        self.jobs.execute("weekly", now=NOW)
        for op in ("organization", "organization-run", "organization-undo", "organization-config"):
            with self.assertRaises(service.Problem):
                service.dispatch(self.author, op, {})
        context = service.dispatch(self.author, "context", {"project": "demo"})
        self.assertEqual(context["project_files"], [])
        self.assertEqual([x["id"] for x in context["project_summary"]], [1])
        self.assertEqual(context["memories"][0]["auto_tags"], ["sql"])
        self.assertEqual(policy.normalize_tags(" SQL,sql,  Dev "), "sql,dev")
        self.assertEqual(
            len(service.dispatch(self.author, "list", {"project": "demo", "tag": "Sql"})["memories"]), 1
        )
        with self.assertRaises(ValueError):
            self.jobs.configure({"archive_days": -1})
        self.jobs.configure({"enabled": False})
        self.assertFalse(service.dispatch(self.admin, "organization", {})["policy"]["enabled"])


if __name__ == "__main__":
    unittest.main()
