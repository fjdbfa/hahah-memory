"""使用临时目录与合成附件验证自动项目授权、重投和每日备份。"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import attachment_inbox as inbox
from memory_server import file_store, files, storage
from memory_server.access import Principal
from memory_server.encoder import LocalEncoder
from memory_server.errors import Problem
from test_files import upload


class FileReliabilityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.c = self.db()
        self.addCleanup(self.c.close)
        file_store.initialize(self.c)
        self.encoder = LocalEncoder()
        self.writer = Principal("alice", {"role": "writer", "projects": ["demo", "other"]})
        self.item = dict(upload("plan.md", "海岸线保护方案"), project="demo", layer="agent", source_id="plan")

    def db(self):
        return storage.connect(self.base / "sample.db")

    def submit(self, item, actor=None):
        return files.upload(self.c, actor or self.writer, item, self.encoder, self.base)

    def share(self, actor, row):
        request = dict(file_id=row["file_id"], expected_revision=row["revision"], layer="project")
        return files.change(self.c, actor, request, self.base, False)["file"]

    def test_desktop_author_scope_and_revocation(self):
        desktop = {"role": "writer", "desktop_projects": True}
        author = Principal("alice", desktop)
        peer = Principal("bob", desktop)
        item = dict(self.item, project="codex-local-demo")
        first = self.submit(item, author)["file"]
        key = {"file_id": first["file_id"]}
        second = self.submit(dict(item, **upload("plan.md", "修订方案")), author)["file"]
        self.assertEqual((second["file_id"], second["version"]), (first["file_id"], 2))
        self.assertEqual(files.read(self.c, author, key, self.base)["file"]["version"], 2)
        self.assertEqual(files.listing(self.c, author, {})["total"], 1)
        self.assertEqual(files.search(self.c, author, {"q": "修订"}, self.encoder)["total"], 1)
        scoped = dict(key, project=item["project"])
        with self.assertRaises(Problem):
            files.read(self.c, peer, scoped, self.base)
        self.share(author, second)
        self.assertFalse(files.listing(self.c, peer, {})["files"])
        with self.assertRaises(Problem):
            files.read(self.c, peer, key, self.base)
        self.assertEqual(files.read(self.c, peer, scoped, self.base)["file"]["layer"], "project")
        self.assertFalse(files.listing(self.c, self.writer, {})["files"])
        for request in (key, scoped):
            with self.assertRaises(Problem):
                files.read(self.c, self.writer, request, self.base)

    def test_shared_replay_unblocks_private_next_version(self):
        first = self.submit(self.item)["file"]
        shared = self.share(self.writer, first)
        replay = self.submit(self.item)
        self.assertEqual(replay["file"]["revision"], shared["revision"])
        self.assertEqual(replay["file"]["layer"], "project")
        with patch.object(inbox.time, "sleep"):
            self.assertTrue(inbox.deliver(self.item, lambda _: replay))
        updated = dict(self.item, **upload("plan.md", "更新保护方案"))
        self.assertTrue(inbox.deliver(updated, self.submit))
        latest = files.one(self.c, self.writer, {"file_id": first["file_id"]})
        self.assertEqual((latest["version"], latest["layer"]), (2, "agent"))
        self.assertEqual(self.submit(self.item)["file"]["revision"], latest["revision"])

    @unittest.skipUnless(sys.platform == "win32", "Windows 加密队列")
    def test_alias_replay_drains_both_encrypted_jobs(self):
        self.writer = Principal("alice", {"role": "writer", "projects": ["demo"]}, {"示例项目": "demo"})
        first = dict(self.item, project="示例项目")
        second = dict(first, **upload("plan.md", "海岸线保护方案修订"))
        original = self.submit(first)["file"]
        self.share(self.writer, original)
        self.enterContext(patch.dict(os.environ, TEST_ATTACHMENTS="offline-example-author"))
        config = {"capture_attachments": True, "key_env": "TEST_ATTACHMENTS"}
        (self.base / "client.local.json").write_text(json.dumps(config), encoding="utf8")
        queue = self.base / "pending-files"
        queue.mkdir()
        timestamp = time.time() - 10
        for index, item in enumerate((first, second)):
            job = queue / (inbox.digest(str(index)) + ".job")
            task = {"target": inbox.binding(config), "author": inbox.author_hash(config), "item": item}
            job.write_bytes(inbox.protect(json.dumps(task).encode()))
            os.utime(job, (timestamp + index, timestamp + index))
        with (
            patch.object(inbox, "BASE", self.base),
            patch.object(sys, "path", sys.path.copy()),
            patch.object(inbox.time, "sleep"),
            patch("memory_client.request", side_effect=lambda config, op, item, **kwargs: self.submit(item)) as send,
        ):
            inbox.drain()
        self.assertEqual([call.args[2] for call in send.call_args_list], [first, second])
        self.assertFalse(list(queue.glob("*.job")))
        self.assertEqual(len(list(queue.glob("*.done"))), 2)
        latest = files.one(self.c, self.writer, {"file_id": original["file_id"]})
        self.assertEqual((latest["version"], latest["layer"]), (2, "agent"))

    def test_source_receipt_requires_same_writer_project_source_and_content(self):
        self.submit(self.item)
        self.assertIs(self.submit(self.item).get("source_duplicate"), True)
        other = Principal("bob", {"role": "writer", "projects": ["demo"]})
        for item, actor in (
            (self.item, other),
            (dict(self.item, project="other"), self.writer),
            (dict(self.item, source_id="another"), self.writer),
            (dict(self.item, **upload("plan.md", "另一个版本")), self.writer),
        ):
            result = self.submit(item, actor)
            self.assertFalse(result["duplicate"])
            self.assertFalse(result.get("source_duplicate"))
        plain = self.submit(dict(self.item, source_id=None))
        self.assertTrue(plain["duplicate"])
        self.assertFalse(plain.get("source_duplicate"))

    def test_missing_original_retries_without_pending_snapshots(self):
        row = self.submit(self.item)["file"]
        original = file_store.path_for(self.base, row["sha256"])
        raw = original.read_bytes()
        original.unlink()
        backups = self.base / "backups"
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                with self.assertRaises(FileNotFoundError):
                    storage.backup(self.base, self.db)
                self.assertEqual(list(backups.iterdir()), [])
        original.write_bytes(raw)
        storage.backup(self.base, self.db)
        snapshot, = backups.glob("v5-*.db")
        self.assertEqual((snapshot.with_suffix(".objects") / original.name).read_bytes(), raw)
        self.assertFalse(list(backups.glob("*.pending")))


class FileControlTests(unittest.TestCase):
    def test_reject_unconfirmed_project_response(self):
        item = dict(upload("plan.md", "方案"), layer="agent", project="demo", source_id="plan")
        row = dict(file_id="example", layer="project", owner="alice", project="demo", can_manage=True)
        with patch.object(inbox.time, "sleep"):
            for flags in ({}, {"duplicate": True}, {"duplicate": False, "source_duplicate": True}):
                self.assertFalse(inbox.deliver(item, lambda _: dict(ok=True, file=row, **flags)))
            confirmed = dict(ok=True, duplicate=True, source_duplicate=True, file=row)
            self.assertFalse(inbox.deliver(dict(item, source_id=None), lambda _: confirmed))
            self.assertFalse(inbox.deliver(dict(item, project="other"), lambda _: confirmed))
            self.assertFalse(inbox.deliver(dict(item, agent="bob"), lambda _: confirmed))
            self.assertTrue(inbox.deliver(item, lambda _: confirmed))

    def test_backup_failure_does_not_skip_backfill(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, HAHAH_DATA_DIR=folder):
            import memory_service as service

        with (
            patch.object(service, "backup", side_effect=FileNotFoundError()),
            patch.object(service.encoder.ready, "is_set", return_value=True),
            patch.object(service, "backfill") as backfill,
            patch.object(service.time, "sleep", side_effect=StopIteration),
            self.assertLogs(service.LOGGER, "ERROR") as log,
            self.assertRaises(StopIteration),
        ):
            service.maintain()
        backfill.assert_called_once_with()
        self.assertIn("原件", " ".join(log.output))
