"""通过离线钩子和隔离服务检查摘要、归属和里程碑判断。"""
import unittest

import hook_summary as summary
from test_release_summary import COMMIT, URL
from test_v5415_regressions import KB, MEMORY, PERSONAL, isolated, payload, query, writable

RELEASE = "Hahah 服务已上线。"


def deliver(text):
    """读取最终落库内容及通知数量，防止只验证客户端的中间文本。"""
    with isolated() as case:
        case.user = writable()
        if summary.summarize(text, True):
            case.send(**payload(text))
        return (query("SELECT project,layer,importance,content FROM memories ORDER BY id"),
                query("SELECT count(*) FROM hook_event")[0][0])


class SummaryTests(unittest.TestCase):
    def test_01_short_confidentiality_applies_before_selection(self):
        for directive in ("本轮保密", "以上内容请保密。", "本轮保密。"):
            rows, events = deliver(RELEASE + "\n" + directive)
            self.assertEqual([(PERSONAL, "agent")], [row[:2] for row in rows], directive)
            self.assertEqual(0, events)
            self.assertIn(RELEASE, rows[0][3])

    def test_02_absolute_paths_are_never_shared(self):
        for location in ("/snapshot.tar.gz", "/archive/snapshot.tar.gz", r"D:\archive\copy.bak"):
            text = f"{RELEASE}备份路径为 {location}（含源码），核对 21 份原件一致。"
            for routing in (False, True):
                result = "\n".join(summary.filtered_lines(text, for_routing=routing))
                self.assertNotIn(location, result)
                self.assertIn("核对 21 份原件一致", result)
                self.assertEqual(result, summary.recheck_summary(result))
        table = "项目|结果\n---|---\nHahah|已完成配置文件 /settings.yaml 校验"
        self.assertEqual([], deliver(table)[0])
        self.assertEqual("", summary.summarize("已更新配置文件 /settings.yaml，核对通过。"))

    def test_03_negative_main_does_not_override_majority(self):
        text = ("Hahah 不是主项目，已完成文档校验。\n9598 知识库已完成升级。\n"
                "9598 知识库已完成发布。\n线上数据库已备份。")
        rows, _ = deliver(text)
        self.assertEqual([(KB, "agent")], [r[:2] for r in rows if "数据库已备份" in r[3]])
        self.assertTrue(any(r[0] == MEMORY and "文档校验" in r[3] for r in rows))

    def test_14_release_commit_grammar(self):
        for head in (f"提交号为 {COMMIT}。", "提交号为 `16bee18`，核对 21 份原件一致。",
                     f"commit {COMMIT}."):
            rows, _ = deliver(f"Hahah 服务已上线，{head}\n健康接口返回 200。")
            self.assertEqual([(MEMORY, "project", 0.7)], [r[:3] for r in rows])
            self.assertIn("16bee18", rows[0][3])
            self.assertNotIn(COMMIT, rows[0][3])
            self.assertIn("返回 200", rows[0][3])
        self.assertIn(COMMIT[:12], summary.summarize(f"Hahah deployed, commit {COMMIT}."))
        for bad in ("提交号为 " + COMMIT + ".private", "提交号为 `16bee18`，Token=example"):
            self.assertEqual("", summary.summarize(RELEASE + bad, True))

    def test_15_commit_on_own_line(self):
        for link in ("[发布提交 `16bee18`](" + URL + ")", "提交号：" + COMMIT):
            rows, _ = deliver(RELEASE + "\n" + link)
            self.assertEqual([MEMORY], [r[0] for r in rows])
            self.assertIn("16bee18", rows[0][3])
            self.assertNotIn("https:", rows[0][3])

    def test_16_expected_column_is_never_delivery(self):
        for columns, values in (("实际结果|预期结果", "等待审批|已部署上线"),
                                ("预期结果|实际结果", "已部署上线，健康检查通过|等待审批"),
                                ("实际状态|预期状态", "已上线|已回滚")):
            rows, _ = deliver(f"项目|{columns}\n---|---|---\nHahah|{values}")
            self.assertEqual([0.7 if values.startswith("已上线") else 0.5], [r[2] for r in rows])
            self.assertIn("预期", rows[0][3])

    def test_17_actual_check_cell_can_commit_or_revert(self):
        for prefix, value, score in ((RELEASE + "\n", "已回滚", 0.5), ("", "已部署上线", 0.7)):
            rows, _ = deliver(prefix + "检查项|实际结果\n---|---\nHahah|" + value)
            self.assertEqual([score], [r[2] for r in rows])
        self.assertEqual(0.5, deliver("Hahah 已更新文案「已部署上线」。")[0][0][2])

    def test_18_rollback_must_survive_summary_and_scoring(self):
        for text in (RELEASE + "\n紧急回滚。", "Hahah 已上线，发现异常后立即回滚。"):
            rows, _ = deliver(text)
            self.assertEqual([(MEMORY, 0.5)], [(r[0], r[2]) for r in rows])
            self.assertIn("回滚", rows[0][3])

    def test_18_conditional_rollback_does_not_undo_delivery(self):
        rows, _ = deliver("Hahah 已上线。\nHahah 已配置预案，如果监控报警就立即回滚。")
        self.assertEqual([0.7], [r[2] for r in rows])

    def test_19_address_rule_text_not_a_literal(self):
        head = "检查项|优化前|优化后\n---|---|---\n"
        row = "发布链接|❌ 影响摘要提取|✅ 移除地址，保留说明"
        self.assertIn("移除地址，保留说明", summary.summarize(head + row, True))
        for bad in ("地址|旧值|已更新", row + " https://example.invalid", row + " 192.0.2.1"):
            self.assertEqual("", summary.summarize(head + bad, True))
