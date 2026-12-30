"""本机摘要队列只用合成负载测试。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import summary_outbox as outbox
import memory_client


@unittest.skipUnless(sys.platform == "win32", "使用 Windows DPAPI")
class SummaryQueueTest(unittest.TestCase):
    def test_table_clue_queue_contains_only_id_and_filtered_summary(self):
        """用合成事件检查解密后的负载，表格、原始回复、路径和敏感行都不能进入队列。"""
        with tempfile.TemporaryDirectory() as tmp, patch.object(outbox, "BASE", Path(tmp)), patch.object(outbox, "kick"):
            config = {
                "endpoint": "https://fixture.invalid/memory", "key_env": "TEST_ONLY",
                "projects": {tmp: "demo"}, "routing_aliases": {"demo": ["星图平台"]},
                "queue_summaries": True, "semantic_project_routing": True,
                "route_by_content": True, "default_private_project": "codex-local-personal",
            }
            event = {
                "session_id": "offline-fixture", "turn_id": "turn", "cwd": tmp, "hook_event_name": "Stop",
                "last_assistant_message": (
                    "已完成线上部署。\n| 星图平台 | 内部标记 |\n密码已更新。\n"
                    "本轮不额外消耗 Token。\n已核对 Token 费用，token=demo_value。\n"
                    "凭据过滤规则已更新。\n已优化密钥过滤，密钥=demo_value\n"
                    "指标|优化前|优化后\n---|---|---\n耗时|12ms|8ms\nToken|x|999"
                ),
            }
            memory_client.handle(event, config, Mock(side_effect=AssertionError("禁止访问外网")))
            job, = outbox.queue_path().glob("*.job")
            packet = outbox.protect(job.read_bytes(), decrypt=True)
            payload = json.loads(packet)["payload"]
            self.assertEqual(payload["turn_project"], "demo")
            self.assertEqual(payload["routes"][0]["summary"], "已完成线上部署。\n本轮不额外消耗 Token。\n"
                             "凭据过滤规则已更新。\n指标 耗时，优化前 12ms，优化后 8ms。")
            for excluded in ("星图平台", "内部标记", "密码", "demo_value", "999", "|", "last_assistant_message", tmp):
                self.assertNotIn(excluded, str(payload))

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
