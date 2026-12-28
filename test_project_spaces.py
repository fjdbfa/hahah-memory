"""合成目录状态、权限和非破坏性归档测试。"""
import sqlite3
import unittest
from contextlib import closing

from memory_server.access import Principal
from memory_server.errors import Problem
from memory_server.project_spaces import archived_projects, directory, initialize, manage, turn_plan


class ProjectSpacesTest(unittest.TestCase):
    def test_empty_space_and_archive_restore(self):
        with closing(sqlite3.connect(":memory:")) as c:
            initialize(c)
            c.execute("CREATE TABLE memories(project TEXT, deleted INTEGER, content TEXT)")
            admin = Principal("admin", {"role": "admin"})
            other = Principal("member", {"role": "writer", "projects": ["*"]})
            created = manage(c, admin, {"action": "create", "name": "测试空间"})
            project = created["project"]
            self.assertEqual(directory(c, [])[0]["count"], 0)
            with self.assertRaises(Problem) as error:
                manage(c, other, {"action": "archive", "project": project})
            self.assertEqual(error.exception.status, 403)
            with c:
                c.execute("INSERT INTO memories VALUES (?, 0, '保留原文')", (project,))
            manage(c, admin, {"action": "rename", "project": project, "name": "改名后的空间"})
            manage(c, admin, {"action": "archive", "project": project})
            self.assertTrue(directory(c, [])[0]["archived"])
            self.assertEqual(c.execute("SELECT deleted,content FROM memories").fetchone(), (0,"保留原文"))
            manage(c, admin, {"action": "restore", "project": project})
            row = directory(c, [])[0]
            self.assertFalse(row["archived"])
            self.assertEqual(row["managed_name"], "改名后的空间")
            with self.assertRaises(Problem):
                manage(c, admin, {"action": "archive", "project": "codex-local-personal"})

    def test_existing_legacy_group(self):
        with closing(sqlite3.connect(":memory:")) as c:
            initialize(c)
            c.execute("CREATE TABLE memories(project TEXT, deleted INTEGER)")
            with c:
                c.execute("INSERT INTO memories VALUES ('95598',0)")
            admin = Principal("admin", {"role": "admin"})
            manage(c, admin, {"action": "rename", "project": "95598", "name": "统一展示名"})
            rows = directory(c, [{"project": "95598", "count": 3}])
            index = {row["project"]: row for row in rows}
            self.assertEqual(index["codex-local-kb95598"]["managed_name"], "统一展示名")
            self.assertEqual(index["95598"]["count"], 3)
            manage(c, admin, {"action": "archive", "project": "95598"})
            self.assertEqual(archived_projects(c), {"95598", "codex-local-kb95598"})

    def test_retry_keeps_original_routing_plan(self):
        with closing(sqlite3.connect(":memory:")) as c:
            initialize(c)
            original = {"demo": ["测试摘要", None, "route-name"]}
            self.assertIsNone(turn_plan(c, "fixture"))
            self.assertEqual(turn_plan(c, "fixture", original), original)
            self.assertEqual(turn_plan(c, "fixture", {"other": []}), original)
            self.assertEqual(turn_plan(c, "empty", {}), {})
