"""回归 V5.4.14 交叉审查，复用已有隔离夹具与 Windows 队列。"""
import hashlib
import io
import json
import os
import sys
import time
import unittest
from contextlib import contextmanager, redirect_stdout
from unittest.mock import patch
import attachment_inbox as inbox
from memory_server import file_store, files, storage
from memory_server.errors import Problem
import test_file_reliability as file_fixture
from test_files import upload
import test_summary_outbox as queue_fixture
from test_summary_outbox import outbox
from memory_policy import VECTOR

import test_routing_reliability as routing_fixture
from test_routing_reliability import (
    KB, MEMORY, OFFLINE, PERSONAL, Principal, memory_client, service,
)
from memory_server.assessment import assess


@contextmanager
def isolated():
    test = routing_fixture.RoutedTurnTest()
    try:
        test.setUp()
        yield test
    finally:
        test.doCleanups()


def payload(message, turn="first", managed=None, extra=0):
    config = {
        "projects": {str(service.BASE): MEMORY, str(service.BASE / "knowledge"): KB},
        "routing_aliases": {MEMORY: ["Hahah"], KB: ["9598 知识库"]},
        "route_by_content": True, "default_private_project": PERSONAL, "semantic_project_routing": True,
    }
    for i in range(extra):
        config["projects"][str(service.BASE / f"folder{i}")] = f"codex-local-demo-{i:02d}"
    if managed:
        config["projects"][str(service.BASE / "other")] = managed
    event = dict(OFFLINE, hook_event_name="Stop", cwd=str(service.BASE),
                 last_assistant_message=message, turn_id=turn)
    sent = []
    memory_client.handle(event, config, lambda cfg, op, data: sent.append(data) or {"ok": True})
    return sent[0]


def saved(test, title, req, managed=None):
    result = test.send(**req)
    with service.closing(service.db()) as db:
        for mid in result["ids"]:
            project, layer, score, text = db.execute(
                "SELECT project,layer,importance,content FROM memories WHERE id=?", (mid,)
            ).fetchone()
            events = db.execute("SELECT count(*) FROM hook_event WHERE mid=?", (mid,)).fetchone()[0]
            if title in ("archive", "inline", "separate", "readonly"):
                print(title, "events", events, project)
            print(title, "星河" if project == managed else project, layer, score, repr(text))


def desktop_case(kind, msg):
    with isolated() as t:
        registry = service.BASE / "mock-registry.json"
        record = {"name": "星河平台", "rootPaths": [str(service.BASE)]}
        registry.write_text(json.dumps({"local-projects": {"synthetic": record}}), encoding="utf-8")
        cfg = {
            "projects": {}, "desktop_registry": str(registry), "discover_desktop_projects": True,
            "route_by_content": True, "default_private_project": PERSONAL, "semantic_project_routing": True,
        }
        event = dict(OFFLINE, hook_event_name="Stop", cwd=str(service.BASE), last_assistant_message=msg)
        sent = []
        memory_client.handle(event, cfg, lambda cfg, op, data: sent.append(data) or {"ok": True})
        t.send(**sent[0])
        admin = Principal("admin", {"role": "admin"})
        row, = service.dispatch(admin, "projects", {})["projects"]
        with service.closing(service.db()) as db:
            names = [tuple(r) for r in db.execute("SELECT owner,label FROM desktop_project_names")]
        print(kind, "same_project", row["project"] == sent[0]["project"], "registry", names,
              "display_name", row.get("display_name"))


def probe():
    with isolated() as t:
        msg = "本轮主项目为 9598 知识库，已完成升级。\n线上数据库已备份。\nHahah 已完成文档校验。"
        saved(t, "readonly", payload(msg))
    with isolated() as t:
        admin = Principal("admin", {"role": "admin"})
        project = service.dispatch(admin, "project_manage", {"action": "create", "name": "星河平台"})["project"]
        t.user = Principal("writer", {"role": "writer", "desktop_projects": True, "projects": [MEMORY, project]})
        msg = "本轮主项目为 Hahah，已完成升级。\n星河平台已上线。"
        saved(t, "active", payload(msg, "active", project), project)
        service.dispatch(admin, "project_manage", {"action": "archive", "project": project})
        saved(t, "archive", payload(msg, "archive", project), project)
    with isolated() as t:
        msg = "Hahah 服务已上线。\n异常已回滚。\nHahah 服务已上线。"
        print("input", assess(msg, ["auto-task"], "project")["importance"], repr(msg))
        saved(t, "chronology", payload(msg))
    with isolated() as t:
        msg = "项目|预期结果|实际结果\n---|---|---\nHahah|已部署上线|等待审批"
        saved(t, "expected", payload(msg))
    with isolated() as t:
        msg = "Hahah 已讨论是否统一采用新方案，仍待确认。"
        saved(t, "decision", payload(msg))
    with isolated() as t:
        for label, table in (
            ("fragment", "归属|主项目为 Hahah"),
            ("table2", "验收项|结果\n---|---\n归属|主项目为 Hahah"),
        ):
            req = payload("新版本已部署。\n" + table, label)
            print(label, "hint", req.get("turn_project"))
            saved(t, label, req)
    with isolated() as t:
        for label, msg in (
            ("inline", "Hahah 已完成版本升级。以上内容请勿共享。"),
            ("separate", "Hahah 已完成版本升级。\n以上内容请勿共享。"),
        ):
            print(label, "input", assess(msg, ["auto-task"], "project")["layer"], repr(msg))
            saved(t, label, payload(msg, label))
    with isolated() as t:
        for size in (64, 65):
            req = payload("Hahah 已完成部署。", str(size), extra=size - 2)
            print(size, "proposed", req["routes"][0]["project"], "candidate", MEMORY in req["semantic_projects"])
            saved(t, str(size), req)


def query(statement):
    with service.closing(service.db()) as db:
        return [tuple(row) for row in db.execute(statement)]

def writable():
    return Principal('writer', {'role':'writer','projects':[MEMORY,KB,PERSONAL],'desktop_projects':True})

kb = {'project':KB, 'summary':'9598 知识库已更新网关配置。'}
personal = {'project':PERSONAL, 'summary':'周末已完成旅行计划。'}

def revoke(case):
    # First project commits, then a synthetic I/O error interrupts the second write.
    user = case.user
    case.user = writable()
    routes = [kb, *case.payload['routes']]
    original = service.write_outcome
    def fail_second(c, user, project, *args, **kwargs):
        if project == MEMORY:
            raise OSError('offline fixture')
        return original(c, user, project, *args, **kwargs)
    try:
        with patch.object(service, 'write_outcome', fail_second):
            case.send(routes=routes)
    except OSError:
        print('revoke first=', list(case.rows()))
    case.user = user
    try:
        print('revoke retry=', case.send(routes=routes))
    except Problem as exc:
        print('revoke retry=', exc.status, str(exc), 'saved=', list(case.rows()))

def skipped(case):
    case.user = Principal('writer', {'role':'writer','projects':[MEMORY,KB],'readonly_projects':[KB]})
    routes = [*case.payload['routes'], kb]
    print('skipped first=', case.send(routes=routes))
    print('skipped retry=', case.send(routes=routes))

def late(case, delay):
    queue = queued(case)
    config = dict(queue.config, projects={str(queue.base):MEMORY}, routing_aliases={MEMORY:['Hahah']},
                  route_by_content=True, semantic_project_routing=True, default_private_project=PERSONAL)
    event = dict(OFFLINE, cwd=str(queue.base), turn_id='late',
                 last_assistant_message='Hahah 已完成数据库备份。')
    def send(cfg, op, payload, **kwargs):
        return service.dispatch(case.user, op, payload)
    with patch.object(outbox, 'kick'):
        for name in ('SessionStart','Stop','SessionEnd'):
            memory_client.handle(dict(event, hook_event_name=name), config, send)
            if name == 'Stop' and not delay:
                outbox.drain_jobs(queue.directory,config,send)
    sql = 'SELECT closed,dirty FROM hook_session'
    closed = query(sql)
    outbox.drain_jobs(queue.directory,config,send)
    # The ordinary recent list stops at 80. Only a valid handoff can now retrieve #1.
    for i in range(80):
        service.dispatch(case.user, 'write', {'project':MEMORY, 'content':f'普通合成记录第{i}条。','importance':0.1})
    result = service.dispatch(case.user, 'context', {'project':MEMORY,'layer':'project','limit':6})
    print('late=', delay, 'after_end=', closed, 'after_drain=',query(sql),
          'saved=',query('SELECT id,layer FROM memories WHERE id=1'),
          'context_includes_1=', 1 in [r['id'] for r in result['memories']])

def queued(case):
    queue = queue_fixture.SummaryQueueTest()
    queue.setUp()
    case.addCleanup(queue.doCleanups)
    return queue

def history(case, delay):
    queue = queued(case)
    a = dict(case.payload, turn_id='A', routes=[{'project':MEMORY,'summary':'Hahah 文件记忆的 PDF 预览已升级上线。'}])
    b = dict(case.payload, turn_id='B', routes=[personal])
    c = dict(case.payload, turn_id='C', routes=[{'project':PERSONAL,'summary':'PDF 预览已升级上线，缩放已改为 75%。'}])
    calls = []
    def send(cfg, op, payload, **kwargs):
        calls.append(payload['turn_id'])
        if len(calls) == 1:
            outbox.submit(cfg,b)
        if delay and len(calls) <= 3:
            raise OSError('offline fixture')
        return service.dispatch(case.user, op, payload)
    a['turn_at'] = time.time_ns()
    b['turn_at'] = a['turn_at'] + 1
    c['turn_at'] = a['turn_at'] + 2
    outbox.submit(queue.config,a)
    outbox.drain_jobs(queue.directory,queue.config,send)
    outbox.drain_jobs(queue.directory,queue.config,send)
    outbox.submit(queue.config,c)
    vector = VECTOR.pack(1.0, *([0.0]*511))
    with patch.object(service.encoder,'embed',side_effect=lambda batch:[vector]*len(batch)):
        outbox.drain_jobs(queue.directory,queue.config,send)
    print('history calls=', ''.join(calls), 'turn C=', query("SELECT project,tags FROM memories WHERE content LIKE '%75%'"))

def reconfig(case):
    queue = queued(case)
    path = queue.base / 'client.local.json'
    path.write_text(json.dumps(queue.config))
    outbox.submit(queue.config,queue.payload)
    current = dict(queue.config, routing_aliases={'demo':['合成演示']})
    b = dict(queue.payload, turn_id='b')
    calls = []
    def send(cfg, op, payload, **kwargs):
        calls.append(payload['turn_id'])
        if len(calls)==1:
            path.write_text(json.dumps(current))
            outbox.submit(current,b)
            outbox.main()
        return {'ok': True}
    with patch.object(memory_client,'request',send):
        outbox.main()
        outbox.submit(current,b)
        outbox.main()
    failed = [json.loads(outbox.protect(path.read_bytes(), True))['payload']['turn_id'] for path in queue.directory.glob('*.failed')]
    print('reconfig calls=',calls,'failed=',failed)

def archive(case):
    case.user = writable()
    service.dispatch(case.user,'write',{'project':KB,'content':'9598 知识库现有记录。'})
    routes = [kb, personal]
    with patch.object(service,'write_outcome', side_effect=OSError('offline fixture')):
        try:
            case.send(routes=routes)
        except OSError:
            pass
    admin = Principal('admin', {'role':'admin'})
    service.dispatch(admin,'project_manage',{'action':'archive','project':KB})
    print('archive retry=',case.send(routes=routes),'rows=',query("SELECT project,layer,content FROM memories WHERE id>1 ORDER BY id"))

def missing(f):
    row = f.submit(f.item)["file"]
    f.share(f.writer, row)
    original = file_store.path_for(f.base, row["sha256"])
    original.unlink()
    with patch.object(inbox.time, "sleep"):
        ok = inbox.deliver(f.item, f.submit)
    request = dict(file_id=row["file_id"], include_original=True)
    try:
        files.read(f.c, f.writer, request, f.base)
        status = 200
    except Problem as e:
        status = e.status
    try:
        storage.backup(f.base, f.db)
        backup = "ok"
    except FileNotFoundError:
        backup = "FileNotFoundError"
    print(f"missing: delivered={ok} download={status} backup={backup}")


def damaged(f):
    row = f.submit(f.item)["file"]
    sha = row["sha256"]
    original = file_store.path_for(f.base, sha)
    raw = original.read_bytes()
    # 等长损坏后重新落盘修复，避免通过硬链接同时修复备份。
    original.write_bytes(b"x" * len(raw))
    try:
        storage.backup(f.base, f.db)
    except (OSError, Problem):
        pass
    paths = list((f.base / "backups").glob("*.db"))
    if paths:
        saved = paths[0].with_suffix(".objects") / sha
        print(f"damaged: published=True sha256_ok={hashlib.sha256(saved.read_bytes()).hexdigest() == sha}")
    original.unlink()
    original.write_bytes(raw)
    storage.backup(f.base, f.db)
    snapshot, = (f.base / "backups").glob("*.db")
    saved = snapshot.with_suffix(".objects") / sha
    print(f"repaired: live_ok={file_store.original(f.base, sha) == raw} backup_ok={saved.read_bytes() == raw}")


def inbox_config(f):
    config = dict(capture_attachments=True, attachment_scopes={"demo": {"inbox": str(f.base)}},
                  key_env="TEST_ONLY", endpoint="https://fixture.invalid/memory")
    (f.base / "client.local.json").write_text(json.dumps(config), encoding="utf8")
    return config


def author(f):
    # 与 test_summary_outbox 一样使用测试变量和本地 HTTPS 桩，无实际网络传输。
    config = inbox_config(f)
    event = dict(turn_id="sample", memory_attachments=[upload("plan.md", "合成数据")])
    b = Principal("bob", {"role": "writer", "projects": ["demo"]})
    users = {"Bearer fixture-author-a": f.writer, "Bearer fixture-author-b": b}
    saved = []
    with (patch.dict(os.environ, TEST_ONLY="fixture-author-a"), patch.object(inbox, "BASE", f.base),
          patch.object(sys, "path", sys.path.copy()), patch.object(inbox.time, "sleep"),
          patch.object(memory_client.http.client, "HTTPSConnection") as mock):
        with patch.object(inbox.subprocess, "Popen"):
            inbox.schedule(event, config, "demo")
        os.environ["TEST_ONLY"] = "fixture-author-b"
        conn = mock.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 200

        def local_post(method, url, payload, headers):
            result = f.submit(json.loads(payload), users[headers["Authorization"]])
            saved.append(result["file"]["owner"])
            response.read.return_value = json.dumps(result).encode()

        conn.request.side_effect = local_post
        inbox.drain()
    done = len(list((f.base / "pending-files").glob("*.done")))
    print(f"author: queued_as=alice saved_as={saved} done={done}")


def project_visibility(f):
    # 导入服务前隔离配置，再复用现有临时库样本。
    with patch.dict(os.environ, HAHAH_DATA_DIR=str(f.base)):
        from test_routing_reliability import RoutedTurnTest, service
    t = routing_fixture.RoutedTurnTest()
    t.setUp()
    try:
        auto = "codex-local-" + "a" * 24
        label = "离线星图"
        t.send(project=auto, semantic_projects=[auto, "codex-local-personal"], routes=[
            {"project":auto, "display_name":label, "summary":"离线星图已完成整体验收，所有检查全部通过。"}])
        admin = Principal("admin", {"role":"admin"})
        project, = service.dispatch(admin, "projects", {})["projects"]
        with service.closing(service.db()) as c:
            stored = c.execute("SELECT label FROM desktop_project_names WHERE owner=?", (t.user.name,)).fetchone()[0]
        print(f"label: owner={t.user.name} stored={stored} admin={project['display_name']}")

        def counts(user):
            total = service.dispatch(user, "stats", {})["total"]
            projects = service.dispatch(user, "projects", {})["projects"]
            try:
                listed = len(service.dispatch(user, "list", {"project": auto})["memories"])
            except Problem as e:
                listed = f"http-{e.status}"
            return f"list={listed} stats={total} projects={len(projects)}"
        print(f"desktop: {counts(t.user)}")
        service.dispatch(t.user, "write", dict(project=auto, layer="agent", content="已完成私有项目验收。"))
        revoked = Principal(t.user.name, {"role": "writer", "projects": ["demo"]})
        print(f"revoked: {counts(revoked)}")
    finally:
        t.doCleanups()


def version_order(f):
    # 确认选项临时打开、恢复再打开，两个配置均有机会重投同一来源的文件。
    from test_attachment_inbox import header
    first = inbox_config(f)
    second = dict(first, confirm_attachment_paths=True)
    path = f.base / "demo.txt"
    jobs = f.base / "pending-files"
    sent = []

    def send(config, op, payload, **kwargs):
        result = f.submit(payload)
        sent.append(result["file"]["summary"])
        return result

    with (patch.dict(os.environ, TEST_ONLY="fixture-author-a"), patch.object(inbox, "BASE", f.base),
          patch.object(sys, "path", sys.path.copy()), patch.object(inbox.time, "sleep"),
          patch.object(memory_client, "request", side_effect=send)):
        with patch.object(inbox.subprocess, "Popen"):
            for version, cfg in [("old", first), ("new", second)]:
                path.write_text(version, encoding="utf8")
                inbox.schedule(dict(turn_id=version, prompt=header(path)), cfg, "demo")
                if version == "old":
                    job, = jobs.glob("*.job")
                    os.utime(job, (time.time() - 5,) * 2)
        for cfg in (second, first, second):
            (f.base / "client.local.json").write_text(json.dumps(cfg), encoding="utf8")
            inbox.drain()
    current, = files.listing(f.c, f.writer, {})["files"]
    print(f"order: sent={sent} latest={current['summary']} pending={len(list(jobs.glob('*.job')))}")


class SummaryRegressions(unittest.TestCase):
    def test_01_private_note(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn('separate events 0', output.getvalue())
        self.assertNotIn('separate shared-memory project', output.getvalue())

    def test_03_archived_named_project(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn("codex-local-personal agent 0.7 '星河平台已上线。'", output.getvalue())
        self.assertNotIn('archive shared-memory project 0.7', output.getvalue())

    def test_04_readonly_main(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn("codex-local-personal agent 0.5 '本轮主项目为 9598 知识库，已完成升级。\\n线上数据库已备份。'", output.getvalue())
        self.assertNotIn("project 0.5 '线上数据库已备份。", output.getvalue())

    def test_14_chronology(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn("chronology shared-memory project 0.7 'Hahah 服务已上线。\\n异常已回滚。\\nHahah 服务已上线。'", output.getvalue())

    def test_15_expected_milestone(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn('expected shared-memory project 0.5', output.getvalue())

    def test_16_pending_decision(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn('decision shared-memory project 0.5', output.getvalue())

    def test_17_valid_table_hint(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn('table2 hint shared-memory', output.getvalue())

    def test_18_active_project_cap(self):
        output = io.StringIO()
        with redirect_stdout(output):
            probe()
        self.assertIn('65 shared-memory project', output.getvalue())

    def test_20_project_name(self):
        output = io.StringIO()
        with redirect_stdout(output):
            desktop_case("named", "星河平台已上线。")
            desktop_case("hinted", "## 星河平台\n新版本已部署。")
        self.assertIn('display_name 星河平台', output.getvalue())
        self.assertNotIn('display_name None', output.getvalue())

class DeliveryRegressions(unittest.TestCase):
    def test_08_retry_permission(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = routing_fixture.RoutedTurnTest()
            self.addCleanup(case.doCleanups)
            case.setUp()
            revoke(case)
        self.assertIn("revoke retry= {'ok': True", output.getvalue())
        self.assertNotIn('403', output.getvalue())

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_09_reload_queue_config(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = routing_fixture.RoutedTurnTest()
            self.addCleanup(case.doCleanups)
            case.setUp()
            reconfig(case)
        self.assertIn("reconfig calls= ['a', 'b'] failed= []", output.getvalue())

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_10_late_handoff(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = routing_fixture.RoutedTurnTest()
            self.addCleanup(case.doCleanups)
            case.setUp()
            late(case, True)
        self.assertIn("after_drain= [(1, 0)] saved= [(1, 'project')] context_includes_1= True", output.getvalue())

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_11_out_of_order_context(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = routing_fixture.RoutedTurnTest()
            self.addCleanup(case.doCleanups)
            case.setUp()
            history(case, True)
        self.assertIn("turn C= [('codex-local-personal', 'auto-task,route-personal')]", output.getvalue())

    def test_12_archived_retry_merge(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = routing_fixture.RoutedTurnTest()
            self.addCleanup(case.doCleanups)
            case.setUp()
            archive(case)
        self.assertIn("'ids': [2]", output.getvalue())
        self.assertNotIn("'ids': [2, 3]", output.getvalue())

    def test_13_skipped_count(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = routing_fixture.RoutedTurnTest()
            self.addCleanup(case.doCleanups)
            case.setUp()
            skipped(case)
        self.assertIn("skipped retry= {'ok': True, 'saved': False, 'skipped': 1", output.getvalue())

class FileRegressions(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_02_author_binding(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = file_fixture.FileReliabilityTests()
            self.addCleanup(case.doCleanups)
            case.setUp()
            author(case)
        self.assertIn('saved_as=[] done=0', output.getvalue())

    def test_05_repair_missing(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = file_fixture.FileReliabilityTests()
            self.addCleanup(case.doCleanups)
            case.setUp()
            missing(case)
        self.assertIn('delivered=True download=200 backup=ok', output.getvalue())

    def test_06_validate_snapshot(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = file_fixture.FileReliabilityTests()
            self.addCleanup(case.doCleanups)
            case.setUp()
            damaged(case)
        self.assertIn('repaired: live_ok=True backup_ok=True', output.getvalue())
        self.assertNotIn('published=True sha256_ok=False', output.getvalue())

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_07_order_across_configs(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = file_fixture.FileReliabilityTests()
            self.addCleanup(case.doCleanups)
            case.setUp()
            version_order(case)
        self.assertIn("sent=['old', 'new'] latest=new pending=0", output.getvalue())

    def test_19_authorized_stats(self):
        output = io.StringIO()
        with redirect_stdout(output):
            case = file_fixture.FileReliabilityTests()
            self.addCleanup(case.doCleanups)
            case.setUp()
            project_visibility(case)
        self.assertIn('desktop: list=1 stats=1 projects=1', output.getvalue())
        self.assertNotIn('revoked: list=http-403 stats=1', output.getvalue())
