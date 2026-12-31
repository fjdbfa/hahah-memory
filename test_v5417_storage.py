"""在临时目录验证文件清理、去重、统计和项目管理契约。"""
import errno
import sys
import unittest
from datetime import date
from unittest.mock import patch

from memory_policy import VECTOR
from memory_server import file_store, storage
from memory_server.access import Principal
from memory_server.errors import Problem
from test_files import upload
from test_v5415_regressions import isolated, service

ADMIN = Principal("admin", {"role": "admin"})


def submit(case, **extra):
    data = dict(upload("plan.md", "海岸线保护方案"), project="demo", **extra)
    return service.dispatch(case.user, "file_upload", data)["file"]


def ref(row):
    return {"file_id": row["file_id"], "expected_revision": row["revision"]}


class StorageTests(unittest.TestCase):
    def test_05_failed_write_removes_temporary_original(self):
        with isolated() as case:
            with patch.object(file_store.os, "fsync", side_effect=OSError(errno.ENOSPC, "模拟写盘失败")):
                with self.assertRaises(OSError) as caught:
                    submit(case, source_id="plan")
            row = submit(case, source_id="plan")
            service.dispatch(case.user, "file_delete", ref(row))
            service.backup()
            self.assertEqual([], list(file_store.folder(service.BASE).glob("*.pending")))
            self.assertEqual(errno.ENOSPC, caught.exception.errno)

    def test_06_retention_retries_incomplete_snapshot_cleanup(self):
        with isolated() as case:
            def day(n):
                with patch.object(storage, "date") as clock:
                    clock.today.return_value = date(2025, 1, n)
                    service.backup()

            row = submit(case)
            root = service.BASE / "backups"
            original = root / "v5-2025-01-01.objects" / row["sha256"]
            day(1)
            self.assertTrue(original.exists())
            service.dispatch(case.user, "file_delete", ref(row))
            for i in range(2, 15):
                day(i)
            with patch.object(storage.shutil, "rmtree", side_effect=PermissionError("模拟原件被占用")):
                try:
                    day(15)
                except PermissionError:
                    pass
            day(15)
            day(16)
            self.assertEqual(14, len(list(root.glob("*.db"))))
            self.assertFalse(original.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows 文件占用")
    def test_07_committed_delete_survives_busy_original(self):
        with isolated() as case:
            submit(case, source_id="plan")
            row = service.dispatch(case.user, "file_upload", dict(
                upload("plan.md", "修订后的海岸线方案"), source_id="plan", project="demo"))["file"]
            obj = file_store.path_for(service.BASE, row["sha256"])
            cursor = service.live.snapshot()
            with obj.open("rb"):
                try:
                    result = service.dispatch(case.user, "file_delete", ref(row))
                except PermissionError:
                    self.fail("文件已删除却返回占用错误")
            self.assertEqual(2, result["deleted_versions"])
            self.assertNotEqual(cursor["files"], service.live.snapshot()["files"])
            service.backup()
            self.assertFalse(obj.exists())

    def test_20_same_bytes_match_explicit_file_id(self):
        with isolated() as case:
            rows = [submit(case, source_id=key) for key in ("first", "second")]
            self.assertNotEqual(rows[0]["file_id"], rows[1]["file_id"])
            for row in rows:
                try:
                    repeated = submit(case, **ref(row))
                except Problem as exc:
                    self.fail(str(exc))
                self.assertEqual(row["file_id"], repeated["file_id"])
                self.assertEqual(1, repeated["latest"])

    def test_21_backfill_updates_live_state_only_on_change(self):
        with isolated() as case:
            row = submit(case)
            self.assertEqual(0, row["indexed"])
            cursor = service.live.snapshot()
            vector = VECTOR.pack(1.0, *([0.0]*511))
            with patch.object(service.encoder, "embed", side_effect=lambda texts: [vector]*len(texts)):
                service.backfill()
                after = service.live.snapshot()
                self.assertNotEqual(cursor["files"], after["files"])
                service.backfill()
                self.assertEqual(after, service.live.snapshot())

    def test_22_batch_import_matches_separate_imports(self):
        with isolated():
            record = dict(project="demo", layer="project", content="示例环境已部署上线。")
            for dry in (True, False):
                records = [record, dict(record), dict(record, project="other")]
                result = service.dispatch(ADMIN, "import", dict(memories=records, dry_run=dry))
                self.assertEqual((2, 1), (result["added"], result["skipped"]))
            self.assertEqual(2, len(service.dispatch(ADMIN, "list", {})["memories"]))

    def test_23_rename_and_restore_check_active_names(self):
        def manage(action, **data):
            return service.dispatch(ADMIN, "project_manage", dict(action=action, **data))["project"]

        with isolated():
            first = manage("create", name="Coast")
            other = manage("create", name="园区工程")
            with self.assertRaises(Problem):
                manage("rename", project=other, name="coast")
            manage("archive", project=first)
            manage("create", name="Coast")
            with self.assertRaises(Problem):
                manage("restore", project=first)
            manage("rename", project=first, name="另一个海岸工程")
            manage("restore", project=first)

    def test_24_search_total_is_independent_of_page(self):
        with isolated() as case:
            submit(case)
            pages = [service.dispatch(case.user, "file_search", dict(
                project="demo", q="plan", limit=1, offset=offset)) for offset in (0, 1)]
            self.assertEqual([1, 0], [len(p["files"]) for p in pages])
            self.assertEqual([1, 1], [p["total"] for p in pages])
