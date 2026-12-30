"""合成项目路由样本，验证名称优先级、侧面引用、授权和多行摘要边界。"""

import unittest
from itertools import permutations
from unittest.mock import Mock, patch

from memory_server import project_routing as routing
from memory_server.project_routing import PERSONAL, classify_lines, route_lines

MEMORY = "shared-memory"
KB = "codex-local-kb95598"
ALLOWED = {MEMORY, KB}

# 同轮出现明确主项目后，交付明细不应受前缀、语序或分组顺序影响。
DELIVERY_CASES = (
    "线上源码、数据库及文件原件已备份，服务运行正常。",
    "在发布之前，已备份生产库、源码和配置。",
    "今天凌晨已对生产数据库执行了完整备份。",
    "现已为应用配置和源代码创建快照。",
    "校验通过的是这次生成的数据库备份。",
    "原件与配置文件已经完成备份校验。",
    "本次在生产环境完成了新版本部署。",
    "服务重启后，线上健康检查全部通过。",
    "目前服务已恢复正常运行。",
    "最新代码已经推送到 GitHub。",
    "GitHub 上的提交已和线上版本同步。",
    "在隔离副本上，回归用例已全部通过。",
    "验收结果显示，全部 36 项测试均已通过。",
    "刚刚跑完的 12 组回放测试全部成功。",
    "校验结果：生产库和文件原件的校验和一致。",
    "同步完成后，服务端重启成功。",
)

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

    def test_previous_topic_needs_continuity_and_permission(self):
        """模拟相似与不相似向量，历史主题不可覆盖有主次的本轮结论或私人事项。"""
        prior = {"project": MEMORY, "content": "文件记忆支持 PDF 预览，已上线并验证通过。"}
        delivery = "PDF 预览已升级上线，回归测试通过。"
        model = Mock()

        def decide(*texts, allowed=ALLOWED, hint=None):
            return classify_lines(model, [(t, PERSONAL) for t in texts], allowed,
                                  same_turn=True, previous=prior, hint=hint)

        with patch.object(routing, "unit", side_effect=lambda point: point):
            model.embed.return_value = [(1, 0), (1, 0)]
            self.assertEqual(decide(delivery), [(MEMORY, "route-followup")])
            self.assertEqual(decide(delivery, "周末已完成个人预算整理。"),
                             [(MEMORY, "route-followup"), (PERSONAL, "route-personal")])
            self.assertEqual(decide(delivery, allowed={KB})[0][0], PERSONAL)
            self.assertEqual(decide(delivery, hint=KB)[0][0], KB)
            self.assertEqual(decide("9598 知识库的 PDF 预览已升级上线。")[0][0], KB)
            self.assertEqual(decide("请保密，PDF 预览已升级上线。")[0][0], PERSONAL)
            self.assertEqual(decide("另一个项目的 PDF 预览已升级上线。")[0][0], PERSONAL)
            self.assertEqual(decide("已上线并验证通过。")[0][0], PERSONAL)
            model.embed.return_value = [(1, 0), (0, 1)]
            self.assertEqual(decide(delivery)[0][0], PERSONAL)
            model.embed.side_effect = RuntimeError("模型离线")
            self.assertEqual(decide(delivery)[0][0], PERSONAL)

    def test_names_and_incidental_mentions(self):
        for project, texts in NAME_CASES.items():
            for text in texts:
                with self.subTest(text=text):
                    self.assertEqual(route_lines(self.offline, [(text, PERSONAL)], ALLOWED), [project])

    def test_missing_name_is_not_an_incidental_reference(self):
        """对归类规则的描述可沿用主项目，实际旁述和个人信息仍然隔离。"""
        lines = [
            ("Hahah 已上线。", MEMORY),
            ("已验证未明确提及项目名称时的自动记忆归类。", PERSONAL),
            ("未直接提及项目名，仅供参考。", PERSONAL),
            ("未提及项目名称，顺便提到 9598 知识库。", PERSONAL),
            ("未提及项目名，我的日历已更新。", PERSONAL),
        ]
        result = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual([project for project, _ in result], [MEMORY, MEMORY, PERSONAL, PERSONAL, PERSONAL])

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

    def test_numeric_amounts_are_not_project_lists(self):
        for text in ("已核对 9598 和 2400 两笔费用。", "已核对 2400、95598 两笔费用。", "9598 与 95598 都是订单号。"):
            with self.subTest(text=text):
                self.assertEqual(route_lines(self.offline, [(text, KB)], ALLOWED), [PERSONAL])
        self.assertEqual(route_lines(self.offline, [("9598 和 Hahah 项目联合发布。", KB)], ALLOWED), [PERSONAL])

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

    def test_delivery_details_need_a_main_project(self):
        """有明确主项目才能继承。无主题、并列和归档候选不会放宽权限。"""
        hahah = ("Hahah 已完成版本升级。", MEMORY)
        kb = ("9598 知识库已完成接口修复。", KB)
        for text in DELIVERY_CASES:
            with self.subTest(text=text):
                row = (text, PERSONAL)
                for topic in (hahah, kb):
                    routed = classify_lines(self.offline, [row, topic], ALLOWED, same_turn=True)
                    self.assertEqual(routed[0], (topic[1], "route-turn"))
                for lines in ([row], [row, hahah, kb]):
                    self.assertEqual(classify_lines(self.offline, lines, ALLOWED, same_turn=True)[0],
                                     (PERSONAL, "route-personal"))
                denied = classify_lines(self.offline, [row, hahah], {KB}, same_turn=True)
                self.assertEqual(denied, [(PERSONAL, "route-personal")] * 2)

    def test_delivery_words_do_not_override_exceptions(self):
        """真实主项目不吸收其他项目、个人备份、纯举例和表示未定归属的内容。"""
        cases = (
            ("9598 知识库的源码已备份。", KB),
            ("小助手在 Nacos 上的服务重启成功。", KB),
            ("另一个项目的生产数据库已备份。", PERSONAL),
            ("周末已备份家庭服务器的数据库。", PERSONAL),
            ("个人网站源码已完成备份。", PERSONAL),
            ("我的相册已备份，服务恢复正常。", PERSONAL),
            ("原件已备份，请勿共享。", PERSONAL),
            ("例如，生产数据库已完成备份。", PERSONAL),
            ("本次演示讲解如何避免将测试数据写入线上数据库。", PERSONAL),
            ("不确定归属的服务器已经重启成功。", PERSONAL),
            ("计划用测试副本验证一遍，具体项目还没确定。", PERSONAL),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                lines = [("本轮主项目是 Hahah。", MEMORY), (text, PERSONAL)]
                self.assertEqual(classify_lines(self.offline, lines, ALLOWED, same_turn=True)[1][0], expected)

    def test_unrelated_signals_are_not_joined(self):
        """孤立词、假设以及跨句凑出的关键词都不能借用同轮的项目。"""
        model = Mock()
        model.embed.return_value = []
        for text in ("今天讨论数据库备份方案。", "如果服务重启成功就通知我。", "数据库文档已更新。照片已备份。",
                     "明天计划部署服务。", "已经确认一切正常。", "会上提了一下备份。"):
            with self.subTest(text=text):
                lines = [("Hahah 已升级。", MEMORY), (text, PERSONAL)]
                self.assertEqual(classify_lines(model, lines, ALLOWED, same_turn=True)[1][0], PERSONAL)

    def test_routing_policy_and_unassigned_work_are_distinct(self):
        """说明自动归类行为的句子属于记忆系统，未知项目的备份仍保持私有。"""
        lines = [
            ("Hahah 已部署新版。", MEMORY),
            ("多个项目分别归类，归属不明时存入私有个人记忆。", PERSONAL),
            ("归属不明的生产数据库已经完成备份。", PERSONAL),
            ("另一个项目的自动记忆已完成备份。", PERSONAL),
        ]
        results = classify_lines(self.offline, lines, ALLOWED, same_turn=True)
        self.assertEqual([topic for topic, _ in results], [MEMORY, MEMORY, PERSONAL, PERSONAL])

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

    def test_external_clue_is_only_a_fallback_for_details(self):
        """客户端提示不能覆盖业务归属、并列主语、无权项目或私人事项。"""
        detail = ("本次已完成部署。", PERSONAL)
        change = ("匹配逻辑改为联合识别条件。", PERSONAL)
        personal = ("周末已完成家庭行程安排。", PERSONAL)
        def topics(lines, hint, allowed=ALLOWED):
            return [p for p, _ in classify_lines(self.offline, lines, allowed, same_turn=True, hint=hint)]

        self.assertEqual(topics([detail, change, personal], MEMORY), [MEMORY, MEMORY, PERSONAL])
        self.assertEqual(topics([detail, ("9598 知识库已升级", KB)], MEMORY), [KB, KB])
        self.assertEqual(topics([detail, ("小助手已接入 Nacos", PERSONAL)], MEMORY), [KB, KB])
        self.assertEqual(topics([detail, ("Hahah 已发布", MEMORY), ("9598 知识库已更新", KB)], MEMORY),
                         [PERSONAL, MEMORY, KB])
        for hint in (MEMORY, {}, [KB], "unknown", PERSONAL, None):
            self.assertEqual(topics([detail], hint, {KB}), [PERSONAL])

    def test_main_is_default_unless_an_independent_topic_wins(self):
        """弱关联仍继承；独立事项、其他项目、不可写项目和模型故障不泄漏。"""
        model = Mock()
        model.embed.side_effect = lambda texts: [b"sample"] * len(texts)
        lines = [("Hahah 已上线。", MEMORY), ("352 已补齐遗漏短句。", PERSONAL),
                 ("本机已安装 BGE 向量模型，不额外消耗 Token。", PERSONAL),
                 ("这句请勿共享。", PERSONAL), ("我重新看了昨晚的赛事回放。", PERSONAL)]
        profiles = {MEMORY: [(0.4,)], KB: [(0.4,)], PERSONAL: [(0.5,)]}

        def classify(allowed=ALLOWED):
            return classify_lines(model, lines, allowed, same_turn=True)

        with (
            patch.object(routing, "unit", return_value=(1.0,)),
            patch.object(routing, "profile_vectors", return_value=profiles),
            patch.object(routing, "independent_vectors", return_value=[(0.4,)]) as independent,
            patch.object(routing, "detail_vectors", return_value=[(0.31,)]) as vectors,
        ):
            self.assertEqual(classify()[1:], [(MEMORY, "route-turn")] * 2 + [(PERSONAL, "route-personal")] * 2)
            self.assertEqual(classify_lines(model, lines[1:2], ALLOWED, same_turn=True)[0][0], PERSONAL)
            independent.return_value = [(0.85,)]
            self.assertEqual(classify()[1][0], PERSONAL)
            independent.return_value = [(0.4,)]
            profiles[PERSONAL] = [(0.69,)]
            self.assertEqual(classify()[1][0], PERSONAL)
            profiles[PERSONAL] = [(0.5,)]
            vectors.side_effect = ValueError("模型不可用")
            self.assertEqual(classify()[1][0], PERSONAL)
            profiles[KB] = [(0.91,)]
            self.assertEqual(classify()[1][0], KB)
            self.assertEqual(classify({MEMORY})[1][0], PERSONAL)

    def test_short_semantics_and_private_intent(self):
        line = "保留个人隐私隔离和敏感信息过滤。"
        self.assertFalse(routing.private_intent(line))
        for extra in ("请勿共享。", "我的个人隐私隔离记录。", "个人隐私：不公开。"):
            self.assertTrue(routing.private_intent(line + "\n" + extra))
        model = Mock()
        pieces = [(line, PERSONAL), ("重复请求只执行一次。", PERSONAL), ("日志和缓存。", PERSONAL)]
        with patch.object(routing, "summary_examples", return_value=([(1, 0)], [(0, 1)])), \
                patch.object(routing, "unit", side_effect=lambda x: x):
            model.embed.return_value = [(1, 0), (1, 0), (0, 1)]
            self.assertEqual(routing.select_outcomes(model, pieces), pieces[:2])
            model.embed.side_effect = ValueError("离线")
            self.assertEqual(routing.select_outcomes(model, pieces), pieces[:1])

    def test_policy_outcome_inherits_but_proposal_stays_private(self):
        rows = [("Hahah 已上线", MEMORY),
                ("优化项目归类，向量模型相关说明能正确关联主项目。", PERSONAL),
                ("正常讨论凭据、密钥、Token 不再误过滤，疑似真实敏感信息继续过滤。", PERSONAL),
                ("计划讨论凭据不再误过滤的方案。", PERSONAL)]
        result = classify_lines(self.offline, rows, ALLOWED, same_turn=True)
        self.assertEqual([r[0] for r in result], [MEMORY, MEMORY, MEMORY, PERSONAL])

    def test_model_and_policy_details_follow_only_confirmed_work(self):
        lines = [("明细关联复用现有向量模型，不额外消耗 Token。", PERSONAL),
                 ("正常的用量说明会保留，疑似凭据继续过滤。", PERSONAL)]
        for name, project in (("Hahah", MEMORY), ("9598 知识库", KB)):
            result = classify_lines(self.offline, [(name + " 已上线", project), *lines], ALLOWED, same_turn=True)
            self.assertEqual(result[1:], [(project, "route-turn")] * 2)
        self.assertEqual(classify_lines(self.offline, lines, ALLOWED, same_turn=True),
                         [(PERSONAL, "route-personal")] * 2)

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
