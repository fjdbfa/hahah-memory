"""项目文件库行为回归。只使用临时数据库、临时原件和合成身份。"""

import unittest

from memory_server import file_store
from memory_server.access import Principal
from memory_server.errors import Problem
from memory_server.project_spaces import PERSONAL
from test_files import upload
from test_v5415_regressions import isolated, service


def ref(row):
    return dict(project=row["project"], file_id=row["file_id"], expected_revision=row["revision"])


class ProjectLibraryTests(unittest.TestCase):
    def setUp(self):
        self.creator = self.enterContext(isolated()).user
        self.peer = Principal("peer", {"role": "writer", "projects": ["demo", "other"]}, {"示例": "demo"})
        self.admin = Principal("admin", {"role": "admin"})
        self.reader = Principal("reader", {"role": "reader", "projects": ["demo"]})
        self.item = dict(upload("plan.md", "海岸线初稿"), library="project", project="demo",
                         project_path="设计/plan.md")

    def submit(self, user, text="海岸线初稿", **extra):
        data = {**self.item, **upload("plan.md", text), **extra}
        return service.dispatch(user, "file_upload", data)

    def denied(self, user, op, data, status=None):
        with self.assertRaises(Problem) as exc:
            service.dispatch(user, op, data)
        if status is not None:
            self.assertEqual(status, exc.exception.status)

    def test_project_members_append_to_one_path_with_revision(self):
        first = self.submit(self.creator)["file"]
        self.assertEqual(("project", "project", "设计/plan.md", self.creator.name),
                         (first["library"], first["layer"], first["project_path"], first["updated_by"]))
        lookup = dict(project="示例", library="project", project_path=first["project_path"])
        visible, = service.dispatch(self.peer, "file_list", lookup)["files"]
        self.assertTrue(visible["can_write"])
        self.assertFalse(visible["can_manage"])
        self.assertEqual(first["sha256"], visible["sha256"])
        self.assertEqual(1, visible["latest"])
        replay = self.submit(self.peer, project="示例")
        self.assertTrue(replay["duplicate"])
        self.assertEqual(first["file_id"], replay["file"]["file_id"])
        changes = dict(self.item, **upload("plan.md", "海岸线复核"))
        self.denied(self.peer, "file_upload", changes, 409)
        self.denied(self.peer, "file_upload", dict(changes, file_id=first["file_id"]), 409)
        changes.pop("project_path")
        second = service.dispatch(self.peer, "file_upload", dict(changes, **ref(visible)))["file"]
        self.assertEqual((first["file_id"], first["owner"], "peer", 2, first["project_path"]),
                         (second["file_id"], second["owner"], second["updated_by"], second["version"],
                          second["project_path"]))
        self.assertNotEqual(first["revision"], second["revision"])
        replay = self.submit(self.creator, "海岸线复核", **ref(second))
        self.assertTrue(replay["duplicate"])
        self.assertEqual(second["revision"], replay["file"]["revision"])
        self.denied(self.creator, "file_upload", dict(self.item, **ref(first)), 409)
        self.denied(self.creator, "file_upload", dict(self.item, **ref(second), project_path="另存/plan.md"))
        result = service.dispatch(self.creator, "file_search", dict(lookup, q="复核", project="demo"))
        self.assertEqual(["海岸线复核"], [f["excerpt"] for f in result["files"]])
        self.assertEqual(0, service.dispatch(self.peer, "file_search", dict(lookup, q="初稿"))["total"])

    def test_personal_and_legacy_shares_keep_owner_and_dedup_boundaries(self):
        shared = self.submit(self.creator)["file"]
        legacy = dict(upload("plan.md", "海岸线初稿"), project="demo", layer="project")
        personal = service.dispatch(self.creator, "file_upload", legacy)["file"]
        self.assertNotEqual(shared["file_id"], personal["file_id"])
        self.assertEqual("personal", personal["library"])
        self.assertIsNone(personal["project_path"])
        self.assertTrue(personal["can_manage"])
        self.assertEqual(2, service.dispatch(self.peer, "file_list", {"project": "demo"})["total"])
        own, = service.dispatch(self.peer, "file_list", dict(project="demo", library="personal"))["files"]
        self.assertFalse(own["can_write"])
        self.assertNotIn("revision", own)
        self.assertEqual(personal["file_id"], own["file_id"])
        self.denied(self.creator, "file_upload", dict(self.item, **ref(personal)))
        self.denied(self.admin, "file_upload", dict(legacy, **ref(shared)))
        self.denied(self.peer, "file_upload", dict(legacy, **ref(personal)))
        self.denied(self.admin, "file_restore", dict(ref(personal), version=1))
        self.assertTrue(service.dispatch(self.creator, "file_upload", legacy)["duplicate"])

    def test_private_file_with_same_bytes_remains_private(self):
        item = dict(upload("plan.md", "海岸线初稿"), project="demo")
        private = service.dispatch(self.creator, "file_upload", item)["file"]
        shared = self.submit(self.creator)["file"]
        self.assertEqual(private["sha256"], shared["sha256"])
        self.assertNotEqual(private["file_id"], shared["file_id"])
        service.migrate()
        replay = service.dispatch(self.creator, "file_upload", item)["file"]
        self.assertEqual((private["file_id"], "agent", "personal"),
                         (replay["file_id"], replay["layer"], replay["library"]))
        self.denied(self.peer, "file_read", ref(private), 404)
        only, = service.dispatch(self.peer, "file_search", dict(project="demo", q="初稿"))["files"]
        self.assertEqual(shared["file_id"], only["file_id"])
        service.dispatch(self.admin, "file_delete", ref(shared))
        result = service.dispatch(self.creator, "file_read", dict(ref(private), include_original=True))
        self.assertEqual(item["content_base64"], result["content_base64"])

    def test_project_scope_originals_history_restore_and_deletion(self):
        first = self.submit(self.creator)["file"]
        second = self.submit(self.peer, "海岸线复核", **ref(first))["file"]
        key = dict(project="demo", file_id=first["file_id"])
        readonly = Principal("limited", {"role": "writer", "projects": ["demo"], "readonly_projects": ["demo"]})
        for user in (self.creator, self.peer, self.reader, readonly):
            with self.subTest(user=user.name):
                self.assertEqual(0, service.dispatch(user, "file_list", {})["total"])
                self.denied(user, "file_read", dict(file_id=first["file_id"]), 404)
                data = service.dispatch(user, "file_read", key)
                self.assertEqual("海岸线复核", data["chunks"][0]["text"])
                self.assertEqual([], data["versions"])
                self.assertFalse(data["file"]["can_manage"])
                writable = user in (self.creator, self.peer)
                self.assertEqual(writable, data["file"]["can_write"])
                self.assertEqual(writable, "revision" in data["file"])
                self.denied(user, "file_read", dict(key, include_original=True), 403)
                self.denied(user, "file_read", dict(key, version=1), 404)
                self.denied(user, "file_restore", dict(ref(second), version=1))
                self.denied(user, "file_delete", ref(second))
                if not writable:
                    self.denied(user, "file_upload", dict(self.item, **ref(second)), 403)
        self.denied(Principal("other", {"role": "writer", "projects": ["other"]}), "file_read", key, 403)
        self.denied(self.peer, "file_read", dict(key, project="other"), 404)
        self.denied(self.admin, "file_update", dict(ref(second), layer="agent"))
        self.denied(self.admin, "file_restore", dict(ref(first), version=1), 409)
        restored = service.dispatch(self.admin, "file_restore", dict(ref(second), version=1))["file"]
        self.assertEqual((3, first["sha256"], "admin"),
                         (restored["version"], restored["sha256"], restored["updated_by"]))
        data = service.dispatch(self.admin, "file_read", dict(key, include_original=True))
        self.assertEqual(self.item["content_base64"], data["content_base64"])
        self.assertEqual([(3, "admin"), (2, "peer"), (1, self.creator.name)],
                         [(v["version"], v["updated_by"]) for v in data["versions"]])
        old = service.dispatch(self.admin, "file_read", dict(key, version=2))
        self.assertEqual("海岸线复核", old["chunks"][0]["text"])
        self.assertEqual(3, service.dispatch(self.admin, "file_delete", ref(restored))["deleted_versions"])
        self.denied(self.peer, "file_read", key, 404)

    def test_restore_rejects_corrupted_original_without_advancing_revision(self):
        first = self.submit(self.creator)["file"]
        latest = self.submit(self.peer, "海岸线复核", **ref(first))["file"]
        file_store.path_for(service.BASE, first["sha256"]).write_bytes(b"damaged fixture")
        self.denied(self.admin, "file_restore", dict(ref(latest), version=1), 503)
        current = service.dispatch(self.admin, "file_read", ref(latest))
        self.assertEqual(latest["revision"], current["file"]["revision"])
        self.assertEqual([2, 1], [v["version"] for v in current["versions"]])

    def test_safe_relative_paths_and_project_identity(self):
        for path in ("", " ", "/plan.md", "dir//plan.md", "../plan.md", "dir/./plan.md", "a/ /plan.md",
                     "C:/plan.md", "C:plan.md", "a\\plan.md", "a\n/plan.md", "a\u202e/plan.md", "renamed.md",
                     "x" * 506 + "/plan.md"):
            with self.subTest(path=path):
                self.denied(self.creator, "file_upload", dict(self.item, project_path=path))
        for project in ("", PERSONAL, "a/b", "project@x", "other"):
            with self.subTest(project=project):
                self.denied(self.creator, "file_upload", dict(self.item, project=project))
        self.denied(self.creator, "file_upload", dict(self.item, source_id="old"))
        self.denied(self.creator, "file_upload", dict(self.item, library="other"))
        self.denied(self.creator, "file_list", dict(project="demo", library="other"))
        self.denied(self.admin, "file_upload", dict(self.item, project="a/b"))
        self.denied(self.admin, "file_upload", dict(self.item, project=PERSONAL))
        first = self.submit(self.creator, project=" DEMO ", project_path="cafe\u0301/plan.md")["file"]
        replay = self.submit(self.peer, project="示例", project_path="café/plan.md")
        self.assertTrue(replay["duplicate"])
        self.assertEqual(first["file_id"], replay["file"]["file_id"])
        sibling = self.submit(self.peer, project="other", project_path="café/plan.md")["file"]
        self.assertNotEqual(first["file_id"], sibling["file_id"])
        simple = dict(self.item)
        del simple["project_path"]
        row = service.dispatch(self.peer, "file_upload", simple)["file"]
        self.assertEqual("plan.md", row["project_path"])
        self.assertNotEqual(first["file_id"], row["file_id"])
        query = dict(project="demo", project_path="cafe\u0301/plan.md")
        hit, = service.dispatch(self.peer, "file_search", dict(query, q="初稿"))["files"]
        self.assertEqual(first["file_id"], hit["file_id"])

    def test_blocked_or_invalid_content_cannot_downgrade_or_replace(self):
        for text in ("密码=synthetic-demo", "个人笔记，请保密", b"\x00\x01\x02"):
            with self.subTest(text=text):
                self.denied(self.creator, "file_upload", dict(self.item, **upload("plan.md", text)))
        self.denied(self.creator, "file_upload", dict(self.item, project_path="请保密/plan.md"), 403)
        self.assertEqual(0, service.dispatch(self.admin, "file_list", {})["total"])
        self.assertFalse(list(file_store.folder(service.BASE).iterdir()))
        row = self.submit(self.creator)["file"]
        blocked = dict(self.item, **upload("plan.md", "请保密"), **ref(row))
        self.denied(self.peer, "file_upload", blocked, 403)
        kept, = service.dispatch(self.admin, "file_list", {})["files"]
        self.assertEqual(row["revision"], kept["revision"])

    def test_archive_suspends_project_files_only(self):
        first = self.submit(self.creator)["file"]
        service.dispatch(self.creator, "file_upload", dict(upload("notes.md", "项目概况"), project="demo"))
        service.dispatch(self.creator, "write", dict(project="demo", content="项目文件已建立。"))
        service.dispatch(self.admin, "project_manage", dict(project="demo", action="archive"))
        self.denied(self.creator, "file_read", ref(first), 404)
        self.assertEqual(1, service.dispatch(self.creator, "file_list", dict(project="demo"))["total"])
        self.assertEqual(0, service.dispatch(self.peer, "file_search", dict(project="demo", q="初稿"))["total"])
        self.assertFalse(service.dispatch(self.admin, "file_read", ref(first))["file"]["can_write"])
        for user in (self.creator, self.admin):
            self.denied(user, "file_upload", dict(self.item, **ref(first)))
        service.dispatch(self.admin, "project_manage", dict(project="demo", action="restore"))
        self.assertEqual(first["revision"], service.dispatch(self.peer, "file_read", ref(first))["file"]["revision"])


if __name__ == "__main__":
    unittest.main()
