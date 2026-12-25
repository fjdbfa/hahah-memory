"""用合成记录验证作用域、排序和快照解析，所有测试只在内存中做纯计算。"""

import unittest
from unittest.mock import patch

from memory_server.access import Principal
from memory_server.admin import _edges
from memory_server.errors import Problem
from memory_server.queries import _score, bounded
from memory_server.records import prepare, revision, scope_id
from memory_server.transfer import _id_mapping, _parse_snapshot


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.writer = Principal("writer", {"role": "writer", "projects": ["demo"]}, {"app-one": "demo"})
        self.admin = Principal("admin", {"role": "admin"})

    def test_alias_and_project_grants(self):
        data = {"project": " App_One ", "content": "已完成项目检查。"}
        row = prepare(data, self.writer)
        self.assertEqual(scope_id(row), ("project", "demo", "", ""))
        other = Principal("other", {"role": "writer", "projects": ["demo"]})
        with self.assertRaises(Problem) as denial:
            prepare(data, other)
        self.assertEqual(denial.exception.status, 403)
        self.assertEqual(data["project"], " App_One ")

    def test_session_expiry_and_owner(self):
        data = {
            "content": "个人笔记",
            "layer": "session",
            "session_id": "synthetic",
            "expires_days": 7,
        }
        with patch("memory_server.records.time.time", return_value=100):
            row = prepare(data, self.writer)
        self.assertEqual(scope_id(row), ("session", "", "writer", "synthetic"))
        self.assertEqual(row["expires_at"], 100 + 86400)
        imported = prepare(dict(data, expires_at=1234), self.admin, importing=True)
        self.assertEqual(imported["expires_at"], 1234)

    def test_revision_excludes_access_and_advice(self):
        row = prepare({"content": "文档已更新", "project": "demo"}, self.writer)
        row.update(id=1, generation=2, deleted=0, superseded_by=None)
        self.assertEqual(revision(row), revision(dict(row, access_count=30, assessment={"layer": "agent"})))
        for changed in [{"generation": 3}, {"deleted": 1}, {"importance": 0.9}, {"layer": "agent"}]:
            with self.subTest(changed=changed):
                self.assertNotEqual(revision(row), revision(dict(row, **changed)))

    def test_hybrid_score_and_budget(self):
        row = prepare({"content": "测试", "project": "demo", "importance": 0.5}, self.writer)
        row.update(
            id=2,
            created_at=100,
            updated_at=100,
            generation=1,
            deleted=0,
            superseded_by=None,
            access_count=0,
            last_accessed_at=None,
        )
        with patch("memory_server.queries.time.time", return_value=100):
            result = _score(row, {2: 1}, {2: (3, 0.25)}, "demo")
        self.assertEqual(result["score"], round((1 / 61 + 0.75 / 63) * 1.6, 7))
        self.assertEqual(result["vector_distance"], 0.25)
        self.assertNotIn("score", row)
        rows = [{"content": "过长的样例"}, result, {"content": "后续"}]
        self.assertEqual(bounded(rows, 3, 2), [result])
        self.assertEqual(bounded(rows, 1, 0), rows[:1])

    def test_graph_only_connects_visible_matching_nodes(self):
        nodes = [{"id": i} for i in range(4)]
        vectors = {0: (1, 0), 1: (1, 0), 2: (0, 1), 4: (1, 0)}
        self.assertEqual(_edges(nodes, vectors, 0.6), [{"source": 0, "target": 1, "similarity": 1.0}])

    def test_snapshot_rejects_invalid_links(self):
        first = {"content": "历史", "project": "demo", "id": 1, "superseded_by": 2}
        second = {"content": "当前", "project": "demo", "id": 2}
        for invalid in [None, {"project": "other"}, {"superseded_by": 1}, {"id": 1}]:
            with self.subTest(invalid=invalid), self.assertRaises(Problem):
                items = [first] if invalid is None else [first, dict(second, **invalid)]
                _parse_snapshot(self.admin, {"schema": 5, "memories": items})

    def test_legacy_ids_and_manual_fields(self):
        source = {"content": "  个人笔记  ", "project": "demo", "importance": 0, "id": 1}
        records, versions = _parse_snapshot(self.admin, {"memories": [source]})
        self.assertEqual(records[1]["layer"], "project")
        self.assertEqual(records[1]["importance"], 0)
        self.assertEqual(records[1]["content"], source["content"])
        self.assertEqual(versions, [])
        self.assertEqual(_id_mapping([1, 2, -1, 3], [1, 2, 6], {2}), {1: 7, 2: 2, -1: 8, 3: 3})


if __name__ == "__main__":
    unittest.main()
