"""用独立的 SQLite 临时库检查真实服务分发、归档、移动及重试。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory_service as service
from memory_server.access import Principal
from memory_server.encoder import LocalEncoder
from memory_server.errors import Problem
from memory_server.project_routing import PERSONAL


class RoutingReliabilityTest(unittest.TestCase):
    def test_replay_and_archived_destination(self):
        admin = Principal("admin", {"role": "admin"})
        writer = Principal("writer", {"role": "writer", "projects": ["demo", PERSONAL]})
        with tempfile.TemporaryDirectory() as folder, (
            patch.object(service, "DB", Path(folder) / "fixture.db")
        ), patch.object(service, "encoder", LocalEncoder()):
            service.migrate()
            payload = {"project": "demo", "session_id": "offline-fixture", "turn_id": "initial",
                       "routes": [{"project": "demo", "summary": "已完成合成接口测试并核对预期结果。"}]}
            initial = service.dispatch(writer,"task_complete",payload)
            project_row = service.dispatch(admin,"list",{"project":"demo"})["memories"][0]
            self.assertEqual(initial["ids"], [project_row["id"]])
            self.assertEqual(project_row["layer"],"project")
            service.dispatch(admin,"project_manage",{"action":"archive","project":"demo"})
            second = dict(payload,turn_id="archived",routes=[{"project":"demo","summary":"已完成归档情况下的测试并记录检查结果。"}])
            archived = service.dispatch(writer,"task_complete",second)
            replay = service.dispatch(writer,"task_complete",dict(second,routes=[
                {"project":PERSONAL,"summary":"已完成一轮重试检验。"}
            ]))
            self.assertEqual(archived["ids"],replay["ids"])
            self.assertFalse(replay["saved"])
            private = service.dispatch(admin,"list",{"project":PERSONAL,"layer":"agent"})["memories"]
            self.assertEqual([r["id"] for r in private],archived["ids"])
            self.assertIn("route-archived",private[0]["tags"])
            self.assertEqual(len(service.dispatch(admin,"list",{"project":"demo"})["memories"]),1)
            target = service.dispatch(admin,"project_manage",{"action":"create","name":"移动验证空间"})["project"]
            move = {"id":project_row["id"],"expected_revision":project_row["revision"],"project":target}
            with self.assertRaises(Problem):
                service.dispatch(writer,"memory_move",move)
            moved = service.dispatch(admin,"memory_move",move)["memory"]
            self.assertEqual((moved["project"],moved["layer"],moved["agent"]),(target,"agent","writer"))
            self.assertEqual(moved["content"],project_row["content"])
            self.assertIn("route-manual",moved["tags"])
            with self.assertRaises(Problem) as stale:
                service.dispatch(admin,"memory_move",dict(move,project=PERSONAL))
            self.assertEqual(stale.exception.status,409)
