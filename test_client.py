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

    def test_desktop_queue_after_host_event(self):
        """桌面附件必须等当前主会话事件被接受，失败、未映射和子任务均不入队。"""
        self.config.update(capture_attachments=True, attachment_scopes={"demo": {"inbox": str(self.workspace)}})
        data = dict(self.event, hook_event_name="UserPromptSubmit", turn_id="offline-turn", prompt="附件测试")
        with patch("attachment_inbox.schedule") as schedule:
            client.handle(data, self.config, lambda *_: {"ok":False})
            client.handle(dict(data, agent_id="child"), self.config, self.post)
            client.handle(dict(data, cwd=str(self.root)), self.config, self.post)
            schedule.assert_not_called()
            client.handle(data, self.config, lambda *_: {"ok":True})
            schedule.assert_called_once_with(data, self.config, "demo")

    def test_content_routing(self):
        """项目、跨项目歧义与个人安排分开保存，来源目录无法强制改变归属。"""
        self.config.update(default_private_project="codex-local-personal", route_by_content=True,
                           routing_aliases={"demo": ["演示项目"], "other": ["资料项目"]})
        self.config["projects"][str(self.root / "other")] = "other"
        self.run_event(
            hook_event_name="Stop",
            turn_id="fixture-turn",
            last_assistant_message=(
                "演示项目决定统一通过接口提交字段，并记录调用结果。\n"
                "已整理周末个人安排，傍晚在附近散步并记录观察。\n"
                "演示项目和资料项目都涉及这次配置，具体归属待验证。\n"
                "演示项目的密码需要更新。"
            ),
        )
        self.assertEqual([op for op, _ in self.requests], ["task_complete"])
        first, last = self.requests[0][1]["routes"]
        self.assertEqual(first["project"], "demo")
        self.assertEqual(last["project"], "codex-local-personal")
        self.assertIn("资料项目", last["summary"])
        self.assertNotIn("密码", str(self.requests))

    def test_local_clue_never_copies_table_or_extra_lines(self):
        """未成表的片段仅提供本机线索，超预算的后续普通行不上传。"""
        self.config.update(default_private_project="codex-local-personal", route_by_content=True,
                           semantic_project_routing=True, routing_aliases={"demo": ["星图平台"]})
        results = "\n".join(f"已完成第{i}项回归测试。" for i in range(16))
        for clue in ("| 项目 | 星图平台 | 内部详单 |", "归属 | 星图平台 | 已完成内部检查", "### 星图平台"):
            with self.subTest(clue=clue):
                self.run_event(hook_event_name="Stop", turn_id="fixture-turn",
                               last_assistant_message=results + "\n" + clue + "\n第十七行已完成复测。")
                payload = self.requests[-1][1]
                self.assertEqual(payload["turn_project"], "demo")
                self.assertEqual(payload["routes"][0]["summary"], results)
                self.assertNotIn("星图平台", str(payload))
                self.assertNotIn("内部", str(payload))
                self.assertNotIn("第十七行", str(payload))
        self.requests.clear()
        self.run_event(hook_event_name="Stop", turn_id="fixture-turn",
                       last_assistant_message="项目 | 星图平台已完成部署\n---|---\n| 已通过 | 验收 |")
        self.assertEqual(self.requests, [])

    def test_hint_ambiguity_and_exclusions(self):
        projects = {"/demo": "demo", "/other": "other"}
        aliases = {"demo": ["星图平台", "Hahah", "同名项目"], "other": ["资料系统", "9598", "同名项目"]}
        def hint(text):
            return client.turn_project(text, projects, aliases, "personal")

        for text in ("| 参考 | Hahah |", "| Hahah | 仅作示例 |", "顺便提及 Hahah", "| 同名项目 |",
                     "| 星图平台 | 资料系统 |", "| 总计 | 9598 条 |", "> Hahah", "~~~\n| Hahah |\n~~~",
                     "已完成 [查看](https://example.invalid/Hahah)", "| Hahah | 密钥已更新 |",
                     "| Hahah | C:\\tmp\\demo |", "| HahahSuite |", "| 外部未知项目 |"):
            with self.subTest(text=text):
                self.assertIsNone(hint(text))
        self.assertEqual(hint("| 迁移到 HAHAH | 成功 |"), "demo")
        self.assertEqual(hint("| 主项目 | `Hahah` |"), "demo")
        self.assertIsNone(hint("| 调用 | `/api/Hahah` |"))
        self.assertEqual(hint("| 主项目 | 星图平台 |\n| 联调 | 资料系统 |"), "demo")
        self.assertEqual(hint("## 9598 知识库"), "other")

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

    def test_token_context_before_summary_and_clues(self):
        """正常用量可保留，凭据行即使夹有用量说明也不参与项目判断。"""
        for line in (
            "本次不额外消耗 Token。", "已统计输入和输出 Tokens 的用量。",
            "模型的 Token 预算已更新。", "已修复 Token 过期后的刷新机制。",
            "已按 500 个 Token 计算费用。", "Updated token usage for this release.",
            "新版只提取摘要，不会额外消耗Token。", "已修复讨论 Token 时出现的误判。",
        ):
            with self.subTest(line=line):
                self.assertEqual(summarize(line, include_general=True), line)

        rejected = (
            "Token=abc", "token：示例值", "token 值为 abc", "Token 已更新为 abc",
            "token abc123", "TOKEN is short", "access_token = abc", "refreshToken: xyz",
            "Authorization: Bearer dummy", "密码已更新", "api_key=demo", "密钥是短值",
            "Token 用量已调整，token=abc", "Token 费用已更新，Token abc",
            "Token 用量正常，Ｔｏｋｅｎ＝abc", "Token 开销正常，Token 的值是 abc",
            "Token 计费，另附 sk-" + "t" * 14, "ghp_" + "s" * 14,
            "eyJtest.abc.xyz", "token \x60abc\x60", '"token": "abc"', "token | abc",
        )
        for fragment in rejected:
            with self.subTest(fragment=fragment):
                line = "星图平台已完成验证，" + fragment
                self.assertEqual(summarize(line, include_general=True), "")
                self.assertIsNone(client.turn_project(line, {"/demo": "demo"}, {"demo": ["星图平台"]}, "private"))

    def test_semantics_before_summary_budget(self):
        """先过滤再编码，末尾短句能进入摘要，安全检查仍在服务端重做。"""
        from hook_summary import recheck_summary

        short = "短句结合技术语义和本地向量模型判断。"
        first = [f"已完成第{i}项复核。" for i in range(16)]
        unsafe = "密码=synthetic_value"
        text = "\n".join(first + ["**上轮对话回放结果**", unsafe, short])
        with patch("hook_summary.turn_scores", return_value={short: 0.9}) as score:
            result = summarize(text, True)
            score.assert_called_once_with(first + [short])
        self.assertEqual(result.splitlines(), first[:15] + [short])
        self.assertEqual(recheck_summary(short + "\n" + unsafe), short)

    def test_concise_technical_lines(self):
        good = ["以上为合成样本测试结果。", "保留个人隐私隔离和敏感信息过滤。", "缓存生效", "索引就绪", "重复请求只执行一次。"]
        noise = ["**回放测试结果**", "### 接口测试报告", "日志配置：", "缓存生效，密码=synthetic_value"]
        self.assertEqual(summarize("\n".join(noise + good), True).splitlines(), good)

    def test_compact_outcomes_without_keywords(self):
        lines = ["优化整轮项目继承，技术明细跟随明确的主项目。", "保留简短的技术成果，过滤无实际内容的标题。"]
        raw = "\n".join(["**上轮对话回放结果**", *lines, "短句也要过滤，密码=synthetic_test。"])
        self.assertEqual(summarize(raw, True).splitlines(), lines)

    def test_substantive_lines_replace_headings(self):
        change = "优化项目归类，向量模型相关说明能正确关联主项目。"
        report = "回放测试结果：全部通过。"
        raw = "\n".join(["**回放测试结果**", "### 一、验收情况：", change, report])
        self.assertEqual(summarize(raw, True), change + "\n" + report)

    def test_credential_policy_is_not_a_credential_value(self):
        """允许正常策略描述，检查同一行中每个凭据词及短值。"""
        for line in (
            "正常的 Token 用量说明可以保留，疑似凭据继续整行过滤。",
            "已优化凭据和密钥的脱敏规则。", "已完成密钥轮换机制测试。",
            "密码过滤规则已更新。", "禁止明文保存访问凭据。",
        ):
            with self.subTest(line=line):
                self.assertEqual(summarize(line, include_general=True), line)
        for literal in ("密钥=ab", "凭据：甲乙", "密码是短值", "密钥 abc", "凭据已更新为 xx",
                        "API Key: short", "私钥如下", "密钥为abc", "Bearer abc", "口令=短值"):
            with self.subTest(literal=literal):
                text = "已更新凭据过滤规则，" + literal
                self.assertEqual(summarize(text, include_general=True), "")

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

    def test_explicit_http_uses_configured_origin(self):
        config = {
            "endpoint": "http://example.invalid/memory",
            "key_env": "fixture",
            "allow_http": True,
        }
        with (
            patch.object(client, "credential", return_value="fixture"),
            patch.object(client.http.client, "HTTPConnection") as connect,
        ):
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"ok":true}'
            self.assertTrue(client.request(config, "task_complete", {})["ok"])
            connect.assert_called_once_with("example.invalid", 80, timeout=4)
            connect.return_value.request.assert_called_once_with(
                "POST",
                "/memory/task_complete",
                b"{}",
                {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
            )
            connect.return_value.close.assert_called_once()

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
