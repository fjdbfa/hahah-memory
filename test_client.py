"""只使用合成事件，禁止测试访问外网或读取用户密钥。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory_client as client
from hook_summary import summarize


class AdapterTest(unittest.TestCase):
    """覆盖目录隔离、输入过滤、宿主契约以及网络失败。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / "allowed"
        self.workspace.mkdir()
        self.config = {"projects": {str(self.workspace): "demo"}}
        self.event = {
            "session_id": "fixture-main",
            "cwd": str(self.workspace),
            "hook_event_name": "SessionStart",
        }
        self.requests = []

    def post(self, config, op, body):
        self.requests.append((op, body))
        return {
            "ok": True,
            "refreshed": True,
            "memories": [
                {"id": 1, "layer": "project", "content": "项目记录"},
                {"id": 2, "layer": "agent", "content": "作者私有"},
            ],
        }

    def run_event(self, **extras):
        return client.handle(dict(self.event, **extras), self.config, self.post)

    def test_host_events(self):
        context = self.run_event()["hookSpecificOutput"]
        self.assertEqual("SessionStart", context["hookEventName"])
        self.assertIn("项目记录", context["additionalContext"])
        self.assertNotIn("作者私有", context["additionalContext"])
        self.run_event(hook_event_name="UserPromptSubmit", prompt="问题不上传")
        self.run_event(
            hook_event_name="Stop",
            turn_id="fixture-turn",
            last_assistant_message="已完成部署。\n密码已经更新\n用户原文",
        )
        self.run_event(hook_event_name="SessionEnd", transcript_path="不会读取")
        self.assertEqual([item[0] for item in self.requests], list(client.EVENTS.values()))
        self.assertEqual("已完成部署。", self.requests[2][1]["summary"])
        self.assertEqual(set(self.requests[1][1]), {"project", "session_id"})
        self.assertNotIn("不会读取", json.dumps(self.requests, ensure_ascii=False))

    def test_attachment_bytes_only(self):
        event = {
            "hook_event_name": "UserPromptSubmit",
            "memory_attachments": [
                {"filename": "no-path.txt", "path": "never-read"},
                {
                    "filename": "sample.txt",
                    "source_id": "note",
                    "content_base64": "YQ==",
                    "layer": "project",
                    "agent": "spoof",
                },
            ],
        }
        self.run_event(**event)
        self.assertEqual([r[0] for r in self.requests], ["session_poll"])
        self.config["capture_attachments"] = True
        self.run_event(**dict(event, session_id=""))
        self.run_event(**event)
        self.assertEqual(
            self.requests[1],
            (
                "file_upload",
                {
                    "project": "demo",
                    "filename": "sample.txt",
                    "source_id": "note",
                    "content_base64": "YQ==",
                },
            ),
        )
        self.assertEqual(len(self.requests), 3)

    def test_unmapped_and_missing_ids(self):
        for data in (
            {"cwd": str(self.root)},
            {"session_id": ""},
            {"agent_id": "child"},
            {"hook_event_name": "Unknown"},
            {"hook_event_name": "Stop", "last_assistant_message": "已完成测试"},
        ):
            self.assertEqual({}, self.run_event(**data))
        self.assertFalse(self.requests)
        sub = self.workspace / "sub"
        sub.mkdir()
        self.assertEqual("demo", client.project_for(str(sub), self.config["projects"]))
        self.config["projects"][str(sub)] = "nested"
        self.assertEqual("nested", client.project_for(str(sub), self.config["projects"]))

    def test_sensitive_and_code(self):
        for value in (
            "已完成 password=example",
            "已部署 192.0.2.1",
            "已更新密钥",
            "已实现验证吗？",
            "已测试 a@example.com",
            "已生成 " + ("x" * 42),
            "```\n已完成脚本部署\n```",
            r"已更新 C:\private\doc",
            "已完成 /tmp/private/data",
            "已更新 Bearer test",
        ):
            self.assertEqual("", summarize(value))
        self.assertEqual("已完成部署", summarize("已完成部署 https://example.invalid/deploy"))
        self.assertEqual("", summarize(None))
        self.assertEqual("", summarize("已完成" + "长" * 20000))

    def test_https_only(self):
        for url in (
            "http://example.invalid/memory",
            "https://u@example.invalid/memory",
            "https://example.invalid/memory?key",
        ):
            with self.assertRaises(ValueError):
                client.request({"endpoint": url}, "session_end", {})

    def test_context_budget_and_poll(self):
        self.assertEqual({}, client.context_for("UserPromptSubmit", {"refreshed": False}))
        result = client.context_for(
            "SessionStart",
            {"refreshed": True, "memories": [{"id": i, "content": "长" * 2000} for i in range(10)]},
        )
        self.assertLess(len(result["hookSpecificOutput"]["additionalContext"]), 2500)

    def test_http_failure_does_not_follow_redirect(self):
        config = {"endpoint": "https://example.invalid/memory", "key_env": "fixture"}
        with (
            patch.object(client, "credential", return_value="fixture"),
            patch.object(client.http.client, "HTTPSConnection") as connect,
        ):
            connect.return_value.getresponse.return_value.__enter__.return_value.status = 302
            with self.assertRaises(OSError):
                client.request(config, "session_end", {})
            connect.assert_called_once()
            connect.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
