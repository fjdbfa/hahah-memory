"""Run only on an isolated copy. No persistent test records or live credentials."""

import concurrent.futures
import json
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import memory_service as m
import stage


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
    assert rpc("initialize")["serverInfo"]["version"] == "5.1.0"
    assert len(rpc("tools/list")["tools"]) == 12
    assert len(rpc("tools/list", who="legacy")["tools"]) == 6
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
    m._embed_ready.clear()
    fallback = tool("write", content="降级检索测试-portal", project="demo")["memory"]
    keyword = tool("search", q="降级检索测试", project="demo")
    assert not keyword["vector_ready"] and keyword["memories"][0]["id"] == fallback["id"]
    m._embed_ready.set()
    m.backfill()
    assert req("stats")["vectors"] == req("stats")["total"]
    req("organization", who="writer-a", status=403)
    req("organization-run", {}, who="writer-b", status=403)
    batch = req("organization-run", {})["batch"]
    assert req("organization")["batch"] == batch
    assert tool("context", project="demo")["project_summary"]
    req("organization-undo", {"batch": batch})
    assert not req("organization")["policy"]["enabled"]
    print("PASS model fallback, reindex, admin API, project summary and undo", flush=True)
    s.shutdown()
    s.server_close()
    print("ALL OK free bytes", shutil.disk_usage(stage.base).free, flush=True)
