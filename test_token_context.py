"""只用合成文本检查 Token 用量标题、安全复核和混合行过滤。"""

import unittest

from hook_summary import filtered_lines, recheck_summary, sensitive_line, summarize


class TokenContextTest(unittest.TestCase):
    def test_table_rules_are_not_usage_values(self):
        """说明可描述前后差异，用量仍要求计量值，凭据或不明短值使整行失效。"""
        table = ("优化项|优化前|优化后\n---|---|---\n"
                 "Token 用量说明|可能误过滤|增强上下文判断\n"
                 "Token 用量|800|600\n"
                 "Token 用量|可能误过滤|增强上下文判断\n"
                 "Token 用量说明|可能误过滤|甲乙\n"
                 "Token 过滤规则|默认短值|增强上下文判断\n"
                 "Token 用量说明|可能误过滤|默认 xy12\n"
                 "Token 用量说明|可能误过滤|增强上下文判断，Token＝xy\n"
                 "Token 过滤规则|原有过滤|增强判断，ghp_" + "x" * 16 + "\n"
                 "敏感信息|行级过滤|新增检查 sk-" + "a" * 16)
        expected = ["优化项 Token 用量说明，优化前 可能误过滤，优化后 增强上下文判断。",
                    "优化项 Token 用量，优化前 800，优化后 600。"]
        self.assertEqual(summarize(table, True).splitlines(), expected)
        self.assertEqual(list(filtered_lines(table, for_routing=True)), expected)
        self.assertEqual(recheck_summary("\n".join(expected)).splitlines(), expected)

    def test_usage_heading_and_plain_terms(self):
        """说明中的中英文冒号不应造成误删，摘要保留原有标点。"""
        for line in (
            "无需额外 Token：继续使用现有本地 BGE 向量模型。",
            "本次不额外消耗 Token: 复用已有的离线语义模型。",
            "无需额外Tokens：向量计算由本机模型完成。",
            "本次不消耗 Token：全部在本地完成。",
            "本轮不会额外消耗 Token：使用本地模型，不调用外部接口。",
            "已解决 Token 误过滤。",
            "讨论 Token 误过滤时仅使用合成样例。",
        ):
            with self.subTest(line=line):
                self.assertFalse(sensitive_line(line))
                self.assertEqual(summarize(line, include_general=True), line)
                self.assertEqual(recheck_summary(line), line)

    def test_markdown_keeps_explanation(self):
        """先去掉 Markdown 列表与强调符号，再判断用量说明。"""
        text = "- **无需额外 Token**：继续使用现有本地 BGE 向量模型。"
        self.assertEqual(summarize(text, True), "无需额外 Token：继续使用现有本地 BGE 向量模型。")

    def test_literal_empty_label_does_not_accept_values(self):
        text = "Token 误过滤。\x60无需额外 Token：\x60后面的冒号被识别为可能的密钥赋值。"
        self.assertIn("Token 误过滤", summarize(text, True))
        self.assertEqual(summarize(text.replace("：", "：abc"), True), "")
        self.assertEqual(summarize(text + "实际 Token=123", True), "")

    def test_assignments_and_disguised_values(self):
        """单个短值、混合行、伪装字段和正文夹带值都不得进入摘要或归类提示。"""
        valid = "无需额外 Token：继续使用现有本地 BGE 向量模型。"
        for line in (
            "Token：继续使用现有本地 BGE 向量模型。",
            "无需额外 Token：ab",
            "无需额外 Token：甲乙",
            "无需额外 Token: BGE",
            "无需额外 Token：'短值'",
            "无需额外 Token：\x60abc\x60",
            "无需额外 Token＝继续使用本地模型。",
            "无需额外 Ｔｏｋｅｎ：ｘｙｚ",
            "无需额外 To\u200bken：短值",
            "无需额外 access_token：继续使用本地模型。",
            "无需额外 Token：继续使用本地 abc 向量模型。",
            "无需额外 Token：abc，继续使用本地模型。",
            "无需额外 Token：继续使用本地模型，abc。",
            "已解决 Token 误过滤，token=ab",
            "密钥：甲乙，" + valid,
            valid + "Token: x",
            valid + "附注 ghp_" + "s" * 12,
            valid + "口令=短值",
        ):
            with self.subTest(line=line):
                self.assertTrue(sensitive_line(line))
                self.assertEqual(list(filtered_lines(line, for_routing=True)), [])
                self.assertEqual(summarize(line, include_general=True), "")
                self.assertEqual(recheck_summary(line), "")
