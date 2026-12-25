"""自动判断与建议的纯逻辑回归。只输入合成样例，不打开数据库或访问服务。"""

import copy
import unittest

import memory_policy as policy
import memory_service as service
from hook_summary import summarize


class AssessmentTest(unittest.TestCase):
    """验证新记忆缺省字段、显式覆盖、旧记录只读和权限边界。"""

    def setUp(self):
        self.author = service.Principal("writer-a", {"role": "writer", "projects": ["demo"]})
        self.admin = service.Principal("admin", {"role": "admin"})

    def test_new_memory(self):
        """重要性和可见性独立判断，同一条记忆可以同时重要且私有。"""
        cases = [
            ("已完成接口检查。", [], "project", 0.50),
            ("新版已上线。", ["auto-task"], "project", 0.70),
            ("项目决定采用分层架构。", [], "project", 0.85),
            ("代码提交必须通过检查。", [], "project", 0.90),
            ("已记录用户偏好，回复尽量简洁。", ["auto-task"], "agent", 0.85),
            ("已确认用户偏好，必须使用短句。", [], "agent", 0.90),
            ("已记录个人笔记。", [], "agent", 0.50),
            ("已确认，请勿共享。", [], "agent", 0.50),
            ("已完成部署，下一项仅自己可见。", [], "agent", 0.50),
            ("已记录要求。", [" PRIVATE ", "Keep"], "agent", 0.90),
            ("联系地址 demo@example.invalid", [], "agent", 0.50),
            ("Completed. Keep this private.", [], "agent", 0.50),
            ("已验证私有记忆筛选功能。", [], "project", 0.50),
        ]
        for text, tags, layer, importance in cases:
            with self.subTest(text=text):
                data = {"content": text, "tags": tags, "project": "demo"}
                row = service.prepare(data, self.author)
                self.assertEqual((row["layer"], row["importance"]), (layer, importance))
                self.assertEqual((row["agent"], row["project"]), ("writer-a", "demo"))
                self.assertNotIn("assessment", row)
        private = service.prepare({"content": "项目决定采用统一格式。"}, self.author)
        self.assertEqual(private["layer"], "agent")

    def test_filtered_hook_summary(self):
        """仅按原有钩子保留下来的结果判断，过滤行不能进入判断说明。"""
        text = summarize("已完成演示验证。\n已确认用户偏好简短回复。\n已更新密码")
        self.assertNotIn("密码", text)
        row = service.prepare({"project": "demo", "content": text, "tags": ["auto-task"]}, self.author)
        self.assertEqual(row["layer"], "agent")
        self.assertEqual(row["importance"], 0.85)
        self.assertEqual(summarize("已更新密码"), "")

    def test_explicit_fields_and_permissions(self):
        """两个字段分别尊重手动值。既有作者、项目和公共层权限校验不能被自动判断绕过。"""
        data = {"content": "已记录用户偏好。", "project": "demo"}
        manual = service.prepare(dict(data, importance=0), self.author)
        self.assertEqual((manual["importance"], manual["layer"]), (0, "agent"))
        shared = service.prepare(dict(data, layer="project"), self.author)
        self.assertEqual((shared["importance"], shared["layer"]), (0.85, "project"))
        private = service.prepare(dict(data, layer="agent", importance=0.27), self.author)
        self.assertEqual((private["importance"], private["layer"]), (0.27, "agent"))
        for extra in [
            {"layer": "public"},
            {"agent": "writer-b"},
            {"project": "other"},
            {"layer": "session"},
        ]:
            with self.subTest(extra=extra), self.assertRaises(service.Problem):
                service.prepare(dict(data, **extra), self.author)
        for scope in ["session", "agent"]:
            self.assertEqual(policy.assess("已确认个人偏好。", [], scope)["layer"], scope)

    def test_no_reclassification_on_edit_or_import(self):
        """更新正文和导入旧库时不回填自动判断值。"""
        old = service.prepare({"content": "例行检查", "project": "demo"}, self.author)
        changed = service.prepare({"content": "必须保留的个人笔记"}, self.author, old)
        self.assertEqual((changed["layer"], changed["importance"]), ("project", 0.50))
        imported = service.prepare(
            {"content": "必须保留的个人笔记", "project": "demo"}, self.admin, importing=True
        )
        self.assertEqual((imported["layer"], imported["importance"]), ("project", 0.50))

    def test_read_only_advice(self):
        """刷新只返回建议，不能修改实际范围、重要度和版本。非管理员响应不增加额外字段。"""
        rows = [
            {
                "content": "已记录用户偏好。",
                "tags": [],
                "layer": "project",
                "importance": 0.5,
                "revision": "v1",
            }
        ]
        original = copy.deepcopy(rows)
        for _ in range(2):
            current = service.admin_assessments(self.admin, rows)[0]
            advice = current.pop("assessment")
            self.assertEqual((advice["layer"], advice["importance"]), ("agent", 0.85))
            self.assertEqual(current, original[0])
            self.assertEqual(rows, original)
        self.assertEqual(service.admin_assessments(self.author, rows), original)
        sensitive = policy.assess("账号 demo@example.invalid", [], "public")
        self.assertEqual(sensitive["layer"], "agent")
        self.assertNotIn("demo@", str(sensitive))


if __name__ == "__main__":
    unittest.main()
