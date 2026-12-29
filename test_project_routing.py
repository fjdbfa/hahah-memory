"""合成项目路由样本，验证名称优先级、侧面引用、授权和多行摘要边界。"""

import unittest
from itertools import permutations
from unittest.mock import Mock

from memory_server.project_routing import PERSONAL, classify_lines, route_lines

MEMORY = "shared-memory"
KB = "codex-local-kb95598"
ALLOWED = {MEMORY, KB}

# 与旧基准分开计数。每条只有一个预期归属，独立样本之间不能继承主题。
NAME_CASES = {
    MEMORY: [
        "✅ Hahah Memory V6.2 已部署上线，回归检查通过。",
        "已完成 Hahah 记忆管理项目的管理页改版。",
        "本次给 HAHAH MEMORY 修复附件预览。",
        "已对 Hahah 进行了回归验证。",
        "测试通过，记忆工作台已恢复访问。",
        "记忆管理器的启动参数已更新。",
        "Hahah Memory 已上线，顺便提到了 9598 知识库。",
        "已完成 Hahah 部署，95598 仅作为参考。",
        "借鉴 9598 知识库的分组方式，Hahah 已支持目录筛选。",
        "不是 9598 知识库，而是 Hahah 的索引升级完成。",
    ],
    KB: [
        "9598 知识库已调整分页默认值。",
        "已部署 9598知识库 的测试版本。",
        "已验证 PortalAssistant 的启动参数。",
        "KB95598 的查询接口已修复。",
        "405 私有云小助手已支持文档下载。",
        "95598 测试环境的配置已更新。",
        "今天主线是 9598 知识库，顺手看了一眼 Hahah。",
        "Hahah 只是参考，9598 知识库已修复文档上传。",
        "顺带提及 Hahah，实际项目是 9598 知识库。",
        "已完成 9598 知识库联调，Hahah Memory 仅供参考。",
    ],
    PERSONAL: [
        "今天更新了读书笔记，顺便提到 Hahah Memory 的排版。",
        "采购清单已整理，顺带看过 9598 知识库。",
        "已完成摄影社页面，样式参考 Hahah Memory。",
        "以 Hahah 为例，说明命令行的参数应该如何填写。",
        "周末看了 Hahah Memory 的演示。",
        "个人预算已调整，参考过 PortalAssistant 的表格。",
        "这次修改与 Hahah 无关。",
        "新的日历组件已完成，Hahah 只是举例。",
        "已对比 9598 知识库和 Hahah 的接口命名。",
        "Hahah 和 9598 知识库的版本都已更新。",
        "已测试一个类似于 Hahah 的笔记工具。",
        "已完成博客样式，借鉴了记忆工作台的图标。",
        "我曾用过 95598，现在已经改用其他软件。",
        "已完成个人计划，Hahah 后续再看。",
        "目前仅提及记忆管理器，不涉及代码变更。",
        "Hahah Memory 的界面仅作参考。",
        "文档示例来自 9598 知识库。",
        "已整理示例，Hahah Memory 未改动。",
        "用 9598 知识库作为例子，介绍了全文搜索。",
        "已核对培训材料，例如 Hahah 的登录页。",
    ],
}


class ProjectRoutingTest(unittest.TestCase):
    """所有有明确名称或排除依据的行必须在本地模型不可用时仍然正确。"""

    def setUp(self):
        self.offline = Mock()
        self.offline.embed.side_effect = AssertionError("已确定的内容不应调用向量推理")

    def test_names_and_incidental_mentions(self):
        for project, texts in NAME_CASES.items():
            for text in texts:
                with self.subTest(text=text):
                    self.assertEqual(route_lines(self.offline, [(text, PERSONAL)], ALLOWED), [project])

    def test_alias_collision_and_authorization(self):
        extra = {"other": {"星河计划", "Hahah"}, "second": {"星河计划"}}
        lines = [("星河计划发布成功", "other"), ("已完成 Hahah 升级", MEMORY)]
        decisions = classify_lines(self.offline, lines, ALLOWED | set(extra), extra)
        self.assertEqual(decisions, [(PERSONAL, "route-personal")] * 2)
        self.assertEqual(route_lines(self.offline, [("Hahah 上线通过", MEMORY)], {KB}), [PERSONAL])
        self.assertEqual(route_lines(self.offline, [("新项目已完成升级", "other")], {KB}), [PERSONAL])
        self.assertEqual(route_lines(self.offline, [("新项目只是示例", "other")], {"other"}), [PERSONAL])
        self.assertEqual(route_lines(self.offline, [("9598 项目已完成上线", PERSONAL)], ALLOWED), [KB])
        self.assertEqual(route_lines(self.offline, [("9598 已上线，顺便提到 Hahah", PERSONAL)], ALLOWED), [KB])
        self.assertEqual(route_lines(self.offline, [("本轮处理 9598 条数据", KB)], ALLOWED), [PERSONAL])
        self.assertEqual(route_lines(self.offline, [("客服电话是 95598", KB)], ALLOWED), [PERSONAL])
        self.assertEqual(route_lines(self.offline, [("Hahah 和 9598 的方案已经确定", MEMORY)], ALLOWED),
                         [PERSONAL])

    def test_desktop_name_and_boundary(self):
        extra = {"other": {"星河计划"}}
        lines = [("星河计划已升级", PERSONAL), ("另一篇笔记提到了星河计划", "other")]
        self.assertEqual(classify_lines(self.offline, lines, {"other"}, extra),
                         [("other", "route-name"), (PERSONAL, "route-personal")])
        model = Mock()
        model.embed.return_value = []
        lines = [(s, PERSONAL) for s in ("myHahahSuite", "95598012", "xPortalAssistant", "kb95598_extra")]
        self.assertEqual(route_lines(model, lines, ALLOWED), [PERSONAL] * len(lines))

    def test_only_technical_details_follow_a_unique_subject(self):
        model = Mock()
        model.embed.return_value = []
        lines = [
            ("Hahah 已升级", MEMORY),
            ("使用 60 组测试样本进行了比对。", PERSONAL),
            ("管理界面已完成回归测试。", PERSONAL),
            ("个人预算已更新。", PERSONAL),
            ("另一个项目的发布计划已更新。", PERSONAL),
        ]
        decisions = classify_lines(model, lines, ALLOWED, same_turn=True)
        self.assertEqual([p for p, _ in decisions], [MEMORY, MEMORY, MEMORY, PERSONAL, PERSONAL])
        mixed = lines + [("9598 知识库也已上线", KB)]
        decisions = classify_lines(model, mixed, ALLOWED, same_turn=True)
        self.assertEqual([p for p, _ in decisions], [MEMORY, PERSONAL, PERSONAL, PERSONAL, PERSONAL, KB])
        self.assertEqual(route_lines(model, lines, ALLOWED), [MEMORY] + [PERSONAL] * 4)

    def test_late_subject_covers_release_and_results_in_every_order(self):
        """使用不同版本号和文案，检查名称出现在首行、末行以及客户端重组后的情形。"""
        lines = [
            ("✅ V6.7.2 已部署上线并同步 GitHub。", PERSONAL),
            ("规则调整后，未确定项目的摘要写入个人记忆。", PERSONAL),
            ("以上为合成样本测试结果。", PERSONAL),
            ("记录已移到 Hahah 记忆管理项目，保留原权限。", MEMORY),
        ]
        for order in permutations(lines):
            result = classify_lines(self.offline, order, ALLOWED, same_turn=True)
            self.assertEqual([p for p, _ in result], [MEMORY] * 4)
            self.assertEqual(sum(tag == "route-turn" for _, tag in result), 3)

    def test_other_project_and_private_notes_override_turn(self):
        lines = [
            ("主项目为 Hahah Memory，已完成版本验证。", MEMORY),
            ("已部署并同步到 GitHub。", PERSONAL),
            ("9598 知识库已完成网关改造。", KB),
            ("我的行程已更新，回归测试后去接家人。", PERSONAL),
        ]
        result = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual([p for p, _ in result], [MEMORY, MEMORY, KB, PERSONAL])
        lines[2] = ("小助手使用 Nacos 完成服务发现。", PERSONAL)
        lines[3] = ("部署后更新我的账号，请勿共享。", PERSONAL)
        result = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual([p for p, _ in result], [MEMORY, MEMORY, KB, PERSONAL])

    def test_main_project_is_not_selected_by_order_or_duplicate_votes(self):
        lines = [
            ("Hahah 已完成升级。", MEMORY),
            ("Hahah 已完成升级。", MEMORY),
            ("9598 知识库已更新接口。", KB),
            ("已部署上线。", PERSONAL),
        ]
        # 两个项目并列时不猜通用进展；第二条独立成果才会使主项目明确。
        result = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual(result[-1][0], PERSONAL)
        lines[1] = ("Hahah 已验证附件恢复。", MEMORY)
        result = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual([p for p, _ in result], [MEMORY, MEMORY, KB, MEMORY])

    def test_no_subject_and_unavailable_subject_stay_private(self):
        lines = [
            ("V2.4 已部署上线。", PERSONAL),
            ("博客样式参考 Hahah。", PERSONAL),
            ("9598 知识库已测试。", KB),
            ("另一个项目已部署。", PERSONAL),
        ]
        result = classify_lines(self.offline, lines, {MEMORY}, same_turn=True)
        self.assertEqual(result, [(PERSONAL, "route-personal")] * 4)

    def test_domain_as_primary_and_desktop_project_as_primary(self):
        lines = [("回归测试已通过。", PERSONAL), ("小助手已接入 Nacos。", PERSONAL)]
        result = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual([p for p, _ in result], [KB, KB])
        lines[1] = ("星河计划完成本期交付。", PERSONAL)
        result = classify_lines(self.offline, lines, {"other"}, {"other": {"星河计划"}}, same_turn=True)
        self.assertEqual([p for p, _ in result], ["other", "other"])
