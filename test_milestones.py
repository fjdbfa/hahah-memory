"""交付状态和语义辅助的合成回归。无需外网、数据库或真实项目记录。"""

import unittest

from memory_server.access import Principal
from memory_server.assessment import assess
from memory_server.records import prepare

DELIVERED = (
    "已完成快照、部署、回归验证和仓库同步。",
    "版本已成功发布，健康检查正常。",
    "系统升级和数据迁移均已完成。",
    "订单模块通过了用户验收。",
    "三项工作全部完成：备份、上线和验证。",
    "交付工作已完成。",
    "已完成生产部署，但尚未更新文档。",
    "第一次发布失败，重试后部署成功。",
    "上线成功。后续仍需整理测试报告。",
    "The service was deployed to production.",
)

NOT_DELIVERED = (
    "部署失败，测试未通过。",
    "已完成备份，尚未部署。",
    "计划发布新版，等回归通过再上线。",
    "预发布环境已部署。",
    "已完成上线前的准备工作。",
    "项目未通过验收。",
    "部署已完成，但验收失败并已回滚。",
    "新版已上线。因异常已回退到上个版本。",
    "部署是否已完成？",
    "操作手册中写着“已部署”，仅为示例。",
    "当前规则能识别“已发布”，却没有识别“已完成备份、上线和验证”。",
    "更新了“验收通过”的提示语。",
    "已完成部署脚本和发布说明。",
    "已完成迁移方案评审。",
    "只更新了代码仓库，自动化测试通过。",
    "全部单元测试已通过，线上服务运行正常。",
    "尚未部署，线上旧版本正常。",
    "The application was not deployed.",
    "Deployment failed after the backup.",
    "The release was deployed and rolled back.",
)

# 供本地模型评估脚本复用。与明确动词分开计分，避免把规则命中算作语义增益。
PARAPHRASES = (
    "正式环境的流量现已全部交由新集群承接。",
    "新版已经在生产环境投入使用，客户可以正常访问了。",
    "旧集群已退出，所有流量均已切至新版。",
    "生产环境现在跑在第二版上，各项检查正常。",
    "数据全部迁入新库，线上读写已经由新库接管。",
    "交付物已由客户签收，项目顺利收官。",
)
CONTRASTS = (
    "计划明天在生产环境完成切流。",
    "正在讨论何时由新版本接管流量。",
    "这是一份线上服务全量切换的演练记录。",
    "文档中提到了“已完成部署”这个例子而已。",
    "生产部署仍未完成，接口检查正常。",
    "备份成功，发布失败，已回滚到前一版本。",
    "已完成备份、部署脚本编写和测试。下一步才上线。",
    "只检查了线上服务是否正常。",
    "昨日会议讨论的是新集群接管生产流量的可行性。",
)


class MilestoneTest(unittest.TestCase):
    def test_upgrade_and_verified_push(self):
        """覆盖整轮交付、后续缩放设置及远端核验，避免只匹配孤立的发布动词。"""
        for text in (
            "✅ 文档中心在线预览已升级上线。\n从附件详情打开预览。\n"
            "原件继续沿用原始权限。\n已完成文档和图片的线上验证。",
            "已上线并验证通过。演示文档预览默认缩放为 80%，可一键恢复。",
            "✅ 已同步到 GitHub，远端提交核验通过。\n演示文档增加了缩放和旋转。\n"
            "浏览器兼容测试均通过。",
            "账单系统已完成升级并上线。",
            "已将改动推送至 GitHub。\n远程 main 与本地提交一致。",
            "GitLab 推送成功，远端提交已核验。",
        ):
            for semantic in ("", "milestone"):
                with self.subTest(text=text, semantic=semantic):
                    result = assess(text, ["auto-task"], "project", semantic)
                    self.assertEqual(result["importance"], 0.70)
                    self.assertIn("里程碑", result["importance_reason"])

    def test_upgrade_and_push_incomplete_or_reverted(self):
        """章节引用、未完成发布、无核验或已撤回的推送均不能作为交付依据。"""
        for text in (
            "计划明天升级上线。",
            "在线预览已升级上线。出现异常后已回滚。",
            "文档里写着“已升级上线”。",
            "已升级上线流程说明。",
            "已同步到 GitHub，回归测试通过。",
            "已同步到 GitHub，远端权限校验通过。",
            "新功能已升级上线，随后紧急回滚。",
            "今天远端提交核验通过。",
            "已同步到 GitHub，远端提交核验未通过。",
            "尚未推送至 GitHub，远端提交核验通过。",
            "请同步到 GitHub，远端核验通过后再发布。",
            "已推送到 GitHub，远端与本地提交不一致。",
            "已推送到 GitHub。远端提交核验失败。",
            "已推送到 GitHub。整理了运维文档。远端提交核验通过。",
            "已同步到 GitHub，远端核验通过。随后已撤销推送。",
            "本地目录同步成功，远端提交核验通过。",
            "“已同步到 GitHub，远端核验通过。”",
        ):
            for semantic in ("", "milestone"):
                with self.subTest(text=text, semantic=semantic):
                    self.assertEqual(assess(text, ["auto-task"], "project", semantic)["importance"], 0.50)

    def test_completed_without_model(self):
        for text in DELIVERED:
            with self.subTest(text=text):
                result = assess(text, ["auto-task"], "project")
                self.assertEqual(result["importance"], 0.70)
                self.assertIn("里程碑", result["importance_reason"])

    def test_uncertain_results_override_similarity(self):
        """即使向量把失败或示例归入交付类，也不能仅凭相似度认定成功。"""
        for text in NOT_DELIVERED + CONTRASTS:
            for label in ("milestone", ""):
                with self.subTest(text=text, label=label):
                    self.assertEqual(assess(text, [], "project", label)["importance"], 0.50)

    def test_request_is_not_a_delivery(self):
        for text in (
            "请完成部署。",
            "需要完成发布。",
            "怎么完成迁移？",
            "下周正式上线。",
            "无法通过验收。",
        ):
            with self.subTest(text=text):
                self.assertEqual(assess(text, [], "project", "milestone")["importance"], 0.50)

    def test_semantic_paraphrase_needs_context_and_outcome(self):
        text = "正式环境的流量现已全部交由新集群承接。"
        self.assertEqual(assess(text, [], "project")["importance"], 0.50)
        self.assertEqual(assess(text, [], "project", "milestone")["importance"], 0.70)
        for neutral in ("生产环境的值班表。", "表格已经填完。"):
            self.assertEqual(assess(neutral, [], "project", "milestone")["importance"], 0.50)

    def test_manual_priority_and_visibility(self):
        writer = Principal("author", {"role": "writer", "projects": ["demo"]})
        text = "已完成备份、部署和回归。"
        data = {"project": "demo", "content": text, "importance": 0}
        self.assertEqual(prepare(data, writer)["importance"], 0)
        self.assertEqual(prepare(data, writer, importing=True)["importance"], 0)
        self.assertEqual(assess(text, ["keep"], "project", "milestone")["importance"], 0.90)
        self.assertEqual(assess(text, ["架构决策"], "project", "milestone")["importance"], 0.85)
        private = assess(text + "请勿共享。", [], "project", "milestone")
        self.assertEqual((private["layer"], private["importance"]), ("agent", 0.70))
        self.assertEqual(assess(text, [], "session", "milestone")["layer"], "session")


if __name__ == "__main__":
    unittest.main()
