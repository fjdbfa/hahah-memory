"""本机摘要队列只用合成负载测试。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import summary_outbox as outbox


@unittest.skipUnless(sys.platform == "win32", "使用 Windows DPAPI")
class SummaryQueueTest(unittest.TestCase):
    def test_persist_retry_acknowledge_and_deduplicate(self):
        config = {"endpoint": "https://fixture.invalid/memory", "key_env": "TEST_ONLY"}
        payload = {"session_id": "offline-fixture", "project": "demo", "turn_id": "turn",
                   "routes": [{"project": "demo", "summary": "合成结果仅用于测试。"}]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(outbox,"BASE",Path(tmp)):
            outbox.submit(config,payload)
            outbox.submit(config,payload)
            directory = Path(tmp) / "pending-summaries"
            job, = directory.glob("*.job")
            self.assertNotIn(b"offline-fixture",job.read_bytes())
            self.assertEqual(json.loads(outbox.protect(job.read_bytes(), True))["payload"],payload)
            with patch.object(outbox.time,"sleep"):
                send = Mock(side_effect=OSError("offline"))
                outbox.drain_jobs(directory,config,send)
                self.assertTrue(job.exists())
                self.assertEqual(send.call_count,3)
                send = Mock(return_value={"ok":True, "saved":False, "ids":[1]})
                outbox.drain_jobs(directory,config,send)
                send.assert_called_once_with(config,"task_complete",payload)
            self.assertFalse(job.exists())
            self.assertTrue(job.with_suffix(".done").exists())
            outbox.submit(config,payload)
            self.assertFalse(job.exists())
