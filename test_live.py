"""管理页实时通知回归。无需真实身份、网络或数据库。"""

import unittest
from unittest.mock import patch

import memory_service as service
from memory_server.access import Principal
from memory_server.errors import Problem
from memory_server.live import LiveFeed


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.feed = LiveFeed()
        self.admin = Principal("fixture-admin", {"role": "admin"})

    def test_missing_cursor_and_restart(self):
        first = self.feed.poll(self.admin, {})["live"]
        self.assertEqual(set(first), {"memory", "files"})
        reconnect = LiveFeed().poll(self.admin, first)["live"]
        self.assertNotEqual(reconnect, first)
        with patch("memory_server.live.TIMEOUT_SECONDS", 0.01):
            self.assertEqual(self.feed.poll(self.admin, first)["live"], first)

    def test_no_broadcast_for_no_change(self):
        first = self.feed.snapshot()
        for op, data, result in [
            ("search", {}, {}),
            ("write", {}, {"duplicate": True}),
            ("task_complete", {}, {"saved": False}),
            ("session_end", {}, {"saved": False}),
            ("import", {"dry_run": True}, {"added": 1}),
            ("import", {}, {"added": 0}),
            ("file_upload", {}, {"duplicate": True}),
            ("delete", {}, {"ok": False}),
        ]:
            self.feed.committed(op, data, {"ok": True, **result})
        self.assertEqual(first, self.feed.snapshot())

    def test_all_committed_sources(self):
        for op in (
            "task_complete",
            "session_end",
            "write",
            "update",
            "delete",
            "restore",
            "handoff",
            "import",
            "file_upload",
            "file_delete",
            "file_update",
        ):
            with self.subTest(op=op):
                old = self.feed.snapshot()
                self.feed.committed(op, {}, {"ok": True, "added": 1, "saved": True})
                new = self.feed.snapshot()
                self.assertEqual(
                    [k for k in old if old[k] != new[k]], ["files" if op.startswith("file_") else "memory"]
                )

    def test_no_database_during_wait_or_notification_on_failure(self):
        with (
            patch.object(service, "live", self.feed),
            patch.object(service, "db", side_effect=AssertionError),
        ):
            before = service.dispatch(self.admin, "live", {})["live"]
            with self.assertRaises(Problem):
                service.dispatch(Principal("a", {"role": "writer"}), "live", {})
            with (
                patch.object(service, "_dispatch", side_effect=Problem("冲突", 409)),
                self.assertRaises(Problem),
            ):
                service.dispatch(self.admin, "update", {})
            self.assertEqual(before, self.feed.snapshot())
