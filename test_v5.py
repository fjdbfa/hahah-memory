"""Run only on an isolated copy. No persistent test records or live credentials."""

import concurrent.futures
import json
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import memory_service as m
import stage
import test_files


def seed():
    """仅用合成记忆验证迁移和大于 64 KiB 的往返导入。"""
    with m.closing(m.db()) as c, c:
        m.create_base(c)
        for i in range(98):
            project = "demo" if i < 10 else ""
            layer = "public" if 10 <= i < 28 else "agent"
            c.execute(
                """INSERT INTO memories(agent,content,created_at,updated_at,layer,project,deleted)
                         VALUES (?,?,unixepoch(),unixepoch(),?,?,?)""",
                (
                    "writer-a" if i < 7 else "writer-b",
                    f"{project} 样本 {i} " + "花园规划与土壤检测资料" * 12,
                    layer,
                    project,
                    int(i >= 92),
                ),
            )


def verify(c):
    c.execute("ATTACH DATABASE ? AS original", ("file:" + str(src) + "?mode=ro&immutable=1",))
    assert c.execute("pragma main.integrity_check").fetchone()[0] == "ok"
    for table in ("memories", "memory_versions"):
        cols = [x[1] for x in c.execute("pragma original.table_info(" + table + ")") if x[1] != "layer"]
        names = ",".join(cols)
        for a, b in (("original", "main"), ("main", "original")):
            assert not c.execute(
                f"select {names} from {a}.{table} except select {names} from {b}.{table}"
            ).fetchall()
    assert not c.execute("""select 1 from main.memories m join original.memories o using(id)
        where m.layer<>case when o.layer='agent' and o.project<>'' then 'project' else o.layer end""").fetchone()
    assert c.execute("select count(*) from memories where deleted=1").fetchone()[0] == 6
    print("PASS migrated all 98 including 6 deleted; IDs/authors/timestamps/metadata matched", flush=True)


with tempfile.TemporaryDirectory(dir=m.BASE) as tmp:
    m.BASE = Path(tmp)
    m.DB = m.BASE / "memory.db"
    src = m.BASE / "fixture.db"
    m.DB = src
    seed()
    m.DB = m.BASE / "memory.db"
    shutil.copyfile(src, m.DB)
    m.PROJECT_ALIASES = {"demo-alias": "demo"}
    (m.BASE / "models").symlink_to(stage.base / "models", target_is_directory=True)
    stage.configure(m.BASE)
    shutil.copyfile(stage.base / "admin.html", m.BASE / "admin.html")
    m.init()
    m.migrate()
    with m.closing(m.db()) as c:
        verify(c)
    m.backup()
    with sqlite3.connect(
        "file:" + str(next((m.BASE / "backups").glob("*.db"))) + "?immutable=1", uri=True
    ) as bk:
        assert bk.execute("pragma integrity_check").fetchone()[0] == "ok"
    s = m.ThreadingHTTPServer(("127.0.0.1", 0), m.Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    keys = {p.name: p.read_text() for p in (m.BASE / "keys").iterdir()}

    def req(path, body=None, who="admin", status=200):
        h = {"Authorization": "Bearer " + keys.get(who, "invalid"), "Content-Type": "application/json"}
        url = "http://127.0.0.1:" + str(s.server_port) + "/memory/" + path
        r = urllib.request.Request(
            url, headers=h, data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        )
        try:
            with urllib.request.urlopen(r, timeout=120) as response:
                code = response.status
                data = response.read()
        except urllib.error.HTTPError as err:
            code = err.code
            data = err.read()
        assert code == status, (path, code, status, data[:100] if code >= 400 else "")
        if path == "admin" or path.startswith("backup?"):
            return data
        return json.loads(data)

    def rpc(method, params=None, who="writer-a"):
        if params is None:
            params = {}
        return req("mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, who)["result"]

    def tool(name, who="writer-a", status=200, **d):
        rsp = rpc("tools/call", {"name": "memory_" + name, "arguments": d}, who)
        out = json.loads(rsp["content"][0]["text"])
        assert out.get("status", 200) == status, (name, out.get("error"), out.get("status"))
        return out

    assert req("stats")["total"] == 92
    req("stats", who="invalid", status=401)
    assert b"V5" in req("admin", who="invalid")
    assert rpc("initialize")["serverInfo"]["version"] == "5.5.0"
    assert len(rpc("tools/list")["tools"]) == 23
    assert len(rpc("tools/list", who="legacy")["tools"]) == 10
    # 实际回环 HTTP 长轮询，仅使用此脚本临时身份和合成记录。
    req("live", who="writer-a", status=403)
    req("live", who="invalid", status=401)
    req("live", {}, status=405)
    assert "live" not in req("stats", who="legacy")
    initial = req("stats")["live"]
    assert set(initial) == {"memory", "files"}

    test_files.integration(tool, req)
    assert req("stats")["live"]["files"] != initial["files"]
    for p in ("analytics", "graph", "trash", "consolidation-report", "projects"):
        assert req(p)["ok"]
        if p not in ("projects",):
            req(p, who="writer-a", status=403)
    assert req("backup?name=" + req("analytics")["backups"][0]["name"]).startswith(b"SQLite")
    print("PASS admin API, daily backup, auth, MCP initialize/list", flush=True)
    snap = req("export")
    assert len(json.dumps(snap, ensure_ascii=False).encode()) > 65536
    assert req("import", dict(snap, dry_run=True))["skipped"] == 98
    assert req("import", snap)["added"] == 0
    req("import", snap, who="writer-b", status=403)
    assert len(tool("list", agent="writer-a", project="demo")["memories"]) == 10
    assert len(tool("list", "writer-b", project="demo")["memories"]) == 10
    assert len(tool("list", "legacy", project="demo")["memories"]) == 10
    assert len(tool("list", "legacy", limit=100)["memories"]) == 18
    assert tool("search", q="zz_qx_84913_test", project="demo")["count"] == 0
    a = tool("search", q="demo", project="demo")["memories"]
    b = tool("search", q="demo", project="demo-alias")["memories"]
    assert [(x["id"], x["score"]) for x in a] == [(x["id"], x["score"]) for x in b] and len(a) >= 8
    print("PASS project 7+3, alias, random noise, hits", len(a), flush=True)
    tool("write", "legacy", 403, content="拒绝写入")
    tool("write", status=403, content="test", agent="writer-b")
    tool("write", status=403, content="test", layer="public")
    tool("list", status=403, project="private-demo")
    private = tool("write", content="PRIVATE-543210")["memory"]
    sid = tool("write", content="session543210", layer="session", session_id="session_01")["memory"]
    assert sid["expires_at"] > time.time()
    assert not tool("list", layer="session", session_id="bad")["memories"]
    assert not tool("list", "writer-b", layer="session", session_id="session_01")["memories"]
    assert tool("list", layer="session", session_id="session_01")["memories"][0]["id"] == sid["id"]
    assert not any(x["id"] == private["id"] for x in tool("list", "writer-b", limit=100)["memories"])
    hand = tool("handoff", project="demo", content="交接事项543210")["memory"]
    assert hand["id"] in {x["id"] for x in tool("context", "writer-b", project="demo")["memories"]}
    assert tool("write", "writer-b", content=hand["content"], project="demo")["duplicate"]
    assert tool("write", content=hand["content"], project="docs")["memory"]["id"] != hand["id"]
    tool("delete", "writer-b", 404, id=hand["id"])
    tool("history", "writer-b", 404, id=hand["id"])
    tool("update", "writer-b", 404, id=hand["id"], expected_revision=hand["revision"], content="changed")
    tool("related", project="demo", id=hand["id"])
    updated = tool("update", id=hand["id"], expected_revision=hand["revision"], importance=0.9)["memory"]
    tool("update", status=409, id=hand["id"], expected_revision=hand["revision"], content="changed")
    assert tool("history", id=hand["id"])["versions"][0]["project"] == "demo"
    tool("supersede", status=409, old_id=hand["id"], new_id=private["id"])
    nxt = tool("handoff", "writer-b", project="demo", content="新的交接进度543210")["memory"]
    tool("supersede", old_id=hand["id"], new_id=nxt["id"])
    assert not any(x["id"] == hand["id"] for x in tool("list", project="demo")["memories"])
    tool("delete", id=private["id"])
    req("restore", {"id": private["id"]})
    print(
        "PASS anti-impersonation, privacy, handoff, sessions, duplicate, conflict, versions, replace, trash",
        flush=True,
    )
    long = "日常记录与工作内容。" * 410 + "海岸线生态环境保护计划"
    lid = tool("write", content=long)["memory"]["id"]
    assert any(x["id"] == lid for x in tool("search", q="海岸线生态环境保护计划")["memories"])
    with m.closing(m.db()) as c:
        assert c.execute("select count(*) from chunks where mid=?", (lid,)).fetchone()[0] > 10
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        ids = list(
            pool.map(
                lambda _: tool("write", content="并发写入123456", project="demo")["memory"]["id"], range(5)
            )
        )
    assert len(set(ids)) == 1
    print("PASS long text + concurrent dedup", flush=True)
    snap = req("export")
    broken = dict(snap, memories=snap["memories"] + [{"content": "", "id": 9999}])
    req("import", broken, status=400)
    assert req("export")["memories"] == snap["memories"]
    m.DB = m.BASE / "restore.db"
    shutil.copyfile(src, m.DB)
    m.migrate()
    with m.closing(m.db()) as c, c:
        for table in ("memories", "memory_versions", "memory_fts", "vec_mem"):
            c.execute("DELETE FROM " + table)
    resp = req("import", snap)
    restored = req("export")
    for field in ("memories", "versions"):
        assert restored[field] == snap[field], (field, len(restored[field]), len(snap[field]))
    print("PASS full JSON round trip including versions and tombstones", resp, flush=True)
    # 暂时关闭向量服务，验证新写入可通过关键词找到，恢复后补齐向量。
    m.encoder.ready.clear()
    delayed = tool(
        "file_upload", project="demo", **test_files.upload("offline.md", "模型恢复后索引会自动补齐")
    )["file"]
    assert not delayed["indexed"] and tool("file_search", q="自动补齐", project="demo")["total"] == 1
    fallback = tool("write", content="降级检索测试-portal", project="demo")["memory"]
    keyword = tool("search", q="降级检索测试", project="demo")
    assert not keyword["vector_ready"] and keyword["memories"][0]["id"] == fallback["id"]
    m.encoder.ready.set()
    m.backfill()
    assert tool("file_read", file_id=delayed["file_id"])["file"]["indexed"]
    tool("file_delete", file_id=delayed["file_id"], expected_revision=delayed["revision"])
    assert req("stats")["vectors"] == req("stats")["total"]
    req("organization", who="writer-a", status=403)
    req("organization-cold", who="writer-a", status=403)
    assert req("organization-cold")["memories"] == []
    req("organization-run", {}, who="writer-b", status=403)
    batch = req("organization-run", {})["batch"]
    assert req("organization")["batch"] == batch
    assert tool("context", project="demo")["project_summary"]
    req("organization-undo", {"batch": batch})
    assert not req("organization")["policy"]["enabled"]
    print("PASS model fallback, reindex, admin API, project summary and undo", flush=True)
    # 下列标识仅属于隔离测试中的合成宿主事件，测试服务只监听临时回环端口。
    from unittest.mock import patch

    import memory_hooks as hooks

    project = "demo"
    session = {"session_id": "fixture-main", "project": project}
    other = dict(session, session_id="fixture-other")
    start = tool("session_start", **session)
    assert start["refreshed"] and all(x["layer"] == "project" for x in start["memories"])
    assert not tool("session_poll", **session)["refreshed"]
    tool("session_start", "legacy", 403, **session)
    tool("session_start", status=403, **dict(session, project="unauthorized"))
    tool("session_start", status=400, project=project, session_id="")
    tool("task_complete", status=400, **other, turn_id="fixture-missing", summary="已经完成项目部署")
    tool("session_start", "writer-b", **other)
    assert not tool(
        "task_complete", **session, turn_id="fixture-filter", summary="已更新密码 secret=unsafe"
    )["saved"]
    marker = req("stats")["live"]
    task = dict(session, turn_id="fixture-turn", summary="已完成站内变更验证。\n下一步补充项目测试。")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: tool("task_complete", **task), range(4)))
    assert sum(r["saved"] for r in results) == 1
    assert req("stats")["live"]["memory"] != marker["memory"]
    mid = next(r["id"] for r in results if r["saved"])
    cursor = start["cursor"]
    tool("write", project=project, layer="agent", content="仅作者本人可见的通知测试")
    tool("write", project=project, layer="session", content="临时内容不共享", session_id="fixture-main")
    events = tool("changes", "writer-b", project=project, cursor=cursor)
    assert len(events["changes"]) == 1 and events["changes"][0]["mid"] == mid
    assert set(events["changes"][0]) == {"seq", "project", "mid", "kind", "created"}
    assert tool("changes", "legacy", project=project, cursor=cursor) == events
    assert tool("list", "writer-b", project=project)["notifications"][0]["mid"] == mid
    tool("changes", project="unauthorized", status=403)
    poll = tool("session_poll", "writer-b", **other)
    assert poll["refreshed"] and any(x["id"] == mid for x in poll["memories"])
    assert not tool("session_poll", "writer-b", **other)["refreshed"]
    assert not tool("session_end", "writer-b", **other)["saved"]
    marker = req("stats")["live"]
    closed = tool("session_end", **session)
    assert not closed["saved"] and closed["source_ids"] == [mid]
    assert req("stats")["live"]["memory"] == marker["memory"]
    assert not tool("session_end", **session)["saved"]
    assert not tool("list", "writer-b", project=project, tag="auto-session")["memories"]
    assert sum(x["id"] == mid for x in tool("context", "writer-b", project=project)["memories"]) == 1
    print(
        "PASS scoped hooks, filtered summaries, concurrent retries, cross-agent MCP and handoff", flush=True
    )

    tool("session_start", **other)
    removed = tool("task_complete", **other, turn_id="fixture-remove", summary="已完成待撤回的临时验证")
    tool("delete", id=removed["id"])
    assert not tool("session_end", **other)["saved"]
    assert tool("changes", project=project, cursor=events["cursor"])["changes"][-1]["kind"] == "deleted"
    tool("session_start", **other)
    tool("task_complete", **other, turn_id="fixture-idle", summary="已完成空闲交接测试")
    with m.closing(m.db()) as c:
        with c:
            c.execute("UPDATE hook_session SET touched=0 WHERE closed=0")
        hooks.sweep(c, m.close_idle, {})
        assert hooks.status(c, {})["open"] == 0
    assert any("空闲交接" in x["content"] for x in tool("context", project=project)["memories"])
    assert not tool("list", project=project, tag="auto-session")["memories"]
    tool("session_start", **session)
    with m.closing(m.db()) as c:
        before = hooks.latest(c, project)
        with patch.object(m.storage, "index", side_effect=RuntimeError("fixture")):
            try:
                m.dispatch(
                    m.identity(keys["writer-a"]),
                    "task_complete",
                    dict(task, turn_id="fixture-error", summary="已完成事务失败重试测试"),
                )
            except RuntimeError:
                pass
            else:
                raise AssertionError("write error should propagate")
        assert hooks.latest(c, project) == before
    assert not tool("session_end", **session)["saved"]
    assert req("organization")["hooks"]["webhooks"] == 0
    print("PASS deleted sources excluded, idle finish, atomic rollback, hooks status", flush=True)

    # 用客户端真实的入参、返回格式和隔离 HTTP 服务串测，不向生产写入测试记忆。
    import memory_client

    client_config = {"projects": {str(m.BASE): project}}
    host = {"cwd": str(m.BASE), "session_id": "fixture-adapter"}

    def local_post(config, op, data):
        return req(op, data, "writer-a")

    def host_event(event, **kwargs):
        return memory_client.handle(dict(host, hook_event_name=event, **kwargs), client_config, local_post)

    assert host_event("SessionStart")["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert not host_event("UserPromptSubmit", prompt="私有问题，不可保存")
    for turn in range(7):
        tool("write", "writer-b", project=project, content=f"变更翻页测试 {turn}")
    assert host_event("UserPromptSubmit")["hookSpecificOutput"]
    assert host_event("UserPromptSubmit")["hookSpecificOutput"]
    assert not host_event("UserPromptSubmit")
    host_event(
        "Stop", turn_id="fixture-http", last_assistant_message="已完成客户端端到端验证。\n已更新密钥"
    )
    host_event("SessionEnd")
    handover = next(x["content"] for x in tool("context", "writer-b", project=project)["memories"]
                    if "已完成客户端端到端验证" in x["content"])
    assert "已完成客户端端到端验证" in handover and "密钥" not in handover
    print("PASS command adapter through isolated HTTP service and paged change replay", flush=True)

    import hashlib
    import hmac
    import secrets

    config = m.BASE / "webhooks.json"
    secret = secrets.token_hex(24)
    config.write_text(
        json.dumps([{"url": "https://example.invalid/events", "project": project, "secret": secret}])
    )
    config.chmod(0o600)
    with m.closing(m.db()) as c:
        sinks = hooks.configure(c, m.BASE)
        key, entry = next(iter(sinks.items()))
        result = tool("write", project=project, content="测试签名与失败重试")
        sent = []

        def receive(target, data, headers):
            assert target == entry
            expected = hmac.new(
                secret.encode(), headers["X-Memory-Time"].encode() + b"." + data, hashlib.sha256
            ).hexdigest()
            assert headers["X-Memory-Signature"] == "sha256=" + expected
            events = json.loads(data)["events"]
            assert (
                len(events) == 1
                and events[0]["mid"] == result["memory"]["id"]
                and "content" not in events[0]
            )
            sent.append(data)
            return len(sent) > 1

        hooks.deliver(c, key, entry, receive)
        assert hooks.status(c, sinks)["retrying"] == 1
        hooks.deliver(c, key, entry, receive)
        assert len(sent) == 1
        with c:
            c.execute("UPDATE hook_sink SET due=0")
        hooks.deliver(c, key, entry, receive)
        hooks.deliver(c, key, entry, receive)
        assert len(sent) == 2 and sent[0] == sent[1] and hooks.status(c, sinks)["retrying"] == 0
    print("PASS signed local receiver simulation, retry/backoff and checkpoint", flush=True)
    initial = req("stats")["live"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        url = "live?" + urllib.parse.urlencode(initial)
        watchers = [pool.submit(req, url) for _ in range(2)]
        time.sleep(0.15)
        assert not any(w.done() for w in watchers)
        demo = tool("write", content="实时同步合成回归123", layer="agent")["memory"]
        for w in watchers:
            event = w.result(timeout=4)
            assert set(event) == {"ok", "live"} and event["live"]["memory"] != initial["memory"]
            assert event["live"]["files"] == initial["files"]
    assert req("list?limit=1")["memories"][0]["id"] == demo["id"]
    preview = req("search?q=123&live=1")
    assert any(x["id"] == demo["id"] for x in preview["memories"])
    assert req("list?limit=1")["memories"][0]["access_count"] == 0
    tool("delete", id=demo["id"])
    print(
        "PASS admin live: authenticated long poll, two clients, private write and search without access count",
        flush=True,
    )
    # 用虚拟时间验证低分归档、重新置顶以及版本冲突。只在本脚本的临时数据库运行。
    frozen = tool("write", content="演示用的旧个人资料，恢复后仍保持私有", layer="agent", importance=0.5)["memory"]
    settings = req("organization")["policy"]
    req("organization-config", dict(settings, enabled=True))
    m.organizer.execute("night", now=int(time.time()) + 365 * 86400)
    m.organizer.execute("night", now=int(time.time()) + 456 * 86400)
    offset = 0
    while True:
        page = req("organization-cold?offset=" + str(offset))
        if any(x["id"] == frozen["id"] for x in page["memories"]):
            break
        assert page["more"]
        offset += 10
    change = {"id": frozen["id"], "pinned": True, "expected_revision": frozen["revision"]}
    req("pin", dict(change, expected_revision="invalid"), status=409)
    restored = req("pin", change)["memory"]
    assert restored["pinned"] and restored["agent"] == frozen["agent"] and restored["layer"] == "agent"
    assert any(x["id"] == frozen["id"] for x in tool("list", layer="agent")["memories"])
    assert not any(x["id"] == frozen["id"] for x in tool("list", "writer-b", layer="agent")["memories"])
    print("PASS cold archive pagination, stale edit, recovery and private scope", flush=True)
    # 真实向量模型和回环协议下交替更新同一文件。使用上文隔离夹具中的两个项目身份。
    tool("session_start", "writer-b", **other)
    scope = dict(project="demo", library="project", project_path="资料/plan.md")
    original = tool("file_upload", **scope, **test_files.upload("plan.md", "物资调度安排为周三发车"))["file"]
    assert original["indexed"] and original["version"] == 1
    change, = tool("session_poll", "writer-b", **other)["project_files"]
    assert "周三" in change["excerpt"]
    target = dict(file_id=original["file_id"], expected_revision=original["revision"])
    latest = tool("file_upload", "writer-b", **scope, **target,
                  **test_files.upload("plan.md", "物资调度改为周五发车"))["file"]
    assert latest["indexed"] and latest["version"] == 2
    change, = tool("session_poll", "writer-b", **other)["project_files"]
    assert "周五" in change["excerpt"] and "周三" not in change["excerpt"]
    assert not tool("session_poll", "writer-b", **other)["refreshed"]
    for actor in ("writer-a", "writer-b", "legacy"):
        data = tool("file_read", actor, project="demo", file_id=latest["file_id"])
        assert data["file"]["version"] == 2 and "周五" in data["chunks"][0]["text"]
        matches = tool("file_search", actor, q="物资调度", project="demo", library="project")["files"]
        assert len(matches) == 1 and matches[0]["version"] == 2 and "周三" not in matches[0]["excerpt"]
    target["expected_revision"] = latest["revision"]
    result = req("file_restore", dict(target, project="demo", version=1))["file"]
    assert result["version"] == 3 and result["indexed"]
    change, = tool("session_poll", "writer-b", **other)["project_files"]
    assert change["version"] == 3 and "周三" in change["excerpt"]
    print("PASS project library: two MCP writers, read-only reader, BGE latest search, REST restore", flush=True)
    s.shutdown()
    s.server_close()
    print("ALL OK free bytes", shutil.disk_usage(stage.base).free, flush=True)
