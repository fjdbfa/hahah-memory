"""用独立的 SQLite 临时库检查真实服务分发、归档、移动及重试。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory_service as service
from memory_policy import VECTOR
from memory_server.access import Principal
from memory_server.encoder import LocalEncoder
from memory_server.errors import Problem
from memory_server.project_routing import PERSONAL


class RoutingReliabilityTest(unittest.TestCase):
    def test_replay_and_archived_destination(self):
        admin = Principal("admin", {"role": "admin"})
        writer = Principal("writer", {"role": "writer", "projects": ["demo", PERSONAL]})
        with tempfile.TemporaryDirectory() as folder, (
            patch.object(service, "DB", Path(folder) / "fixture.db")
        ), patch.object(service, "encoder", LocalEncoder()):
            service.migrate()
            payload = {"project": "demo", "session_id": "offline-fixture", "turn_id": "initial",
                       "routes": [{"project": "demo", "summary": "已完成合成接口测试并核对预期结果。"}]}
            initial = service.dispatch(writer,"task_complete",payload)
            project_row = service.dispatch(admin,"list",{"project":"demo"})["memories"][0]
            self.assertEqual(initial["ids"], [project_row["id"]])
            self.assertEqual(project_row["layer"],"project")
            service.dispatch(admin,"project_manage",{"action":"archive","project":"demo"})
            second = dict(payload,turn_id="archived",routes=[{"project":"demo","summary":"已完成归档情况下的测试并记录检查结果。"}])
            archived = service.dispatch(writer,"task_complete",second)
            replay = service.dispatch(writer,"task_complete",dict(second,routes=[
                {"project":PERSONAL,"summary":"已完成一轮重试检验。"}
            ]))
            self.assertEqual(archived["ids"],replay["ids"])
            self.assertFalse(replay["saved"])
            private = service.dispatch(admin,"list",{"project":PERSONAL,"layer":"agent"})["memories"]
            self.assertEqual([r["id"] for r in private],archived["ids"])
            self.assertIn("route-archived",private[0]["tags"])
            self.assertEqual(len(service.dispatch(admin,"list",{"project":"demo"})["memories"]),1)
            target = service.dispatch(admin,"project_manage",{"action":"create","name":"移动验证空间"})["project"]
            move = {"id":project_row["id"],"expected_revision":project_row["revision"],"project":target}
            with self.assertRaises(Problem):
                service.dispatch(writer,"memory_move",move)
            moved = service.dispatch(admin,"memory_move",move)["memory"]
            self.assertEqual((moved["project"],moved["layer"],moved["agent"]),(target,"agent","writer"))
            self.assertEqual(moved["content"],project_row["content"])
            self.assertIn("route-manual",moved["tags"])
            with self.assertRaises(Problem) as stale:
                service.dispatch(admin,"memory_move",dict(move,project=PERSONAL))
            self.assertEqual(stale.exception.status,409)

            # 同一隔离样本中检查桌面端多行投递。客户端遇到两个名称先回退个人，
            # 服务端应只识别真正的主题，保留个人行，并复用已确定的重试计划。
            project = "shared-memory"
            kb = "codex-local-kb95598"
            desktop = Principal("writer", {
                "role": "writer", "projects": [project, kb, PERSONAL, target], "desktop_projects": True,
            })
            message = "Hahah Memory 已部署成功，顺带提到 9598 知识库。\n周末已完成个人预算整理。"
            routed = dict(payload, project=project, turn_id="named-topic",
                          semantic_projects=[project, kb, target],
                          routes=[{"project": PERSONAL, "summary": message}])
            result = service.dispatch(desktop, "task_complete", routed)
            self.assertEqual(len(result["ids"]), 2)
            self.assertEqual(service.dispatch(desktop, "task_complete", routed)["ids"], result["ids"])
            shared = service.dispatch(admin, "list", {"project": project})["memories"]
            self.assertEqual(len(shared), 1)
            self.assertIn("route-name", shared[0]["tags"])
            self.assertEqual(shared[0]["content"], message.splitlines()[0])
            personal = service.dispatch(admin, "list", {"project": PERSONAL})["memories"]
            self.assertTrue(any(r["content"] == message.splitlines()[1] and r["layer"] == "agent" for r in personal))
            self.assertFalse(service.dispatch(admin, "list", {"project": kb})["memories"])

            named = dict(routed, turn_id="managed-name", routes=[
                {"project": PERSONAL, "summary": "移动验证空间已完成部署并测试通过。"},
            ])
            saved = service.dispatch(desktop, "task_complete", named)
            row = service.dispatch(admin, "list", {"project": target})["memories"][0]
            self.assertEqual(saved["ids"], [row["id"]])
            self.assertEqual(row["layer"], "agent")
            self.assertIn("route-name", row["tags"])

            # 末行点明主项目，前面的通用部署成果应合入一条。另一个项目和私事各自保存。
            mixed = dict(routed, turn_id="turn-primary", routes=[
                {"project": PERSONAL, "summary": (
                    "V6.7.2 已部署上线并同步 GitHub。\n发布之前，线上源码与数据库已备份。\n周末已完成旅行计划。"
                )},
                {"project": kb, "summary": "9598 知识库已更新网关配置。"},
                {"project": project, "summary": "本轮主项目为 Hahah Memory，已完成归类优化。"},
            ])
            result = service.dispatch(desktop, "task_complete", mixed)
            self.assertEqual(len(result["ids"]), 3)
            retry = service.dispatch(desktop, "task_complete", dict(mixed, routes=list(reversed(mixed["routes"]))))
            self.assertEqual(result["ids"], retry["ids"])
            self.assertFalse(retry["saved"])
            scoped = {}
            for space in (project, kb, PERSONAL):
                rows = service.dispatch(admin, "list", {"project": space})["memories"]
                saved_rows = [r for r in rows if r["id"] in result["ids"]]
                self.assertEqual(len(saved_rows), 1)
                scoped[space] = saved_rows[0]
            main = scoped[project]
            self.assertIn("route-turn", main["tags"])
            self.assertEqual(main["importance"], 0.7)
            self.assertEqual(len(main["content"].splitlines()), 3)
            self.assertIn("线上源码与数据库已备份", main["content"])
            self.assertIn("V6.7.2", main["content"])
            self.assertNotIn("旅行", main["content"])
            self.assertNotIn("9598", main["content"])
            self.assertEqual(scoped[kb]["layer"], "agent")
            self.assertEqual(scoped[PERSONAL]["layer"], "agent")
            self.assertIn("旅行", scoped[PERSONAL]["content"])

            # 同一隔离会话跨夜继续修改同一功能。只替换相似度输入，真实执行分组、索引和幂等事务。
            def report(turn, summary):
                return dict(routed, turn_id=turn, routes=[{"project": PERSONAL, "summary": summary}])

            source = report("preview", "Hahah 文件记忆的 PDF 预览已升级上线。")
            first = service.dispatch(desktop, "task_complete", source)
            with service.closing(service.db()) as c, c:
                c.execute("UPDATE routed_turn_context SET anchored_at=unixepoch()-63503 WHERE mid=?",
                          (first["ids"][0],))
            zoom = report("zoom", "PDF 预览已升级上线，缩放已改为 75%。")
            synthetic = VECTOR.pack(1.0, *([0.0] * 511))
            with patch.object(service.encoder, "embed", side_effect=lambda batch: [synthetic] * len(batch)):
                outcome = service.dispatch(desktop, "task_complete", zoom)
                self.assertEqual(len(outcome["ids"]), 1)
                self.assertFalse(service.dispatch(desktop, "task_complete", source)["saved"])
                self.assertFalse(service.dispatch(desktop, "task_complete", zoom)["saved"])
                with service.closing(service.db()) as c, c:
                    row = c.execute("SELECT * FROM memories WHERE id=?", outcome["ids"]).fetchone()
                    self.assertEqual((row["project"], row["importance"], row["layer"]), (project, 0.70, "agent"))
                    self.assertIn("route-followup", row["tags"])
                    anchor = c.execute("SELECT anchored_at FROM routed_turn_context WHERE mid=?",
                                       outcome["ids"]).fetchone()
                    self.assertLessEqual(anchor[0], c.execute("SELECT unixepoch()-63503").fetchone()[0])
                    c.execute("UPDATE routed_turn_context SET anchored_at=unixepoch()-86401")
                late = report("expired", "PDF 预览已升级上线，回归测试通过。")
                expired = service.dispatch(desktop, "task_complete", late)
                with service.closing(service.db()) as c:
                    row = c.execute("SELECT project,layer FROM memories WHERE id=?", expired["ids"]).fetchone()
                    self.assertEqual(tuple(row), (PERSONAL, "agent"))

            # 表格不写入请求，只给出候选标识。重试时更换提示也不能改变已保存的目标。
            hinted = dict(routed, turn_id="table-topic", turn_project=project, routes=[
                {"project": PERSONAL, "summary": "V6.9 已部署上线。\n匹配逻辑已改为多条件联合判断。"},
            ])
            first = service.dispatch(desktop, "task_complete", hinted)
            retry = service.dispatch(desktop, "task_complete", dict(hinted, turn_project=kb))
            self.assertEqual(first["ids"], retry["ids"])
            self.assertFalse(retry["saved"])
            self.assertEqual(len(first["ids"]), 1)
            record = service.dispatch(admin, "list", {"project": project})["memories"]
            item, = [r for r in record if r["id"] in first["ids"]]
            self.assertEqual(item["content"], hinted["routes"][0]["summary"])
            self.assertEqual(item["importance"], 0.7)
            self.assertIn("route-turn", item["tags"])

            # 客户端即使没有剔除敏感行，服务端也须在保存重试计划和最终摘要前再次过滤。
            usage = "本轮只复用本地模型，不额外消耗 Token。"
            unfiltered = dict(routed, turn_id="usage-check", turn_project=project, routes=[
                {"project": PERSONAL, "summary": usage + "\n已完成 Token 统计，token=synthetic_example。"},
            ])
            result = service.dispatch(desktop, "task_complete", unfiltered)
            self.assertEqual(len(result["ids"]), 1)
            with service.closing(service.db()) as connection:
                saved = connection.execute("SELECT content FROM memories WHERE id=?", result["ids"]).fetchone()
                self.assertEqual(saved["content"], usage)
                self.assertFalse(connection.execute(
                    "SELECT 1 FROM routed_turn_plans WHERE instr(plan, 'synthetic_example') > 0"
                ).fetchone())

            # 两组重归到同一项目，最终每行都保留；超出整轮预算的请求必须整体拒绝。
            details = [f"Hahah 已完成第{i}组检查，" + "新增测试覆盖。" * 5 for i in range(16)]
            long_routes = [
                {"project": project, "summary": "\n".join(details[:8])},
                {"project": PERSONAL, "summary": "\n".join(details[8:])},
            ]
            long_turn = dict(routed, turn_id="wide-summary", routes=long_routes)
            outcome = service.dispatch(desktop, "task_complete", long_turn)
            self.assertEqual(len(outcome["ids"]), 1)
            self.assertFalse(service.dispatch(desktop, "task_complete", long_turn)["saved"])
            with service.closing(service.db()) as connection:
                saved = connection.execute("SELECT content FROM memories WHERE id=?", outcome["ids"]).fetchone()
                self.assertGreater(len(saved["content"]), 640)
                self.assertEqual(saved["content"], "\n".join(details))
            for extra in ("\n第十七行已完成。", "字" * 600):
                invalid = [long_routes[0], dict(long_routes[1], summary=long_routes[1]["summary"] + extra)]
                with self.assertRaises(Problem):
                    service.dispatch(desktop, "task_complete", dict(routed, turn_id="overflow", routes=invalid))

            service.dispatch(admin, "project_manage", {"action": "archive", "project": project})
            ignored = dict(hinted, project=PERSONAL, turn_id="archived-hint", routes=[
                {"project": PERSONAL, "summary": "新版本上线成功，生产库已备份。"},
            ])
            hidden = service.dispatch(desktop, "task_complete", ignored)
            rows = service.dispatch(admin, "list", {"project": PERSONAL})["memories"]
            self.assertTrue(any(r["id"] in hidden["ids"] and r["layer"] == "agent" for r in rows))
            archived = dict(routed, project=PERSONAL, turn_id="named-archive", routes=[
                {"project": PERSONAL, "summary": "Hahah Memory 已完成归档后的入口验证。"},
            ])
            hidden = service.dispatch(desktop, "task_complete", archived)
            row = service.dispatch(admin, "list", {"project": PERSONAL})["memories"][0]
            self.assertEqual(hidden["ids"], [row["id"]])
            self.assertEqual(row["layer"], "agent")
