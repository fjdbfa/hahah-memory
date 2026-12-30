"""仅在临时目录验证管理端授权和记忆写入校验，不读取实际账号。"""

import json
import tempfile
import unittest
from pathlib import Path

from memory_server.access import Principal
from memory_server.agent_access import manage
from memory_server.errors import Problem
from memory_server.records import prepare


class AgentGrantTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.admin = Principal("admin", {"role": "admin"})
        self.initial = dict(role="writer", projects=["demo"], desktop_projects=True, readonly_projects=[])
        (self.base / "roles.json").write_text(json.dumps({"example": self.initial}), encoding="utf8")

    def grant(self, expected, **changes):
        """按管理页的请求格式保存，再从权限列表读取生效值。"""
        request = dict(expected, agent="example", expected=expected, **changes)
        manage(self.base, self.admin, "agent_grant", request)
        return manage(self.base, self.admin, "agent_permissions", {})["agents"][0]

    def test_desktop_readonly_does_not_create_explicit_grant(self):
        project = "codex-local-demo"
        saved = self.grant(self.initial, readonly_projects=[project])
        self.assertEqual(saved["projects"], ["demo"])
        self.assertEqual(saved["readonly_projects"], [project])
        writer = Principal("example", saved)
        self.assertTrue(writer.allowed(project))
        with self.assertRaises(Problem) as denied:
            prepare({"project": project, "content": "只读项目写入检查"}, writer)
        self.assertEqual(denied.exception.status, 403)
        self.assertTrue(writer.writable("codex-local-other"))
        self.assertTrue(writer.writable("demo"))

        expected = {key: saved[key] for key in self.initial}
        revoked = self.grant(expected, desktop_projects=False, readonly_projects=[])
        self.assertFalse(Principal("example", revoked).allowed(project))

    def test_readonly_must_match_submitted_scope(self):
        """只读例外不授予新权限，也不能在本次关闭自动授权时沿用旧范围。"""
        for readonly, desktop in [("other", True), ("codex-local-demo", False),
                                  ("codex-local-bad/name", True), ("*", True)]:
            with self.subTest(project=readonly, desktop=desktop), self.assertRaises(Problem) as error:
                self.grant(self.initial, desktop_projects=desktop, readonly_projects=[readonly])
            self.assertEqual(error.exception.status, 400)

    def test_enable_desktop_and_restrict_in_one_save(self):
        disabled = self.grant(self.initial, desktop_projects=False)
        expected = {key: disabled[key] for key in self.initial}
        saved = self.grant(expected, desktop_projects=True, readonly_projects=["codex-local-demo"])
        self.assertFalse(Principal("example", saved).writable("codex-local-demo"))
        with self.assertRaises(Problem) as conflict:
            self.grant(expected, readonly_projects=[])
        self.assertEqual(conflict.exception.status, 409)

    def test_wildcard_and_explicit_permissions_still_support_readonly(self):
        saved = self.grant(self.initial, projects=["*"], desktop_projects=False, readonly_projects=["demo"])
        self.assertFalse(Principal("example", saved).writable("demo"))
        self.assertTrue(Principal("example", saved).writable("other"))
        expected = {key: saved[key] for key in self.initial}
        explicit = self.grant(expected, projects=["demo"])
        self.assertFalse(Principal("example", explicit).writable("demo"))
        self.assertFalse(Principal("example", explicit).allowed("other"))
