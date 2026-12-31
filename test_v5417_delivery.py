"""失败重投、时间边界与交接来源的隔离回归。"""
import json
import sys
import time
import unittest
from unittest.mock import patch

import memory_jobs as jobs
import summary_outbox as outbox
from memory_policy import VECTOR
from test_routing_reliability import Principal, memory_client, service
from test_v5415_regressions import KB, MEMORY, PERSONAL, isolated, payload, query, queued, writable


class DeliveryTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_04_reload_binding_before_retry(self):
        with isolated() as case:
            q = queued(case)
            config = q.base / "client.local.json"
            config.write_text(json.dumps(q.config), encoding="utf-8")
            outbox.submit(q.config, dict(q.payload, routes=case.payload["routes"]))
            calls = []

            def send(cfg, op, data, **kwargs):
                calls.append(cfg["endpoint"])
                updated = dict(q.config, endpoint="https://updated.invalid/memory")
                config.write_text(json.dumps(updated), encoding="utf-8")
                raise OSError("模拟首次投递失败")

            with patch.object(memory_client, "request", send):
                outbox.main()
            self.assertEqual([q.config["endpoint"]], calls)
            self.assertEqual(1, len(list(q.directory.glob("*.failed"))))

    def test_01_direct_client_cannot_share_confidential_turn(self):
        with isolated() as case:
            service.dispatch(case.user, "session_start", case.payload)
            case.send(routes=None, summary="Hahah 已完成项目验收。\n本轮保密")
            row, = case.rows().values()
            self.assertEqual("agent", row["layer"])
            self.assertEqual([(0,)], query("SELECT count(*) FROM hook_event"))

    def test_09_rule_only_routing_retains_event_order(self):
        with isolated() as case:
            config = {"projects": {str(service.BASE): MEMORY}, "route_by_content": True,
                      "default_private_project": PERSONAL, "routing_aliases": {MEMORY: ["Hahah"]}}
            text = "Hahah 已完成数据库备份。\n服务已部署上线。\nHahah 线上异常，已回滚。\n本轮保密"
            event = dict(case.payload, hook_event_name="Stop", cwd=str(service.BASE), last_assistant_message=text)
            sent = []
            memory_client.handle(event, config, lambda cfg, op, data: sent.append(data) or {"ok": True})
            case.send(**dict(sent[0], semantic_projects=None))
            row = case.rows()[PERSONAL]
            self.assertEqual(text, row["content"])
            self.assertEqual(0.5, row["importance"])

    def test_08_partial_commit_notifies_before_retry(self):
        with isolated() as case:
            case.user = writable()
            req = payload("Hahah 已完成回归测试。\n9598 知识库已完成检索优化。")
            write = service.write_outcome
            calls = []

            def fail_second(*args, **kwargs):
                calls.append(1)
                if len(calls) == 2:
                    raise OSError("模拟第二组失败")
                return write(*args, **kwargs)

            old = service.live.snapshot()
            with patch.object(service, "write_outcome", side_effect=fail_second), self.assertRaises(OSError):
                case.send(**req)
            self.assertEqual(1, len(case.rows()))
            self.assertNotEqual(old["memory"], service.live.snapshot()["memory"])
            case.send(**req)
            self.assertEqual(2, len(case.rows()))

    def test_09_private_and_archived_retries_keep_line_order(self):
        for retry in (False, True):
            with isolated() as case:
                case.user = writable()
                if retry:
                    service.dispatch(case.user, "write", {"project": KB, "content": "9598 知识库现有记录。"})
                    text = "9598 知识库已完成数据库备份。\n个人笔记：服务已部署上线。\n9598 知识库线上异常，已回滚。"
                else:
                    text = "Hahah 已完成数据库备份。\n服务已部署上线。\nHahah 线上异常，已回滚。\n以上内容请勿共享。"
                req = payload(text)
                if retry:
                    with patch.object(service, "write_outcome", side_effect=OSError), self.assertRaises(OSError):
                        case.send(**req)
                    service.dispatch(Principal("admin", {"role": "admin"}), "project_manage",
                                     {"action": "archive", "project": KB})
                case.send(**req)
                row = case.rows()[PERSONAL]
                self.assertEqual(text, row["content"])
                self.assertEqual(0.5, row["importance"])
                self.assertEqual("agent", row["layer"])

    def test_10_handoff_prefers_last_actual_turn(self):
        for order in ((1, 0), (0, 1, 2)):
            with isolated() as case:
                stamp = time.time_ns()
                submitted = {}
                for i in order:
                    text = "Hahah 线上异常，已回滚。" if i == 1 else "Hahah 生产环境已部署上线。"
                    req = dict(payload(text, str(i)), turn_at=stamp+i)
                    submitted[i] = case.send(**req)["ids"][0]
                closed = service.dispatch(case.user, "session_end", case.payload)
                context = service.dispatch(case.user, "context", {"project": MEMORY, "limit": 1})
                latest = submitted[max(order)]
                self.assertEqual(latest, closed["source_ids"][0])
                self.assertEqual(latest, context["memories"][0]["id"])
                self.assertEqual(2, len(query("SELECT id FROM memories")))

    def test_11_delayed_delivery_does_not_extend_anchor(self):
        with isolated() as case:
            now = int(time.time())
            case.send(turn_at=(now-23*3600)*10**9,
                      routes=[{"project": MEMORY, "summary": "Hahah 文件记忆的 PDF 预览已升级上线。"}])
            later = now + 2*3600
            db = service.db

            def advanced():
                c = db()
                c.create_function("unixepoch", 0, lambda: later)
                return c

            vector = VECTOR.pack(1.0, *([0.0]*511))
            with (patch.object(service, "db", advanced), patch.object(time, "time_ns", return_value=later*10**9),
                  patch.object(time, "time", return_value=later),
                  patch.object(service.encoder, "embed", side_effect=lambda batch: [vector]*len(batch))):
                case.send(turn_id="later", turn_at=later*10**9, routes=[
                    {"project": PERSONAL, "summary": "PDF 预览已升级上线，缩放已改为 75%。"}])
            self.assertEqual([(PERSONAL,)], query("SELECT project FROM memories WHERE id=2"))

    def test_12_cold_duplicate_is_visible_again(self):
        with isolated() as case:
            now = int(time.time())
            body = case.payload["routes"][0]["summary"]
            service.dispatch(case.user, "write", {"project": MEMORY, "content": body})
            org = jobs.Organizer(service.db, service.BASE, lambda text: "")
            with service.closing(service.db()) as c, c:
                c.execute("UPDATE memories SET created_at=unixepoch()-600*86400,updated_at=unixepoch()-600*86400")
            org.execute("night", now=now-91*86400)
            org.execute("night", now=now)
            self.assertEqual([("cold",)], query("SELECT state FROM org_live"))
            result = case.send()
            visible = service.dispatch(case.user, "list", {"project": MEMORY})["memories"]
            self.assertEqual([body], [r["content"] for r in visible])
            self.assertEqual(result["ids"], [r["id"] for r in visible])
            self.assertEqual(1, len(query("SELECT id FROM memories")))

    def test_13_exclude_peer_and_disputed_sources(self):
        for peer in (True, False):
            with isolated() as case:
                if peer:
                    user = Principal("teammate", {"role": "writer", "projects": [MEMORY]})
                    service.dispatch(user, "write", {"project": MEMORY, "content": case.payload["routes"][0]["summary"]})
                    case.send()
                else:
                    for port in ("8000", "9000"):
                        case.send(**payload(f"Hahah 生产端口：已更新为{port}。", port))
                    jobs.Organizer(service.db, service.BASE, lambda text: "").execute("night")
                    self.assertEqual(2, len(query("SELECT mid FROM org_live WHERE state='disputed'")))
                closed = service.dispatch(case.user, "session_end", case.payload)
                self.assertEqual([], closed.get("source_ids", []))
