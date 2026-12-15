#!/usr/bin/env python3
"""Lightweight shared memory service: Python stdlib + SQLite only.
Endpoints (all under /memory/, Bearer API key required except health):
  GET    /memory/health
  POST   /memory/write    {agent, content, tags[]}
  GET    /memory/search?q=...&agent=...&limit=20
  GET    /memory/list?agent=...&limit=20&offset=0
  POST   /memory/update   {id, content, tags[]}
  POST   /memory/delete   {id}
  GET    /memory/stats
"""
import hashlib, hmac, json, os, sqlite3, struct, threading, time, urllib.request, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("MEMORY_DB", os.path.join(BASE, "memory.db"))
KEY_FILE = os.environ.get("MEMORY_KEY_FILE", os.path.join(BASE, "api-key.txt"))
PORT = int(os.environ.get("MEMORY_PORT", "8765"))
MAX_BODY = 64 * 1024
_lock = threading.Lock()
_hits = {}
_embedder = None
_embed_ready = threading.Event()
MODEL_NAME = "BAAI/bge-small-zh-v1.5"
VEC_DIM = 512

def load_embedder():
    global _embedder
    try:
        from fastembed import TextEmbedding
        _embedder = TextEmbedding(model_name=MODEL_NAME, cache_dir=os.path.join(BASE, "models"))
        _embed_ready.set()
        backfill_vectors()
    except Exception as e:
        print("embedder load failed:", e, flush=True)

def embed_text(text):
    if not _embed_ready.is_set():
        return None
    try:
        return list(_embedder.embed([text[:2000]]))[0]
    except Exception:
        return None

def vec_blob(vec):
    return struct.pack(f"{VEC_DIM}f", *[float(x) for x in vec])

def store_vector(conn, mid, content, tags):
    vec = embed_text(content + " " + tags.replace(",", " "))
    if vec is None:
        return False
    conn.execute("DELETE FROM vec_mem WHERE rowid=?", (mid,))
    conn.execute("INSERT INTO vec_mem(rowid, embedding) VALUES (?, ?)", (mid, vec_blob(vec)))
    return True

def backfill_vectors():
    try:
        conn = db()
        rows = conn.execute("""SELECT m.id, m.content, m.tags FROM memories m
            LEFT JOIN vec_mem v ON v.rowid=m.id
            WHERE m.deleted=0 AND v.rowid IS NULL""").fetchall()
        for r in rows:
            store_vector(conn, r["id"], r["content"], r["tags"])
        conn.commit(); conn.close()
        if rows:
            print(f"backfilled {len(rows)} vectors", flush=True)
    except Exception as e:
        print("backfill failed:", e, flush=True)

def api_key():
    with open(KEY_FILE) as f:
        return f.read().strip()

def db():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS memories(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        agent TEXT NOT NULL DEFAULT 'unknown',
        content TEXT NOT NULL,
        tags TEXT NOT NULL DEFAULT '',
        hash TEXT UNIQUE,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        deleted INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_agent ON memories(agent, deleted, id DESC)")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(memories)")}
    for name, ddl in [("importance", "REAL NOT NULL DEFAULT 0.5"),
                      ("access_count", "INTEGER NOT NULL DEFAULT 0"),
                      ("last_accessed_at", "INTEGER"),
                      ("superseded_by", "INTEGER"),
                      ("expires_at", "INTEGER"),
                      ("pinned", "INTEGER NOT NULL DEFAULT 0")]:
        if name not in cols:
            conn.execute(f"ALTER TABLE memories ADD COLUMN {name} {ddl}")
    try:
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_mem USING vec0(embedding float[{VEC_DIM}] distance_metric=cosine)")
    except Exception:
        pass
    return conn

def migrate():
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='memory_fts'").fetchone():
            return
        conn.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(content, tags, agent, tokenize='trigram')")
        conn.execute("INSERT INTO memory_fts(rowid,content,tags,agent) SELECT id,content,tags,agent FROM memories")
        conn.execute("CREATE TABLE memory_versions AS SELECT *, CAST(NULL AS INTEGER) AS archived_at FROM memories WHERE 0")
        conn.execute("CREATE INDEX memory_versions_id ON memory_versions(id, archived_at)")
        conn.execute("""CREATE TRIGGER memory_fts_insert AFTER INSERT ON memories BEGIN
            INSERT INTO memory_fts(rowid,content,tags,agent) VALUES(new.id,new.content,new.tags,new.agent);
        END""")
        conn.execute("""CREATE TRIGGER memory_fts_update AFTER UPDATE OF content,tags ON memories BEGIN
            DELETE FROM memory_fts WHERE rowid=old.id;
            INSERT INTO memory_fts(rowid,content,tags,agent) VALUES(new.id,new.content,new.tags,new.agent);
            INSERT INTO memory_versions SELECT old.*, unixepoch();
        END""".replace("old.*", ",".join("old." + row[1] for row in conn.execute("PRAGMA table_info(memories)"))))

def revision(row):
    payload = json.dumps([row["content"], row["tags"]], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()

def row_out(r):
    return {"id": r["id"], "agent": r["agent"], "content": r["content"], "revision": revision(r),
            "tags": [t for t in r["tags"].split(",") if t],
            "created_at": r["created_at"], "updated_at": r["updated_at"],
            "importance": r["importance"] if "importance" in r.keys() else 0.5,
            "access_count": r["access_count"] if "access_count" in r.keys() else 0,
            "pinned": bool(r["pinned"]) if "pinned" in r.keys() else False,
            "superseded_by": r["superseded_by"] if "superseded_by" in r.keys() else None,
            "expires_at": r["expires_at"] if "expires_at" in r.keys() else None}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt, *args):
        pass
    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def authed(self):
        got = self.headers.get("Authorization", "")
        if got.startswith("Bearer "):
            got = got[7:]
        else:
            got = self.headers.get("X-API-Key", "")
        return bool(got) and hmac.compare_digest(got, api_key())
    def rate_ok(self):
        ip = self.client_address[0]
        now = time.time()
        with _lock:
            hits = [t for t in _hits.get(ip, []) if now - t < 60]
            hits.append(now)
            _hits[ip] = hits
            return len(hits) <= 300
    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            raise ValueError("bad body size")
        return json.loads(self.rfile.read(n).decode("utf-8"))
    def handle_req(self, method):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        if method == "GET" and path == "/memory/admin":
            try:
                body = open(os.path.join(BASE, "admin.html"), "rb").read()
            except Exception:
                return self.send_json(404, {"ok": False, "error": "admin page missing"})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/memory/health", "/health"):
            return self.send_json(200, {"ok": True, "service": "shared-memory", "vector_ready": _embed_ready.is_set(), "model": MODEL_NAME})
        if not self.rate_ok():
            return self.send_json(429, {"ok": False, "error": "rate limited"})
        if not self.authed():
            return self.send_json(401, {"ok": False, "error": "unauthorized"})
        if method == "POST" and path == "/memory/mcp":
            return self.handle_mcp()
        try:
            conn = db()
            try:
                if method == "POST" and path == "/memory/write":
                    d = self.read_json()
                    content = str(d.get("content", "")).strip()
                    if not content or len(content) > 20000:
                        return self.send_json(400, {"ok": False, "error": "content required, max 20000 chars"})
                    agent = str(d.get("agent", "unknown"))[:64] or "unknown"
                    tags = d.get("tags", [])
                    if isinstance(tags, str):
                        tags = [t.strip() for t in tags.split(",") if t.strip()]
                    tags = ",".join(str(t)[:32] for t in tags[:20])
                    importance = max(0.0, min(float(d.get("importance", 0.5)), 1.0))
                    pinned = 1 if d.get("pinned") else 0
                    expires_at = int(time.time()) + int(d["expires_days"]) * 86400 if d.get("expires_days") else None
                    now = int(time.time())
                    conn.execute("BEGIN IMMEDIATE")
                    existing = conn.execute("SELECT * FROM memories WHERE agent=? AND content=? AND deleted=0 AND superseded_by IS NULL AND (expires_at IS NULL OR expires_at>?) ORDER BY id DESC LIMIT 1", (agent, content, now)).fetchone()
                    if existing is not None:
                        return self.send_json(200, {"ok": True, "duplicate": True, "memory": row_out(existing)})
                    cur = conn.execute(
                        "INSERT INTO memories(agent,content,tags,hash,created_at,updated_at,importance,pinned,expires_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (agent,content,tags,None,now,now,importance,pinned,expires_at))
                    store_vector(conn, cur.lastrowid, content, tags)
                    row = conn.execute("SELECT * FROM memories WHERE id=?", (cur.lastrowid,)).fetchone()
                    conn.commit()
                    return self.send_json(201, {"ok": True, "memory": row_out(row)})
                if method == "GET" and path == "/memory/search":
                    q = qs.get("q", "").strip()
                    limit = max(1, min(int(qs.get("limit", 20)), 100))
                    terms = [t for t in q.replace(",", " ").split() if t] or [q]
                    where, params = ["deleted=0", "superseded_by IS NULL", "(expires_at IS NULL OR expires_at > strftime('%s','now'))"], []
                    if qs.get("agent"):
                        where.append("agent=?"); params.append(qs["agent"])
                    condition = " AND ".join(where)
                    rows = conn.execute(
                        f"SELECT * FROM memories WHERE {condition}", params).fetchall()
                    by_id = {r["id"]: r for r in rows}
                    kw_rank = {}
                    scored = []
                    for r in rows:
                        hay = (r["content"] + " " + r["tags"] + " " + r["agent"]).lower()
                        score = sum(hay.count(t.lower()) for t in terms if t)
                        if score > 0:
                            scored.append((score, r["id"]))
                    indexed = [term for term in terms if len(term) >= 3]
                    if indexed:
                        expression = " OR ".join('"' + term.replace('"', '""') + '"' for term in indexed)
                        ranks = {entry["rowid"]: rank for rank, entry in enumerate(conn.execute(
                            "SELECT rowid FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank", (expression,)))}
                    else:
                        ranks = {}
                    scored.sort(key=lambda item: (item[1] in ranks, -ranks.get(item[1], 0), item), reverse=True)
                    for i, (_, mid) in enumerate(scored):
                        kw_rank[mid] = i + 1
                    vec_rank, vec_dist = {}, {}
                    qvec = embed_text(q) if q else None
                    if qvec is not None:
                        try:
                            vrows = conn.execute(
                                f"SELECT rowid, distance FROM vec_mem WHERE embedding MATCH ? AND k=? AND rowid IN (SELECT id FROM memories WHERE {condition}) ORDER BY distance",
                                [vec_blob(qvec), 50, *params]).fetchall()
                            rank = 0
                            for vr in vrows:
                                if vr["rowid"] in by_id:
                                    rank += 1
                                    vec_rank[vr["rowid"]] = rank
                                    vec_dist[vr["rowid"]] = vr["distance"]
                        except Exception:
                            pass
                    ids = set(kw_rank) | set(vec_rank)
                    if not q:
                        ids = set(by_id)
                    fused = []
                    now_ts = int(time.time())
                    for mid in ids:
                        rrf = 0.0
                        if mid in kw_rank: rrf += 1.0 / (60 + kw_rank[mid])
                        if mid in vec_rank: rrf += 1.0 / (60 + vec_rank[mid])
                        r = by_id[mid]
                        age_days = max(0, (now_ts - r["updated_at"]) / 86400)
                        # stable/pinned memories do not decay; others get mild recency bonus
                        recency = 1.0 if r["pinned"] else 0.5 ** (age_days / 90)
                        rrf *= (0.7 + 0.3 * recency) * (0.8 + 0.4 * r["importance"])
                        fused.append((rrf, mid))
                    fused.sort(reverse=True)
                    out = []
                    budget = int(qs.get("max_chars", 0))
                    if not 0 <= budget <= 200000:
                        raise ValueError("max_chars must be between 0 and 200000")
                    used = 0
                    for rrf, mid in fused:
                        if len(out) == limit:
                            break
                        size = len(by_id[mid]["content"])
                        if budget and used + size > budget:
                            continue
                        used += size
                        item = row_out(by_id[mid])
                        item["score"] = round(rrf, 5)
                        if mid in vec_dist:
                            item["vector_distance"] = round(vec_dist[mid], 4)
                        out.append(item)
                    if out:
                        conn.execute(
                            f"UPDATE memories SET access_count=access_count+1, last_accessed_at=? WHERE id IN ({','.join('?'*len(out))})",
                            [int(time.time())] + [m["id"] for m in out])
                        conn.commit()
                    return self.send_json(200, {"ok": True, "count": len(out),
                        "vector_ready": _embed_ready.is_set(), "memories": out})
                if method == "GET" and path == "/memory/list":
                    limit = max(1, min(int(qs.get("limit", 20)), 100))
                    offset = max(0, int(qs.get("offset", 0)))
                    where, params = ["deleted=0"], []
                    if qs.get("agent"):
                        where.append("agent=?"); params.append(qs["agent"])
                    rows = conn.execute(
                        f"SELECT * FROM memories WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ? OFFSET ?",
                        params + [limit, offset]).fetchall()
                    return self.send_json(200, {"ok": True, "memories": [row_out(r) for r in rows]})
                if method == "POST" and path == "/memory/update":
                    d = self.read_json()
                    mid = int(d.get("id", 0))
                    content = str(d.get("content", "")).strip()
                    if not mid or not content or len(content) > 20000:
                        return self.send_json(400, {"ok": False, "error": "id and content required"})
                    tags = d.get("tags")
                    if isinstance(tags, list):
                        tags = ",".join(str(t)[:32] for t in tags[:20])
                    now = int(time.time())
                    conn.execute("BEGIN IMMEDIATE")
                    current = conn.execute("SELECT * FROM memories WHERE id=? AND deleted=0", (mid,)).fetchone()
                    if current is None:
                        return self.send_json(404, {"ok": False, "error": "not found"})
                    if "expected_revision" in d and d["expected_revision"] != revision(current):
                        return self.send_json(409, {"ok": False, "error": "memory changed since it was loaded"})
                    if tags is None:
                        cur = conn.execute("UPDATE memories SET hash=NULL,content=?,updated_at=? WHERE id=? AND deleted=0",
                                           (content, now, mid))
                    else:
                        cur = conn.execute("UPDATE memories SET hash=NULL,content=?,tags=?,updated_at=? WHERE id=? AND deleted=0",
                                           (content, str(tags), now, mid))
                    if cur.rowcount == 0:
                        return self.send_json(404, {"ok": False, "error": "not found"})
                    row = conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
                    if not store_vector(conn, mid, row["content"], row["tags"]):
                        conn.execute("DELETE FROM vec_mem WHERE rowid=?", (mid,))
                    conn.commit()
                    return self.send_json(200, {"ok": True, "memory": row_out(row)})
                if method == "POST" and path == "/memory/delete":
                    d = self.read_json()
                    cur = conn.execute("UPDATE memories SET deleted=1,updated_at=? WHERE id=? AND deleted=0",
                                       (int(time.time()), int(d.get("id", 0))))
                    try:
                        conn.execute("DELETE FROM vec_mem WHERE rowid=?", (int(d.get("id", 0)),))
                    except Exception:
                        pass
                    conn.commit()
                    return self.send_json(200 if cur.rowcount else 404,
                                          {"ok": bool(cur.rowcount), "deleted": cur.rowcount})
                if method == "POST" and path == "/memory/pin":
                    d = self.read_json()
                    cur = conn.execute("UPDATE memories SET pinned=? WHERE id=? AND deleted=0",
                                       (1 if d.get("pinned", True) else 0, int(d.get("id", 0))))
                    conn.commit()
                    return self.send_json(200 if cur.rowcount else 404, {"ok": bool(cur.rowcount)})
                if method == "POST" and path == "/memory/supersede":
                    d = self.read_json()
                    cur = conn.execute("UPDATE memories SET superseded_by=? WHERE id=? AND deleted=0 AND pinned=0",
                                       (int(d.get("new_id", 0)), int(d.get("old_id", 0))))
                    conn.commit()
                    return self.send_json(200 if cur.rowcount else 404, {"ok": bool(cur.rowcount),
                        "note": "old memory hidden from search, kept for history"})
                if method == "GET" and path == "/memory/consolidation-report":
                    now_ts = int(time.time())
                    total = conn.execute("SELECT COUNT(*) c FROM memories WHERE deleted=0 AND superseded_by IS NULL").fetchone()["c"]
                    superseded = conn.execute("SELECT COUNT(*) c FROM memories WHERE deleted=0 AND superseded_by IS NOT NULL").fetchone()["c"]
                    expired = conn.execute("SELECT COUNT(*) c FROM memories WHERE deleted=0 AND expires_at IS NOT NULL AND expires_at<=?", (now_ts,)).fetchone()["c"]
                    stale = conn.execute("SELECT COUNT(*) c FROM memories WHERE deleted=0 AND superseded_by IS NULL AND pinned=0 AND access_count=0 AND created_at<?", (now_ts - 90*86400,)).fetchone()["c"]
                    pairs = []
                    rows = conn.execute("SELECT id, content FROM memories WHERE deleted=0 AND superseded_by IS NULL ORDER BY id DESC LIMIT 500").fetchall()
                    seen = set()
                    for r in rows:
                        vec = embed_text(r["content"][:500])
                        if vec is None: break
                        try:
                            near = conn.execute("SELECT rowid, distance FROM vec_mem WHERE embedding MATCH ? ORDER BY distance LIMIT 3",
                                                (vec_blob(vec),)).fetchall()
                        except Exception:
                            break
                        for n in near:
                            if n["rowid"] != r["id"] and n["distance"] < 0.2:
                                key = tuple(sorted((r["id"], n["rowid"])))
                                if key not in seen:
                                    seen.add(key)
                                    pairs.append({"ids": list(key), "distance": round(n["distance"], 4)})
                    return self.send_json(200, {"ok": True, "active": total, "superseded": superseded,
                        "expired": expired, "stale_never_accessed_90d": stale,
                        "near_duplicate_pairs": pairs[:50],
                        "advice": "review pairs manually; use /memory/supersede or delete, nothing auto-deleted"})
                if method == "GET" and path == "/memory/history":
                    mid = int(qs.get("id", 0))
                    history = conn.execute(
                        "SELECT * FROM memory_versions WHERE id=? ORDER BY rowid DESC LIMIT 100", (mid,))
                    return self.send_json(200, {"ok": True, "versions": [
                        dict(row_out(row), archived_at=row["archived_at"]) for row in history]})
                if method == "GET" and path == "/memory/stats":
                    total = conn.execute("SELECT COUNT(*) c FROM memories WHERE deleted=0").fetchone()["c"]
                    agents = conn.execute(
                        "SELECT agent, COUNT(*) c FROM memories WHERE deleted=0 GROUP BY agent ORDER BY c DESC").fetchall()
                    try:
                        vtotal = conn.execute("SELECT COUNT(*) c FROM vec_mem").fetchone()["c"]
                    except Exception:
                        vtotal = 0
                    return self.send_json(200, {"ok": True, "total": total, "vectors": vtotal,
                        "vector_ready": _embed_ready.is_set(), "model": MODEL_NAME,
                        "agents": [{"agent": a["agent"], "count": a["c"]} for a in agents]})
                return self.send_json(404, {"ok": False, "error": "not found"})
            finally:
                conn.close()
        except Exception as e:
            return self.send_json(400, {"ok": False, "error": str(e)[:200]})

    def handle_mcp(self):
        """Minimal MCP (streamable HTTP, JSON-RPC 2.0) so MCP clients can use the memory."""
        try:
            req = self.read_json()
        except Exception:
            return self.send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        rid = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        def result(obj):
            return self.send_json(200, {"jsonrpc": "2.0", "id": rid, "result": obj})
        if method == "initialize":
            return result({"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                           "capabilities": {"tools": {}},
                           "serverInfo": {"name": "shared-memory", "version": "1.0.0"}})
        if method.startswith("notifications/"):
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if method == "ping":
            return result({})
        tools = [
            {"name": "memory_write", "description": "Write a memory shared by all agents. Use for facts, decisions and conclusions worth keeping.",
             "inputSchema": {"type": "object", "properties": {
                 "agent": {"type": "string", "description": "Your agent name"},
                 "content": {"type": "string", "description": "Memory content"},
                 "tags": {"type": "array", "items": {"type": "string"}}},
                 "required": ["content"]}},
            {"name": "memory_search", "description": "Search shared memories by keyword before starting work.",
             "inputSchema": {"type": "object", "properties": {
                 "q": {"type": "string"}, "agent": {"type": "string"},
                 "limit": {"type": "integer", "default": 20}, "max_chars": {"type": "integer", "minimum": 0, "maximum": 200000}}, "required": ["q"]}},
            {"name": "memory_list", "description": "List recent shared memories.",
             "inputSchema": {"type": "object", "properties": {
                 "agent": {"type": "string"}, "limit": {"type": "integer", "default": 20}}}},
            {"name": "memory_delete", "description": "Delete a memory by id.",
             "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
            {"name": "memory_stats", "description": "Count memories per agent.",
             "inputSchema": {"type": "object", "properties": {}}},
        ]
        if method == "tools/list":
            return result({"tools": tools})
        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            key = api_key()
            def call(path, data=None):
                url = f"http://127.0.0.1:{PORT}{path}"
                body = json.dumps(data).encode() if data is not None else None
                r = urllib.request.Request(url, data=body, method="POST" if body else "GET",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
                with urllib.request.urlopen(r, timeout=10) as resp:
                    return json.loads(resp.read().decode())
            try:
                if name == "memory_write":
                    out = call("/memory/write", {"agent": args.get("agent", "mcp-agent"),
                                                 "content": args.get("content", ""), "tags": args.get("tags", [])})
                elif name == "memory_search":
                    q = urllib.parse.urlencode({"q": args.get("q", ""), "limit": args.get("limit", 20),
                                                **({"agent": args["agent"]} if args.get("agent") else {})})
                    if "max_chars" in args:
                        q += "&" + urllib.parse.urlencode({"max_chars": args["max_chars"]})
                    out = call(f"/memory/search?{q}")
                elif name == "memory_list":
                    q = urllib.parse.urlencode({"limit": args.get("limit", 20),
                                                **({"agent": args["agent"]} if args.get("agent") else {})})
                    out = call(f"/memory/list?{q}")
                elif name == "memory_delete":
                    out = call("/memory/delete", {"id": args.get("id")})
                elif name == "memory_stats":
                    out = call("/memory/stats")
                else:
                    return self.send_json(200, {"jsonrpc": "2.0", "id": rid,
                        "error": {"code": -32602, "message": f"unknown tool {name}"}})
            except Exception as e:
                out = {"ok": False, "error": str(e)[:200]}
            return result({"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                           "isError": not out.get("ok", True)})
        return self.send_json(200, {"jsonrpc": "2.0", "id": rid,
            "error": {"code": -32601, "message": f"method not found: {method}"}})
    def do_GET(self): self.handle_req("GET")
    def do_POST(self): self.handle_req("POST")
    def do_DELETE(self): self.handle_req("DELETE")


def maintain():
    from datetime import date
    from pathlib import Path
    while True:
        try:
            backfill_vectors()
            folder = Path(BASE) / "backups"
            folder.mkdir(mode=0o700, exist_ok=True)
            destination = folder / f"v4-{date.today()}.db"
            if not destination.exists():
                working = destination.with_suffix(".pending")
                fd = os.open(working, os.O_WRONLY | os.O_CREAT, 0o600)
                os.close(fd)
                with db() as active, sqlite3.connect(working) as copy:
                    active.backup(copy)
                    if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise RuntimeError("Backup integrity check failed")
                os.replace(working, destination)
        except Exception as error:
            print("Maintenance failed:", error, flush=True)
        time.sleep(3600)

if __name__ == "__main__":
    migrate()
    threading.Thread(target=load_embedder, daemon=True).start()
    threading.Thread(target=maintain, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
