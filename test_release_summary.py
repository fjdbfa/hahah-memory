"""发布摘要的脱敏与归类回归，所有投递严格使用隔离夹具。"""
import unittest

import hook_summary as summary
from test_v5415_regressions import MEMORY, isolated, payload

COMMIT = "16bee18" + "a" * 33
URL = "https://github.com/example/demo/commit/" + COMMIT
HEAD = ("**Hahah Memory V5.4.15 已上线，20 个问题全部修复，并已同步到 GitHub。** "
        "[管理页](https://example.invalid/admin) · [发布提交 `16bee18`](" + URL + ")")
CHECK = ("- **备份与数据核对**。已备份源码和数据库，恢复点为 `/srv/private/pre-release-000001`。"
         "上线后逐项核对了 479 条记忆、51 条历史版本和 21 份原件，原件 SHA-256 全部一致。")


class ReleaseSummaryTests(unittest.TestCase):
    def test_commit_link_keeps_release_and_project_hint(self):
        result = summary.summarize(HEAD, True)
        self.assertIn("V5.4.15 已上线", result)
        self.assertIn("16bee18", result)
        self.assertNotIn("https:", result)
        self.assertEqual([result], list(summary.filtered_lines(HEAD, for_routing=True)))
        self.assertEqual(result, summary.recheck_summary(result))

    def test_short_and_full_commit_ids_require_context(self):
        for label in ("提交号：`16bee18`", "commit " + COMMIT, "提交 " + COMMIT.upper(),
                      "[`16bee18`](" + URL + ")"):
            with self.subTest(label=label):
                result = summary.summarize("服务已上线，" + label + "，回归通过。", True)
                self.assertIn("16bee18", result.lower())
                self.assertNotIn(COMMIT, result.lower())
                self.assertEqual(result, summary.recheck_summary(result))

    def test_bare_release_url_does_not_eat_following_checks(self):
        for url in (URL, "`https://github.com/example/demo/releases/tag/v1.2.3`"):
            with self.subTest(url=url):
                result = summary.summarize("已上线 " + url + "，核对 21 份原件全部一致。")
                self.assertIn("核对 21 份原件全部一致", result)
                self.assertNotIn("github.com", result)

    def test_backup_path_is_redacted_before_routing_and_recheck(self):
        for path in ("`/srv/private/pre-release-000001`", r"`D:\private folder\release.bak`",
                     "/srv/private/release", r"D:\private\release.bak"):
            with self.subTest(path=path):
                msg = CHECK.replace("`/srv/private/pre-release-000001`", path)
                result = summary.summarize(msg, True)
                self.assertNotIn("private", result)
                self.assertIn("479 条记忆、51 条历史版本和 21 份原件", result)
                self.assertIn("SHA-256 全部一致", result)
                self.assertEqual([result], list(summary.filtered_lines(msg, for_routing=True)))
                self.assertEqual(result, summary.recheck_summary(result))

    def test_backup_paths_next_to_chinese_text_never_leak(self):
        for location in ("备份路径为/srv/private/a+b/archive", "备份位于 /srv/private/archive",
                         "备份完成，保存到 `/srv/private/archive`"):
            with self.subTest(location=location):
                result = summary.summarize("上线成功，" + location + "，核对 21 份原件。", True)
                self.assertNotIn("private", result)
                self.assertIn("核对 21 份原件", result)
        self.assertEqual("", summary.summarize("已上线，备份路径：/srv/private folder/name。核对通过。", True))

    def test_short_release_and_malformed_links(self):
        self.assertIn("已上线", summary.summarize("已上线 " + URL, True))
        self.assertIn("核对 21 份原件", summary.summarize("已上线 " + URL + ",核对 21 份原件。", True))
        for url in (URL + "?token=example", "https://user:example@github.com/demo", URL + "?signature=demo"):
            line = "服务发布已完成，[提交 `16bee18`](" + url + ")"
            self.assertEqual("", summary.summarize(line, True))
            self.assertEqual([], list(summary.filtered_lines(line, for_routing=True)))

    def test_unrelated_literals_and_mixed_secrets_still_rejected(self):
        for line in ("已部署，值为 `16bee18`", "已上线 " + COMMIT,
                     "已更新配置 `/srv/private/app`", "已上线，提交 `16bee18xx`",
                     HEAD + "，Token=example", HEAD + "，密钥为 abc123",
                     CHECK + "，Bearer example", CHECK + "，配置 `/etc/private/app`",
                     "已上线 " + URL + "，Token=example"):
            with self.subTest(line=line):
                self.assertEqual("", summary.summarize(line, True))
                self.assertEqual([], list(summary.filtered_lines(line, for_routing=True)))

    def test_short_check_results_are_not_headings_or_personal_votes(self):
        from memory_server.turn_details import is_delivery_detail

        for line in ("健康接口返回 503。", "核对 21 份原件一致。", "Linux 跳过 22 项。"):
            with self.subTest(line=line):
                self.assertEqual(line, summary.summarize(line, True))
                self.assertTrue(is_delivery_detail(line.lower()))
        self.assertEqual("", summary.summarize("Windows 测试结果。", True))
        for line in ("如果健康接口返回 200。", "账单核对 21 份。"):
            self.assertFalse(is_delivery_detail(line.lower()))

    def test_delivery_is_one_milestone_and_retry_is_idempotent(self):
        message = "\n".join([HEAD, "Windows 通过 166 项，Linux 通过 144 项。", CHECK,
                             "最终健康接口和管理页均返回 200。"])
        with isolated() as fixture:
            request = payload(message)
            self.assertEqual(MEMORY, request.get("turn_project"))
            self.assertNotIn("private", str(request))
            self.assertNotIn("https:", str(request))
            first = fixture.send(**request)
            self.assertEqual(1, len(first["ids"]))
            self.assertEqual(first["ids"], fixture.send(**request)["ids"])
            row, = fixture.rows().values()
            self.assertEqual(MEMORY, row["project"])
            self.assertEqual(0.7, row["importance"])
            self.assertEqual(summary.summarize(message, True), row["content"])
            self.assertEqual(4, len(row["content"].splitlines()))
