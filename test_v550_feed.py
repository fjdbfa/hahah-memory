"""以两个合成项目成员验证通知、客户端上下文与最新修订，完全隔离线上数据。"""
import json
import unittest
from unittest.mock import patch

import memory_client
import memory_service as service
from memory_server import http, mcp
from memory_server.access import Principal
from memory_server.errors import Problem
from test_files import upload
from test_v5415_regressions import isolated

PROJECT = "demo"


class ProjectFileFeed(unittest.TestCase):
    def setUp(self):
        self.case = self.enterContext(isolated())
        self.writer = self.case.user
        self.peer = Principal("member", {"role": "writer", "projects": [PROJECT]})
        self.admin = Principal("admin", {"role": "admin"})
        self.reader = Principal("viewer", {"role": "writer", "projects": [PROJECT], "readonly_projects": [PROJECT]})

    def call(self, user, op, **values):
        return service.dispatch(user, op, dict(project=PROJECT, **values))

    def poll(self, user, start=False):
        return self.call(user, "session_start" if start else "session_poll",
                         session_id=self.case.payload["session_id"])

    def send(self, body, previous=None, name="plan.md", writer=None):
        ref = {} if previous is None else dict(file_id=previous["file_id"], expected_revision=previous["revision"])
        return self.call(writer or self.writer, "file_upload", **upload(name, body),
                         library="project", project_path="资料/" + name, **ref)["file"]

    def test_two_agents_pick_up_latest_without_resending(self):
        self.poll(self.peer, True)
        self.poll(self.reader, True)
        before = self.send("海岸线监测周期为四月。")
        self.assertIn("四月", json.dumps(self.poll(self.peer), ensure_ascii=False))
        current = self.send("海岸线监测周期改为六月。", before)
        for user in (self.peer, self.reader):
            result = self.poll(user)
            self.assertTrue(result["refreshed"])
            item, = result["project_files"]
            self.assertEqual(2, item["version"])
            self.assertEqual(current["file_id"], item["file_id"])
            ctx = memory_client.context_for("UserPromptSubmit", result)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("六月", ctx)
            self.assertNotIn("四月", ctx)
            self.assertNotIn("sha256", ctx)
            self.assertFalse(self.poll(user)["refreshed"])
        revision = self.send("海岸线监测周期改为八月。", current, writer=self.peer)
        self.assertEqual(current["file_id"], revision["file_id"])
        self.assertIn("八月", self.poll(self.writer, True)["project_files"][0]["excerpt"])
        self.assertEqual(3, self.call(self.reader, "context")["project_files"][0]["version"])

    def test_personal_files_never_enter_feed_and_archives_block_previews(self):
        self.poll(self.peer, True)
        self.call(self.writer, "file_upload", **upload("private.txt", "个人资料示例"))
        self.call(self.writer, "file_upload", layer="project", **upload("shared.txt", "作者共享资料示例"))
        self.assertFalse(self.poll(self.peer)["refreshed"])
        self.send("只对项目成员可见的资料。")
        self.call(self.admin, "project_manage", action="archive")
        self.assertFalse(self.call(self.peer, "context").get("project_files"))
        self.assertFalse(self.poll(self.peer).get("project_files"))
        self.call(self.admin, "project_manage", action="restore")
        self.assertEqual(1, len(self.poll(self.peer, True)["project_files"]))
        with self.assertRaises(Problem):
            self.poll(Principal(self.peer.name, {"role": "writer", "projects": []}))

    def test_coalescing_pagination_and_delete(self):
        self.poll(self.peer, True)
        old = [self.send("观察记录更新成功。" + str(i), name=f"survey{i}.md") for i in range(6)]
        revised = self.send("第六份记录复核通过。", old[-1], "survey5.md")
        self.send("第六份记录复核通过。", revised, "survey5.md")
        first = self.poll(self.peer)
        self.assertTrue(first["file_more"])
        entries = first["project_files"] + self.poll(self.peer)["project_files"]
        self.assertEqual(6, len({item["file_id"] for item in entries}))
        self.assertEqual([2], [item["version"] for item in entries if item["file_id"] == revised["file_id"]])
        self.assertFalse(self.poll(self.peer)["refreshed"])
        self.call(self.admin, "file_delete", file_id=revised["file_id"], expected_revision=revised["revision"])
        removed, = self.poll(self.peer)["project_files"]
        self.assertEqual("deleted", removed["kind"])
        self.assertNotIn("excerpt", removed)
        self.assertNotIn("第六份", json.dumps(self.call(self.peer, "changes"), ensure_ascii=False))

    def test_only_latest_evidence_and_restore_invalidate_ui(self):
        first = self.send("海岛浮标温度曲线。")
        new = self.send("高山草甸工单分析。", first, writer=self.peer)
        self.assertEqual([], self.call(self.reader, "file_search", q="浮标温度")["files"])
        self.assertEqual(2, self.call(self.reader, "search", q="草甸工单")["file_matches"][0]["version"])
        self.poll(self.peer, True)
        cursor = service.live.snapshot()["files"]
        restored = self.call(self.admin, "file_restore", file_id=first["file_id"],
                             expected_revision=new["revision"], version=1)["file"]
        self.assertNotEqual(cursor, service.live.snapshot()["files"])
        self.assertEqual(3, restored["version"])
        self.assertIn("浮标", self.poll(self.peer)["project_files"][0]["excerpt"])
        self.assertNotIn("草甸", json.dumps(self.call(self.reader, "context"), ensure_ascii=False))

    def test_sql_text_only_and_file_only_space(self):
        row = self.send("CREATE TABLE sample_report (id INTEGER PRIMARY KEY);", name="schema.sql")
        self.assertEqual("project", row["library"])
        self.assertIn("sample_report", self.call(self.reader, "context")["project_files"][0]["excerpt"])
        visible = self.call(self.admin, "projects")["projects"]
        self.assertEqual(1, next(p["file_count"] for p in visible if p["project"] == PROJECT))
        self.assertEqual([], self.call(self.reader, "list")["memories"])

    def test_mcp_and_http_contract(self):
        tools = {item["name"]: item["inputSchema"] for item in mcp.tools_for(self.admin)}
        self.assertIn("file_restore", http.POST)
        self.assertIn("memory_file_restore", tools)
        for key in ("upload", "list", "search"):
            fields = tools["memory_file_" + key]["properties"]
            self.assertIn("project_path", fields)
            self.assertIn("project", fields["library"]["enum"])
        self.send("海岸线监测新计划。")
        output = {}
        service.project_notices(self.reader, "list", {"project": PROJECT}, output)
        self.assertEqual(1, output["project_files"][0]["version"])
        self.assertEqual([], output["notifications"])

    def test_context_is_bounded_json_even_with_many_changes(self):
        data = {"refreshed": True, "memories": [{"id": i, "content": "甲" * 500} for i in range(6)],
                "project_files": [{"file_id": str(i), "filename": "说明" * 60 + ".txt", "kind": "updated",
                                   "project": PROJECT, "version": 3, "excerpt": "六月" * 500} for i in range(3)]}
        rendered = memory_client.context_for("UserPromptSubmit", data)["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(rendered), 2500)
        result = json.loads(rendered.split("\n", 1)[1])
        self.assertEqual(3, len(result["project_files"]))
        self.assertIn("六月", result["project_files"][0]["excerpt"])

    def test_sync_lookup_is_a_scoped_encoded_get(self):
        with (patch.object(memory_client, "credential", return_value="fixture"),
              patch.object(memory_client.http.client, "HTTPSConnection") as connect):
            reply = connect.return_value.getresponse.return_value.__enter__.return_value
            reply.status = 200
            reply.read.return_value = b'{"ok":true,"files":[]}'
            data = {"project": PROJECT, "library": "project", "project_path": "a&b/a b.txt"}
            cfg = {"endpoint": "https://example.invalid/memory", "key_env": "TEST_ONLY"}
            memory_client.request(cfg, "file_list", data)
            method, url = connect.return_value.request.call_args.args[:2]
            self.assertEqual("GET", method)
            self.assertIn("project_path=a%26b%2Fa+b.txt", url)
            reply.status = 409
            with self.assertRaises(OSError) as conflict:
                memory_client.request(cfg, "file_upload", {})
            self.assertEqual(409, conflict.exception.status)
