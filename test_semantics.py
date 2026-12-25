"""只验证语义判断和读写前的字段计算，不打开数据库、连接外网或读取用户记录。"""

import unittest

import memory_policy as policy
from memory_semantics import EXAMPLES, SemanticMatcher
from memory_server.access import Principal
from memory_server.encoder import LOGGER, LocalEncoder
from memory_server.records import prepare


def sample(kind):
    """构造正交的合成向量，单测只检查分类流程，精度由真实本地模型另行评估。"""
    axis = list(EXAMPLES).index(kind)
    return policy.VECTOR.pack(*(1.0 if i == axis else 0.0 for i in range(512)))


class SemanticTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.writer = Principal("writer-a", {"role": "writer", "projects": ["demo"]})
        self.admin = Principal("admin", {"role": "admin"})
        self.matcher = SemanticMatcher(self.embed)
        self.calls.clear()
        self.encoder = LocalEncoder()
        self.encoder.matcher = self.matcher
        self.encoder.ready.set()

    def embed(self, texts):
        self.calls.append(len(texts))
        if len(texts) == sum(map(len, EXAMPLES.values())):
            return [sample(label) for label, group in EXAMPLES.items() for _ in group]
        return [sample("preference") for _ in texts]

    def new(self, text, kind, **kwargs):
        data = dict(content=text, project="demo", **kwargs)
        row = prepare(data, self.writer)
        self.encoder.refine_new_memory(row, data, [sample(kind)])
        return row

    def test_reuse_and_advice(self):
        """写入只用已有向量。旧记录建议不改变原来的权限和重要度。"""
        row = self.new("和我交流时尽量直接。", "preference", tags=["auto-task"])
        self.assertEqual((row["layer"], row["importance"]), ("agent", 0.85))
        old = {"content": row["content"], "tags": ["auto-task"], "layer": "project", "importance": 0.5}
        result = self.encoder.admin_assessments(self.admin, [old])[0]
        self.assertEqual(result["assessment"]["layer"], "agent")
        self.assertEqual(result["assessment"]["importance"], 0.85)
        self.assertEqual((old["layer"], old["importance"]), ("project", 0.5))
        self.assertNotIn("assessment", old)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.encoder.admin_assessments(self.writer, [old]), [old])
        self.assertFalse(any(old["content"].encode() in key for key in self.matcher._cache))

    def test_daemon_and_user_settings(self):
        """隐私信号只允许收窄。显式输入包括重要度零，始终优先。"""
        private = self.new("孩子下周开学。", "personal")
        self.assertEqual((private["layer"], private["importance"]), ("agent", 0.50))
        direct = self.new("请用项目符号答复。", "preference", importance=0, layer="project")
        self.assertEqual((direct["layer"], direct["importance"]), ("project", 0))
        manual = self.new("简单说结论。", "preference", importance=0.25)
        self.assertEqual((manual["layer"], manual["importance"]), ("agent", 0.25))
        self.assertEqual(self.new("今后由公共网关认证。", "decision", layer="agent")["layer"], "agent")
        self.assertEqual(self.new("今后由公共网关认证。", "decision")["importance"], 0.85)
        self.assertEqual(self.new("已通过测试。", "decision")["importance"], 0.5)
        self.assertEqual(self.new("请勿共享本次谈话。", "routine")["layer"], "agent")
        self.assertEqual(self.new("我的个人笔记。", "decision")["layer"], "agent")
        self.assertEqual(self.new("禁止发布明文。", "retired")["importance"], 0.9)
        self.assertEqual(policy.assess("会话内容", [], "session", "personal")["layer"], "session")
        self.assertEqual(self.new("代码必须经过评审。", "preference", layer="project")["layer"], "project")

    def test_revocation(self):
        for text in ["已取消必须使用 MySQL 的限制。", "不得导出的规定已被撤销。", "是否必须转移？"]:
            self.assertEqual(self.new(text, "decision")["importance"], 0.5)
        active = "已取消必须使用旧框架的要求，但所有变更必须通过测试。"
        self.assertEqual(self.new(active, "retired")["importance"], 0.9)
        for text in ["禁止取消安全检查。", "取消收藏必须检查当前身份。"]:
            self.assertEqual(self.new(text, "routine")["importance"], 0.9)
        self.assertEqual(self.new("已取消原来的规定。", "retired", tags=["keep"])["importance"], 0.9)

    def test_uncertain_and_unavailable(self):
        """置信度低、两类几乎并列、模型或原型不可用时均不越过本地规则。"""
        tie = policy.VECTOR.pack(1.0, 1.0, *([0.0] * 510))
        weak = policy.VECTOR.pack(*([0.0] * 511), 1.0)
        self.assertEqual(self.matcher.match(tie, False), "")
        self.assertEqual(self.matcher.match(weak, True), "")
        with self.assertLogs(LOGGER, level="WARNING"):
            self.assertEqual(self.encoder.classify(["x"], [b"invalid"]), [""])
        self.assertTrue(self.encoder.ready.is_set())
        self.encoder.ready.clear()
        self.assertEqual(self.new("来条普通记录。", "preference")["layer"], "project")
        self.assertEqual(self.new("我的私人笔记。", "decision")["layer"], "agent")

    def test_milestone_write_and_advice(self):
        """复用索引向量，写入与建议均识别意译，不能覆盖显式重要度或隐私。"""
        text = "正式环境的流量现已全部交由新集群承接。"
        row = self.new(text, "milestone", tags=["auto-task"])
        self.assertEqual((row["layer"], row["importance"]), ("project", 0.70))
        record = {"content": text, "tags": ["auto-task"], "layer": "project", "importance": 0.5}
        advice = self.encoder.admin_assessments(self.admin, [record])[0]["assessment"]
        self.assertEqual((record["importance"], advice["importance"]), (0.5, 0.70))
        self.assertEqual(self.new(text, "milestone", importance=0)["importance"], 0)
        self.assertEqual(self.new(text + "请勿共享。", "milestone")["layer"], "agent")
        self.assertEqual(self.calls, [])

    def test_batch_cache(self):
        """首次批量计算时合并相同输入，刷新命中缓存，修改过的文本独立计算。"""
        self.assertEqual(self.matcher.classify(["a", "a", "b"]), ["preference"] * 3)
        self.matcher.classify(["b", "a"])
        self.matcher.classify(["a", "b2"])
        self.assertEqual(self.calls, [2, 1])


if __name__ == "__main__":
    unittest.main()
