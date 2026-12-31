"""双 Agent 验收。真实回环 HTTP、MCP、桌面监听子进程，只接触临时文件和合成身份。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener

import memory_client as client
import memory_service as service
import project_sync
import stage
from test_files import package, upload
from test_routing_reliability import OFFLINE
from test_v5415_regressions import isolated


def workbook(amount):
    """模拟 Excel 中对同一行数据的连续修订。"""
    return package({
        "xl/workbook.xml": '<w xmlns:r="rel"><sheet name="明细" r:id="a"/></w>',
        "xl/_rels/workbook.xml.rels": '<w><rel Id="a" Target="worksheets/sheet2.xml"/></w>',
        "xl/sharedStrings.xml": "<w><si><t>年度预算</t></si></w>",
        "xl/worksheets/sheet2.xml": f'<w><row r="9"><c t="s"><v>0</v></c><c><v>{amount}</v></c></row></w>',
    })


class TwoAgentSync(unittest.TestCase):
    def setUp(self):
        self.enterContext(isolated())
        stage.configure(service.BASE)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd()))).resolve()
        self.source = self.root / "授权资料"
        self.source.mkdir()
        self.book = self.source / "计划.xlsx"
        self.server = service.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/memory"
        self.keys = {p.name: p.read_text() for p in (service.BASE / "keys").iterdir()}
        self.enterContext(patch.dict(os.environ, TEST_WRITER=self.keys["writer-a"], TEST_PEER=self.keys["writer-b"]))
        self.enterContext(patch.object(client, "BASE", self.root))
        for name in ("project_sync.py", "memory_client.py", "hook_summary.py", "attachment_inbox.py"):
            shutil.copyfile(Path(__file__).with_name(name), self.root / name)
        self.config = {"projects": {str(self.source): "demo"}, "endpoint": self.url, "allow_http": True,
                       "key_env": "TEST_WRITER"}
        (self.root / "client.local.json").write_text(json.dumps(self.config), encoding="utf-8")

    def mcp(self, op, who="writer-b", **values):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "memory_" + op, "arguments": {"project": "demo", **values}}}
        headers = {"Authorization": "Bearer " + self.keys[who], "Content-Type": "application/json"}
        http = Request(self.url + "/mcp", data=json.dumps(request).encode(), headers=headers)
        with build_opener(ProxyHandler({})).open(http, timeout=15) as response:
            return json.loads(json.load(response)["result"]["content"][0]["text"])

    def hook(self, event):
        data = dict(OFFLINE, hook_event_name=event, cwd=str(self.source))
        # 模拟同一客户端里的第二个凭据，后台监听只允许属于上传者。
        return client.handle(data, dict(self.config, key_env="TEST_PEER"),
                             lambda cfg, name, body: client.request(cfg, name, body))

    def wait_for(self, predicate):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            self.assertIsNone(self.watcher.poll(), "同步监听提前退出")
            current = project_sync.list_bindings()
            if current and predicate(current[0]):
                return
            time.sleep(0.2)
        self.fail("未收到预期同步回执，状态为 " + str([r.get("status") for r in current]))

    def test_bound_excel_latest_version_and_concurrent_edit(self):
        (self.root / "未授权.txt").write_text("不在绑定范围内", encoding="utf-8")
        self.book.write_bytes(workbook(345))
        self.hook("SessionStart")
        with patch.object(project_sync, "kick"):
            bound = project_sync.bind("demo", self.source, "年度")
        self.watcher = subprocess.Popen(
            [sys.executable, "-I", "-B", "project_sync.py", "watch", "--interval", "1"],
            cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.addCleanup(self.stop_watcher)
        self.wait_for(lambda row: row["status"] == "synced")
        first, = self.mcp("file_list", library="project")["files"]
        self.assertEqual(("年度/计划.xlsx", 1), (first["project_path"], first["version"]))
        self.assertIn("345", str(self.hook("UserPromptSubmit")))
        replacement = self.source / "保存中.tmp"
        replacement.write_bytes(workbook(789))
        replacement.replace(self.book)
        self.wait_for(lambda row: any(item.get("version") == 2 for item in row["files"]))
        context = str(self.hook("UserPromptSubmit"))
        self.assertIn("789", context)
        self.assertNotIn("年度预算 | 345", context)
        self.assertEqual({}, self.hook("UserPromptSubmit"))
        detail = self.mcp("file_read", file_id=first["file_id"])
        self.assertEqual(2, detail["file"]["version"])
        self.assertIn("789", detail["chunks"][0]["text"])
        self.assertNotIn(str(self.root), str(detail))
        self.assertNotIn("content_base64", detail)
        self.assertEqual(2, self.mcp("file_search", q="789")["files"][0]["version"])
        self.assertEqual(1, self.mcp("file_list", library="project")["total"])
        fields = dict(library="project", file_id=first["file_id"], project_path=first["project_path"],
                      **upload(self.book.name, workbook(901)))
        stale = self.mcp("file_upload", expected_revision=first["revision"], **fields)
        self.assertEqual(409, stale["status"])
        updated = self.mcp("file_upload", expected_revision=detail["file"]["revision"], **fields)
        self.assertEqual((3, "writer-b"), (updated["file"]["version"], updated["file"]["updated_by"]))
        self.book.write_bytes(workbook(999))
        self.wait_for(lambda row: row["status"] == "conflict")
        verified = self.mcp("file_read", who="writer-a", file_id=first["file_id"])
        self.assertIn("901", verified["chunks"][0]["text"])
        self.assertEqual(3, verified["file"]["version"])
        self.assertTrue(project_sync.unbind(bound["id"]))
        self.assertEqual(0, self.watcher.wait(timeout=8))

    def stop_watcher(self):
        if self.watcher.poll() is None:
            self.watcher.terminate()
            self.watcher.wait(timeout=8)
