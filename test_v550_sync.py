"""项目文件单向同步。仅使用临时目录、合成凭据和内存服务。"""

import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import memory_client


def sha(data):
    return hashlib.sha256(data).hexdigest()


def link_directory(source, target):
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(source), str(target))
    else:
        target.symlink_to(source, target_is_directory=True)


class SyncTests(unittest.TestCase):
    def setUp(self):
        import project_sync
        self.sync = project_sync
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.base = self.root / "client"
        self.base.mkdir()
        self.folder = self.root / "样本"
        self.folder.mkdir()
        self.note = self.folder / "说明.md"
        self.note.write_bytes(b"draft number one")
        self.config = self.base / "client.local.json"
        self.target = {"endpoint": "https://sample.invalid/memory", "key_env": "TEST_SYNC_ONLY"}
        self.config.write_text(json.dumps(self.target), encoding="utf8")
        self.author = "synthetic-author-A"
        self.enterContext(patch.object(memory_client, "BASE", self.base))
        self.enterContext(patch.object(memory_client, "credential", side_effect=lambda _: self.author))
        self.post = self.enterContext(patch.object(memory_client, "request", side_effect=self.request))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen"))
        self.sleep = self.enterContext(patch.object(self.sync.time, "sleep"))
        self.files = {}
        self.writes = []
        self.offline = False
        self.lose_receipt = False
        self.race = False

    def save(self, name, raw):
        version = self.files.get(name, {}).get("version", 0) + 1
        self.files[name] = dict(project="demo", library="project", project_path=name,
                                filename=name.split("/")[-1], sha256=sha(raw), file_id=sha(name.encode()),
                                revision=f"rev-{version}", version=version, latest=version,
                                updated_by="fixture", can_write=True)

    def request(self, config, op, body, *, expected_key_hash):
        self.assertEqual(expected_key_hash, sha(self.author.encode()))
        self.assertEqual(config, self.target)
        self.assertEqual(body["project"], "demo")
        self.assertEqual(body["library"], "project")
        name = body["project_path"]
        self.assertNotIn(str(self.folder), str(body))
        self.assertNotIn(self.author, str(body))
        if self.offline:
            raise OSError(self.author)
        previous = self.files.get(name)
        if op == "file_list":
            self.assertEqual(set(body), {"project", "library", "project_path"})
            return {"ok": True, "total": int(bool(previous)), "files": [previous.copy()] if previous else []}
        self.assertEqual(op, "file_upload")
        fields = {"project", "library", "project_path", "filename", "content_base64"}
        if previous:
            self.assertEqual(body["file_id"], previous["file_id"])
            self.assertEqual(body["expected_revision"], previous["revision"])
            fields.update(("file_id", "expected_revision"))
        self.assertEqual(set(body), fields)
        self.assertEqual(body["filename"], name.split("/")[-1])
        raw = base64.b64decode(body["content_base64"], validate=True)
        self.writes.append((name, raw))
        if self.race:
            self.race = False
            self.save(name, b"concurrent edit")
            error = OSError()
            error.status = 409
            raise error
        self.save(name, raw)
        if self.lose_receipt:
            self.lose_receipt = False
            raise OSError(self.author)
        return {"ok": True, "file": self.files[name].copy(), "duplicate": False}

    def cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(self.sync.main(list(args)), 0)
        return json.loads(output.getvalue())

    def test_cli_single_file_restarts_identical_bytes_atomic_replace_and_unbind(self):
        (self.folder / "其他.txt").write_bytes(b"unbound")
        self.assertFalse(self.sync.kick())
        self.spawn.assert_not_called()
        args = ("bind", "--project", "demo", "--path", str(self.note), "--prefix", "小组/交付")
        identifier = self.cli(*args)["id"]
        self.assertEqual(identifier, self.cli(*args)["id"])
        self.assertEqual([item["id"] for item in self.cli("list")], [identifier])
        self.assertEqual(self.cli("once")[0]["status"], "synced")
        self.note.touch()
        self.cli("once")
        remote = "小组/交付/说明.md"
        self.assertEqual(self.writes, [(remote, b"draft number one")])
        replacement = self.folder / "临时.tmp"
        replacement.write_bytes(b"draft number two")
        replacement.replace(self.note)
        self.cli("once")
        self.assertEqual(self.files[remote]["version"], 2)
        self.assertEqual(self.writes[-1], (remote, b"draft number two"))
        self.note.unlink()
        self.assertEqual(self.cli("once")[0]["status"], "missing")
        self.assertEqual(self.files[remote]["version"], 2)
        self.cli("unbind", "--id", identifier)
        self.note.write_bytes(b"ignored")
        self.assertEqual(self.cli("once"), [])
        self.assertEqual(len(self.writes), 2)

    def test_directory_only_includes_safe_regular_files(self):
        for name in (".env.md", ".env", ".git/info.txt", "secrets/sheet.csv", "api-key.txt", "key.txt",
                     "token.csv", "passwords.docx", "~$draft.xlsx", "file.tmp.md", "client.local.json",
                     "private.pem", "empty.docx", "payload.exe", "配置/密码.txt", "a" * 181 + ".md"):
            item = self.folder / name
            item.parent.mkdir(exist_ok=True)
            item.write_bytes(b"" if "empty" in name else b"must not leave")
        with (self.folder / "big.pdf").open("wb") as stream:
            stream.truncate(10 * 1024 * 1024 + 1)
        outside = self.root / "other"
        outside.mkdir()
        external = outside / "unbound.txt"
        external.write_bytes(b"other")
        os.link(external, self.folder / "hardlink.txt")
        link_directory(outside, self.folder / "jump")
        with self.assertRaises(ValueError):
            self.sync.bind("demo", self.folder / "jump" / external.name)
        self.sync.bind("demo", self.folder)
        self.sync.once()
        nested = self.folder / "资料"
        nested.mkdir()
        (nested / "脚本.sql").write_bytes(self.note.read_bytes())
        self.sync.once()
        self.assertEqual([name for name, _ in self.writes], ["说明.md", "资料/脚本.sql"])

    def test_invalid_bind_targets_and_replaced_ancestors_never_expand_scope(self):
        for path in (self.root.anchor, Path.home(), self.folder / ".." / self.folder.name,
                     self.config, self.folder / ".env", self.folder / "key.txt"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.sync.bind("demo", path)
        for prefix in ("/root", "../escape", "c:/root", "bad\\path", ".hidden", "foo//bar", "a" * 512):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                self.sync.bind("demo", self.note, prefix)
        for project in ("", "codex-local-personal", "a/../b", "!" * 2):
            with self.assertRaises(ValueError):
                self.sync.bind(project, self.note)
        self.sync.bind("demo", self.note)
        moved = self.folder.rename(self.root / "replaced")
        link_directory(moved, self.folder)
        self.assertNotEqual(self.sync.once()[0]["status"], "synced")
        self.post.assert_not_called()

    def test_conflicting_first_bind_and_changed_revision_never_overwrite(self):
        self.save(self.note.name, b"another author's work")
        self.sync.bind("demo", self.note)
        self.assertEqual(self.sync.once()[0]["status"], "conflict")
        self.assertFalse(self.writes)
        self.note.write_bytes(b"another author's work")
        self.assertEqual(self.sync.once()[0]["status"], "synced")
        self.note.write_bytes(b"my revision")
        self.sync.once()
        self.save(self.note.name, b"their newer revision")
        self.note.write_bytes(b"my newer revision")
        self.assertEqual(self.sync.once()[0]["status"], "conflict")
        self.assertEqual(self.sync.list_bindings()[0]["status"], "conflict")
        self.sync.once()
        self.assertEqual(self.writes, [(self.note.name, b"my revision")])

    def test_local_filename_matches_normalized_project_receipt(self):
        # 本机分解字符的文件名与项目库 NFC 规范化后的名字应指向同一份文件。
        note = self.folder / "cafe\u0301.md"
        note.write_bytes(b"draft")
        self.sync.bind("demo", note, "re\u0301sume\u0301")
        self.assertEqual("synced", self.sync.once()[0]["status"])
        self.assertEqual([("résumé/café.md", b"draft")], self.writes)
        note.write_bytes(b"revision")
        self.assertEqual("synced", self.sync.once()[0]["status"])
        self.assertEqual(2, self.files["résumé/café.md"]["version"])

    def test_rejected_file_is_not_uploaded_on_every_poll(self):
        self.sync.bind("demo", self.note)
        rejected = OSError()
        rejected.status = 403
        self.post.side_effect = [{"ok": True, "files": [], "total": 0}, rejected]
        self.assertEqual("paused", self.sync.once()[0]["status"])
        self.post.side_effect = self.request
        self.assertEqual("paused", self.sync.once()[0]["status"])
        self.assertEqual([], self.writes)
        self.note.write_bytes(b"approved replacement")
        self.assertEqual("synced", self.sync.once()[0]["status"])
        self.assertEqual([(self.note.name, b"approved replacement")], self.writes)

    def test_network_outage_lost_receipt_and_concurrent_editor(self):
        self.sync.bind("demo", self.note)
        self.offline = True
        self.assertEqual(self.sync.once()[0]["status"], "retry")
        self.offline = False
        self.lose_receipt = True
        self.assertEqual(self.sync.once()[0]["status"], "retry")
        self.assertEqual(self.sync.once()[0]["status"], "synced")
        self.assertEqual(len(self.writes), 1)
        self.note.write_bytes(b"local change")
        self.race = True
        self.assertEqual(self.sync.once()[0]["status"], "conflict")
        self.sync.once()
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(self.files[self.note.name]["sha256"], sha(b"concurrent edit"))
        for path in self.base.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.author.encode(), path.read_bytes())
                self.assertNotIn(b"draft number one", path.read_bytes())

    def test_changed_endpoint_or_author_and_untrusted_remote_fields(self):
        self.sync.bind("demo", self.note)
        self.author = "synthetic-author-B"
        self.assertEqual(self.sync.once()[0]["status"], "paused")
        self.author = "synthetic-author-A"
        self.config.write_text(json.dumps(dict(self.target, endpoint="https://other.invalid/memory")))
        self.assertEqual(self.sync.once()[0]["status"], "paused")
        self.post.assert_not_called()
        self.config.write_text(json.dumps(self.target))
        self.save(self.note.name, self.note.read_bytes())
        self.files[self.note.name]["project_path"] = "../unbound.txt"
        self.sync.once()
        self.note.write_bytes(b"modification")
        self.sync.once()
        self.assertFalse(self.writes)
        self.assertNotIn("unbound.txt", str(self.sync.list_bindings()))

    def test_change_during_settle_window_waits_until_next_pass(self):
        self.sync.bind("demo", self.note)
        self.sleep.side_effect = lambda _: self.note.write_bytes(b"finished")
        self.sync.once()
        self.assertFalse(self.writes)
        self.sleep.side_effect = None
        self.sync.once()
        self.assertEqual(self.writes, [(self.note.name, b"finished")])

    def test_sensitive_text_and_sensitive_ancestors_are_excluded(self):
        private = self.folder / "credentials"
        private.mkdir()
        nested = private / "notes.txt"
        nested.write_bytes(b"private")
        with self.assertRaises(ValueError):
            self.sync.bind("demo", nested)
        for name, text in (("backup.txt", "password=synthetic-only"),
                           ("input.sql", 'api_key: "synthetic-only"'),
                           ("log.csv", "token,synthetic-only")):
            (self.folder / name).write_text(text, encoding="utf8")
        self.sync.bind("demo", self.folder)
        self.sync.once()
        self.assertEqual(self.writes, [(self.note.name, b"draft number one")])

    def test_unbind_while_query_in_flight_stops_upload_and_cannot_revive_binding(self):
        first = self.sync.bind("demo", self.note)

        def revoke(*args, **kwargs):
            response = self.request(*args, **kwargs)
            with self.assertRaises(BlockingIOError):
                self.sync.once()
            self.sync.unbind(first["id"])
            return response

        self.post.side_effect = revoke
        self.assertEqual(self.sync.once(), [])
        self.assertFalse(self.writes)
        self.assertFalse(self.sync.list_bindings())

    def test_change_of_author_between_query_and_upload_cancels_write(self):
        self.sync.bind("demo", self.note)

        def rotate(*args, **kwargs):
            response = self.request(*args, **kwargs)
            self.author = "synthetic-author-B"
            return response

        self.post.side_effect = rotate
        self.assertEqual(self.sync.once()[0]["status"], "paused")
        self.assertFalse(self.writes)

    def test_no_blind_recreation_after_remote_removal_and_no_duplicate_after_update_receipt_loss(self):
        self.sync.bind("demo", self.note)
        self.sync.once()
        self.note.write_bytes(b"new version")
        self.lose_receipt = True
        self.assertEqual(self.sync.once()[0]["status"], "retry")
        self.assertEqual(self.sync.once()[0]["status"], "synced")
        self.files.clear()
        self.note.write_bytes(b"third version")
        self.assertEqual(self.sync.once()[0]["status"], "conflict")
        self.assertEqual(len(self.writes), 2)

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 后台进程")
    def test_starting_watcher_is_not_spawned_twice(self):
        self.sync.bind("demo", self.note)
        self.assertFalse(self.sync.kick())
        self.spawn.assert_called_once()

    def test_watch_recovers_and_stops_after_last_unbind(self):
        first = self.sync.bind("demo", self.note)
        if sys.platform == "win32":
            self.spawn.assert_called_once()
            self.assertIn("watch", self.spawn.call_args.args[0])
            self.assertNotIn(self.author, str(self.spawn.call_args))
        self.spawn.reset_mock()
        ticks = []

        def on_sleep(seconds):
            if seconds != 2:
                return
            ticks.append(seconds)
            self.assertFalse(self.sync.kick())
            if len(ticks) == 1:
                self.note.write_bytes(b"second save")
            elif len(ticks) == 2:
                self.sync.unbind(first["id"])
            else:
                self.fail("最后一个绑定解除后进程应退出")

        self.sleep.side_effect = on_sleep
        self.sync.watch(2)
        self.spawn.assert_not_called()
        self.assertEqual([raw for _, raw in self.writes], [b"draft number one", b"second save"])


if __name__ == "__main__":
    unittest.main()
