"""本机摘要队列只用合成负载测试。"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import summary_outbox as outbox
import memory_client


@unittest.skipUnless(sys.platform == "win32", "使用 Windows DPAPI")
class SummaryQueueTest(unittest.TestCase):
    def setUp(self):
        # 凭据均为合成值，禁止回退读取 Windows 用户注册表及真实队列。
        self.enterContext(patch.dict(os.environ, TEST_ONLY="fixture-author-a"))
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(outbox, "BASE", self.base))
        self.enterContext(patch.object(outbox.time, "sleep"))
        self.config = {"endpoint": "https://fixture.invalid/memory", "key_env": "TEST_ONLY",
                       "queue_summaries": True}
        self.payload = {"session_id": "offline-fixture", "project": "demo", "turn_id": "a"}
        self.directory = outbox.queue_path()

    def test_changed_credential_cannot_replay_private_summary(self):
        outbox.submit(self.config, self.payload)
        job, = self.directory.glob("*.job")
        self.assertNotIn(b"fixture-author-a", outbox.protect(job.read_bytes(), True))
        os.environ["TEST_ONLY"] = "fixture-author-b"
        send = Mock(return_value={"ok": True})
        outbox.drain_jobs(self.directory, self.config, send)
        send.assert_not_called()
        self.assertTrue(job.with_suffix(".failed").exists())
        # 旧作者的隔离任务不占用新作者的同名轮次。
        outbox.submit(self.config, self.payload)
        outbox.drain_jobs(self.directory, self.config, send)
        self.assertEqual(send.call_count, 1)

    def test_unbound_legacy_packet_is_quarantined(self):
        job = self.directory / ("a" * 64 + ".job")
        legacy = {"binding": outbox.binding(self.config), "payload": self.payload}
        sealed = outbox.protect(json.dumps(legacy).encode())
        job.write_bytes(sealed)
        send = Mock(return_value={"ok": True})
        outbox.drain_jobs(self.directory, self.config, send)
        send.assert_not_called()
        self.assertEqual(job.with_suffix(".failed").read_bytes(), sealed)

    def test_change_between_check_and_http_request_cannot_leak_payload(self):
        outbox.submit(self.config, self.payload)

        def send(*args, **kwargs):
            os.environ["TEST_ONLY"] = "fixture-author-b"
            return memory_client.request(*args, **kwargs)

        with patch.object(memory_client.http.client, "HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"ok":true}'
            outbox.drain_jobs(self.directory, self.config, send)
            connect.assert_not_called()
        self.assertFalse(any(self.directory.glob("*.done")))

    def test_enqueue_during_retry_drains_without_another_wake(self):
        calls = []

        def send(config, op, payload, **kwargs):
            calls.append(payload["turn_id"])
            if len(calls) == 1:
                outbox.submit(config, dict(self.payload, turn_id="b"))
                raise OSError("offline")
            return {"ok": True}

        outbox.submit(self.config, self.payload)
        outbox.drain_jobs(self.directory, self.config, send)
        self.assertEqual(calls, ["a", "a", "b"])
        self.assertFalse(any(self.directory.glob("*.job")))

    def test_handoff_after_final_scan_does_not_retry_exhausted_job(self):
        # A 的重试已耗尽，B 在最后一次扫描结束、锁尚未释放时入队并唤醒另一 worker。
        (self.base / "client.local.json").write_text(json.dumps(self.config), encoding="utf8")
        outbox.submit(self.config, self.payload)
        drain = outbox.drain_jobs
        calls = []
        arrived = False

        def send(config, op, payload, **kwargs):
            calls.append(payload["turn_id"])
            return {"ok": payload["turn_id"] == "b"}

        def drain_then_enqueue(*args, **kwargs):
            nonlocal arrived
            result = drain(*args, **kwargs)
            if not arrived:
                arrived = True
                outbox.submit(self.config, dict(self.payload, turn_id="b"))
                outbox.main()
            return result

        with (patch.object(memory_client, "request", send), patch.object(sys, "path", sys.path.copy()),
              patch.object(outbox, "drain_jobs", drain_then_enqueue)):
            outbox.main()
        self.assertEqual(calls, ["a", "a", "a", "b"])
        self.assertEqual(len(list(self.directory.glob("*.job"))), 1)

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
            # 纳秒时间戳也可能连续出现三个 9。先校验类型，再对其余全部字段检查敏感行。
            self.assertIs(type(payload.pop("turn_at")), int)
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
                send.assert_called_once_with(config, "task_complete", payload,
                                             expected_key_hash=hashlib.sha256(b"fixture-author-a").hexdigest())
            self.assertFalse(job.exists())
            self.assertTrue(job.with_suffix(".done").exists())
            outbox.submit(config,payload)
            self.assertFalse(job.exists())
