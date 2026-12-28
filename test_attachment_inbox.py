"""仅用临时目录、合成消息和本地回执验证桌面附件的授权边界及重试行为。"""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import attachment_inbox as inbox


def header(file):
    return (f"\n{inbox.MARKER}\n\n## {file.name}: {file.as_posix()}\n\n"
            f"{inbox.WARNING}\n\n## My request:\n上传这个\n")


@unittest.skipUnless(sys.platform == "win32", "Windows DPAPI 和重解析点测试")
class DesktopFiles(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.folder = self.root / "附件"
        self.folder.mkdir()
        self.path = self.folder / "新文件.txt"
        self.path.write_bytes(b"first synthetic sample")
        self.scope = {"inbox": str(self.folder), "files": [], "clipboard": True}
        self.config = {"capture_attachments":True, "attachment_scopes":{"demo":self.scope}}
        self.event = {"turn_id":"sample-turn", "hook_event_name":"UserPromptSubmit", "prompt":header(self.path)}

    def test_file_and_private_metadata(self):
        item, = inbox.collect(self.event,self.config,"demo")
        self.assertEqual(item["layer"], "agent")
        self.assertNotIn(str(self.root), str(item))
        self.assertEqual(base64.b64decode(item["content_base64"]), self.path.read_bytes())
        self.path.write_bytes(b"second synthetic sample")
        self.assertEqual(item["source_id"], next(inbox.collect(self.event,self.config,"demo"))["source_id"])

    def test_text_quotations_and_wrong_scope(self):
        for sample in [str(self.path), "引用\n"+header(self.path), header(self.path).replace(inbox.WARNING,"")]:
            self.assertFalse(inbox.mentions(sample))
        self.assertFalse(list(inbox.collect(self.event,self.config,"other")))
        self.assertFalse(list(inbox.collect({**self.event,"turn_id":""},self.config,"demo")))

    def test_out_of_scope_and_links(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(b"sample denied")
        for path in [outside,self.folder/".."/outside.name,Path("//example.invalid/share/name.txt")]:
            self.assertIsNone(inbox.authorized_bytes(path.name,str(path),self.scope))
        self.scope["files"]=[str(outside)]
        self.assertEqual(inbox.authorized_bytes(outside.name,str(outside),self.scope),outside.read_bytes())
        linked = self.folder / "link.txt"
        os.link(outside, linked)
        self.assertIsNone(inbox.authorized_bytes(linked.name,str(linked),self.scope))

    def test_clipboard_age(self):
        directory = self.root / "Temp"
        directory.mkdir()
        image = directory / "codex-clipboard-01122334-4567-4567-8888-112233445566.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\ntest")
        with patch.dict(os.environ,{"LOCALAPPDATA":str(self.root)}):
            self.assertTrue(inbox.authorized_bytes(image.name,str(image),self.scope))
            with patch.object(inbox.time,"time",return_value=time.time()+400):
                self.assertIsNone(inbox.authorized_bytes(image.name,str(image),self.scope))

    def test_turn_bound_fallback(self):
        file = self.root/".codex"/"sessions"/"sample.jsonl"
        file.parent.mkdir(parents=True)
        item = {"type":"UserMessage","content":[{"type":"text","text":header(self.path)}]}
        evt = {"type":"event_msg","payload":{"type":"item_completed","turn_id":"sample-turn","item":item}}
        file.write_text(json.dumps(evt)+"\n",encoding="utf8")
        with patch.object(Path,"home",return_value=self.root):
            stop = {"turn_id":"sample-turn","hook_event_name":"Stop","transcript_path":str(file)}
            self.assertEqual(len(list(inbox.collect(stop,self.config,"demo"))),1)
            stop["turn_id"]="another-turn"
            self.assertFalse(list(inbox.collect(stop,self.config,"demo")))

    def test_encrypted_queue_and_retry(self):
        with patch.object(inbox,"BASE",self.root), patch.object(inbox.subprocess,"Popen"):
            inbox.schedule(self.event,self.config,"demo")
            inbox.schedule(self.event,self.config,"demo")
            job, = (self.root/"pending-files").glob("*.job")
            self.assertNotIn(base64.b64encode(self.path.read_bytes()),job.read_bytes())
            packet=json.loads(inbox.protect(job.read_bytes(),True))
            self.assertEqual(packet["target"],inbox.binding(self.config))
            self.assertNotEqual(packet["target"],inbox.binding({**self.config,"endpoint":"different"}))
            with patch.object(inbox.time,"sleep"), patch("memory_client.request") as send:
                (self.root/"client.local.json").write_text(json.dumps(self.config),encoding="utf8")
                send.side_effect = [OSError(),{"ok":True,"file":{"layer":"agent","file_id":"sample"}}]
                inbox.drain()
                self.assertEqual(send.call_count,2)
                inbox.schedule(self.event,self.config,"demo")
                self.assertFalse(job.exists())
                self.assertTrue(job.with_suffix(".done").exists())
