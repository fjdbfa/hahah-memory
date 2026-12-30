"""只用合成数据检查摘要预算、表格安全与服务端复核。"""
import unittest
from unittest.mock import patch

import hook_summary as summary
from memory_server import project_routing as routing
from memory_server.access import Principal
from memory_server.assessment import assess
from memory_server.encoder import LocalEncoder


class SummaryTableTest(unittest.TestCase):
    def test_textual_version_changes_keep_both_sides(self):
        table = ("优化项|V5.4.12|V5.4.13\n---|---|---\n"
                 "摘要行数|8 行|16 行\n字符上限|640|1200\n"
                 "表格数据|仅参与归类|提取有效数据并保存\n"
                 "Token 用量说明|可能误过滤|增强上下文判断\n"
                 "技术明细|容易被临时说明挤掉|优先保留技术成果\n"
                 "敏感信息|行级过滤|增加表头、单元格及整句检查")
        text = summary.summarize(table, True)
        self.assertEqual(text.splitlines(), [
            "优化项 摘要行数，V5.4.12 8 行，V5.4.13 16 行。",
            "优化项 字符上限，V5.4.12 640，V5.4.13 1200。",
            "优化项 表格数据，V5.4.12 仅参与归类，V5.4.13 提取有效数据并保存。",
            "优化项 Token 用量说明，V5.4.12 可能误过滤，V5.4.13 增强上下文判断。",
            "优化项 技术明细，V5.4.12 容易被临时说明挤掉，V5.4.13 优先保留技术成果。",
            "优化项 敏感信息，V5.4.12 行级过滤，V5.4.13 增加表头、单元格及整句检查。",
        ])
        self.assertEqual(summary.recheck_summary(text), text)

    def route_table(self, table):
        """测试服务端独立识别的项目名，不需要数据库或向量模型。"""
        names = {"codex-local-sky": {"星河计划"}}
        projects = ["shared-memory", "codex-local-kb95598", *names]
        writer = Principal("example", {"role": "writer", "projects": [*projects, routing.PERSONAL]})
        text = summary.recheck_summary(summary.summarize(table, True))
        targets = {routing.PERSONAL: (text, None, "route-personal")}
        with patch.object(routing, "project_names", return_value=names):
            plan = routing.route_turn(None, writer, LocalEncoder(), targets, projects, set())
        return {project: group[0] for project, group in plan.items()}

    def test_save_status_does_not_change_project(self):
        table = "内容|是否保存\n---|---\nHahah 已完成版本升级|是\n9598 知识库已完成接口测试|"
        for status, expected in (("是", "已保存"), ("否", "未保存")):
            with self.subTest(status=status):
                self.assertEqual(self.route_table(table + status), {
                    "shared-memory": "保存检查，已保存「Hahah 已完成版本升级」。",
                    "codex-local-kb95598": f"保存检查，{expected}「9598 知识库已完成接口测试」。",
                })

    def test_only_same_project_and_scope_compact(self):
        table = ("内容|是否保存\n---|---\n星河计划已备份|是\n星河计划已上线|是\n"
                 "星河计划个人笔记，仅自己可见|是\nHahah 已完成升级|是")
        self.assertEqual(self.route_table(table), {
            "codex-local-sky": "保存检查，已保存「星河计划已备份」、「星河计划已上线」。",
            routing.PERSONAL: "保存检查，已保存「星河计划个人笔记，仅自己可见」。",
            "shared-memory": "保存检查，已保存「Hahah 已完成升级」。",
        })

    def test_check_results_cannot_join_different_projects(self):
        table = "检查项|实际结果\n---|---\n判断依据|星河计划已通过\n技术明细完整性|Hahah 已通过"
        self.assertEqual(self.route_table(table), {
            "codex-local-sky": "检查结果，判断依据「星河计划已通过」。",
            "shared-memory": "检查结果，技术明细完整性「Hahah 已通过」。",
        })

    def test_comparisons_preserve_column_meaning(self):
        table = ("| 测试指标 | 优化前 | 优化后 |\n|:---|---:|---:|\n"
                 "| 响应耗时 | 520 ms | **95 ms** |\n| 召回率 | 65.5% | 90% |\n"
                 "| 回归用例 | 3/7 | 7/7 |\n")
        text = summary.summarize(table, True)
        self.assertEqual(text.splitlines(), [
            "测试指标 响应耗时，优化前 520 ms，优化后 95 ms。",
            "测试指标 召回率，优化前 65.5%，优化后 90%。",
            "测试指标 回归用例，优化前 3/7，优化后 7/7。",
        ])
        self.assertEqual(summary.recheck_summary(text), text)
        self.assertEqual(summary.recheck_summary(table), "")

    def test_implicit_edges_and_memory_numbers(self):
        text = summary.summarize("记忆 | 修正前 | 修正后\n---|---|---\n#17 默认视图 | 个人 50% | 星图 70%")
        self.assertEqual(text, "记忆 #17 默认视图，修正前 个人 50%，修正后 星图 70%。")
        self.assertEqual(summary.recheck_summary(text), text)

    def test_status_grouping_keeps_negative_and_not_a_release(self):
        text = summary.summarize("内容 | 是否保存\n---|---\n缓存预热 | ✅\n重试机制 | 是\n"
                                 "服务已升级上线 | ❌\n向量查询 | 否")
        self.assertEqual(text.splitlines(), [
            "保存检查，已保存「缓存预热」、「重试机制」。",
            "保存检查，未保存「服务已升级上线」、「向量查询」。",
        ])
        self.assertEqual(assess(text, ["auto-task"], "project")["importance"], 0.50)

    def test_invalid_and_private_headers_are_never_promoted(self):
        for header in ("字段 | 值", "指标 | 密钥", "账号 | 手机", "项目 | Token", "未知 | 描述"):
            with self.subTest(header=header):
                raw = header + "\n---|---\n演示项目 | 已完成 123"
                self.assertEqual(summary.summarize(raw, True), "")
                self.assertEqual(list(summary.filtered_lines(raw, for_routing=True)), [])

    def test_sensitive_cells_never_reach_vectors_or_project_clues(self):
        rows = [
            "密码 | 12", "Token | 已验证", "access_token | 123", "ＡＰＩ Ｋｅｙ | 12",
            "回归 | demo@example.test 已通过", "服务 | 192.0.2.1", "已通过 | https://example.invalid/123",
            "已发现 | /srv/private/42", "凭据 | 已完成", "接口 | 123 | 未知字段",
            "审核 | 12345678901", "重试 | 已完成，Token=xx", "通过 | \x60short12\x60",
            "To\u200bken | 99", "密钥轮换 | 通过", "已完成 | Ｔｏｋｅｎ＝xx",
            "回归 | sk-" + "z" * 16, "已校验 | 120-1234-4567", "api_key | xy12",
            "Token 用量 | abc123", "Token 预算 | 默认 xy12", "用户 ID | 10002", "字段 | xy12",
        ]
        doc = "指标 | 结果\n---|---\n" + "\n".join(rows) + "\n延迟 | 12ms"
        with patch.object(summary, "turn_scores", return_value={}) as score:
            self.assertEqual(summary.summarize(doc, True), "指标 延迟，结果 12ms。")
            score.assert_called_once_with(["指标 延迟，结果 12ms。"])
        self.assertEqual(list(summary.filtered_lines(doc, for_routing=True)), ["指标 延迟，结果 12ms。"])

    def test_adjacent_private_table_starts_a_new_scope(self):
        text = "指标|值\n---|---\nToken 用量|800\n用户|密码\n---|---\n内部项目|1234"
        self.assertEqual(summary.summarize(text, True), "指标 Token 用量，值 800。")

    def test_no_code_blocks_quotes_or_unstructured_rows(self):
        table = "项目 | 状态\n---|---\n演示 | 已完成"
        for text in ("~~~\n" + table + "\n~~~", "> " + table.replace("\n", "\n> "),
                     "    " + table.replace("\n", "\n    "), "项目|已完成", "项目|状态\n---|---|---\n工具|已完成"):
            self.assertEqual(summary.summarize(text, True), "")

    def test_budget_with_model_and_without_model(self):
        facts = ["服务已升级上线。", "源码及数据库备份已核验。", "本轮不额外消耗 Token。",
                 "线上服务和远端提交均已核验。"]
        filler = [f"正在检查第{i}项测试。" for i in range(21)]
        table = "指标|调整前|调整后\n---|---|---\n命中率|40%|75%"
        msg = "\n".join([*filler, *facts, table])
        for scores in ({}, {line: 0.99 for line in filler}):
            with patch.object(summary, "turn_scores", return_value=scores):
                text = summary.summarize(msg, True)
                self.assertEqual(len(text.splitlines()), 16)
                self.assertIn("\n".join(facts), text)
                self.assertIn("调整前 40%，调整后 75%", text)
                self.assertEqual(summary.recheck_summary(text), text)

    def test_character_budget_never_slices_a_fact(self):
        lines = ["已完成" + "甲" * 696, "已验证" + "乙" * 497, "索引就绪。"]
        self.assertEqual(summary.fit_summary(lines), lines[0] + "\n" + lines[1])
        self.assertEqual(summary.fit_summary([lines[0], lines[1] + "超", lines[2]]), lines[0] + "\n" + lines[2])
        self.assertEqual(summary.recheck_summary("甲" * 1201), "")
        self.assertEqual(summary.summarize("已完成测试。"), "已完成测试。")
