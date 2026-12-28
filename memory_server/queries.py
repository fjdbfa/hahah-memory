"""记录查询、混合检索、历史与相似提示。检索先约束可见性，再合并候选。"""

import re
import time

import memory_jobs as jobs
import memory_policy as policy

from . import VERSION, files
from .access import ACTIVE
from .encoder import MODEL_NAME
from .errors import require
from .records import row_out, scope_id


def near(c, vec, cond, args, k=64):
    # ACL 在向量召回之前生效，不能先全库 TopK 再过滤
    distances = {}
    for table, source, ident in [
        ("vec_mem", "memories m", "m.id"),
        ("chunk_vec", "chunks ch JOIN memories m ON m.id=ch.mid", "ch.id"),
    ]:
        rows = c.execute(
            f"""SELECT rowid,distance FROM {table} WHERE embedding MATCH ? AND k=?
                       AND rowid IN (SELECT {ident} FROM {source} WHERE {cond}) ORDER BY distance""",
            [vec, k, *args],
        ).fetchall()
        mapping = {}
        if table == "chunk_vec" and rows:
            mapping = dict(
                c.execute(
                    "SELECT id,mid FROM chunks WHERE id IN (" + ",".join("?" * len(rows)) + ")",
                    [r[0] for r in rows],
                )
            )
        for rid, dist in rows:
            mid = mapping.get(rid, rid)
            distances[mid] = min(dist, distances.get(mid, 2))
    return sorted(distances.items(), key=lambda x: (x[1], -x[0]))


def bounded(rows, limit, budget):
    """按排序截取完整记录，跳过超出剩余字符预算的条目。零表示不限制字符数。"""
    out = []
    for item in rows:
        if len(out) >= limit:
            break
        if budget and len(item["content"]) > budget:
            continue
        out.append(item)
        if budget:
            budget -= len(item["content"])
            if budget == 0:
                break
    return out


def hints(c, r, vec):
    # 只提出候选，不自动覆盖相似事实
    where = ACTIVE + " AND " + jobs.VISIBLE + " AND m.layer=? AND m.project=? AND m.session_id=?"
    args = [r["layer"], r["project"], r["session_id"]]
    if r["layer"] in ("agent", "session"):
        where += " AND m.agent=?"
        args.append(r["agent"])
    return [
        {"id": i, "distance": round(dist, 4)} for i, dist in near(c, vec, where, args, 8) if dist < 0.16
    ][:3]


def _keyword_ranks(c, q, cond, args):
    """长词走全文索引，短词补充召回，重复命中只保留首个名次。"""
    terms = list(dict.fromkeys(re.split(r"[\s,，]+", q.lower())))[:16]
    indexed = ['"' + t.replace('"', '""') + '"' for t in terms if len(t) >= 3]
    short = [t for t in terms if 0 < len(t) < 3]
    hits = []
    if indexed:
        hits = [
            r[0]
            for r in c.execute(
                f"""SELECT m.id FROM memory_fts JOIN memories m ON m.id=memory_fts.rowid
           WHERE memory_fts MATCH ? AND {cond} ORDER BY rank,m.id DESC LIMIT 128""",
                [" OR ".join(indexed), *args],
            )
        ]
    if short:
        count = " + ".join(["(instr(lower(m.content||' '||m.tags),?)>0)"] * len(short))
        hits.extend(
            r[0]
            for r in c.execute(
                f"""SELECT m.id,({count}) AS n FROM memories m WHERE {cond}
                          AND n>0 ORDER BY n DESC,m.id DESC LIMIT 128""",
                [*short, *args],
            )
        )
    return {mid: i for i, mid in enumerate(dict.fromkeys(hits), 1)}


def _score(row, keyword_ranks, vector_ranks, project):
    """融合关键词和向量名次，并应用时效、重要度及项目权重。"""
    mid = row["id"]
    score = 1 / (60 + keyword_ranks[mid]) if mid in keyword_ranks else 0
    item = row_out(row)
    if mid in vector_ranks:
        rank, dist = vector_ranks[mid]
        item["vector_distance"] = round(dist, 4)
        score += (1 - dist) / (60 + rank)
    age = max(0, time.time() - row["updated_at"]) / 86400
    score *= (1 if row["pinned"] else 0.7 + 0.3 * 0.5 ** (age / 90)) * (0.8 + 0.4 * row["importance"])
    if project and row["project"] == project:
        score *= 1.6
    item["score"] = round(score, 7)
    return item


def search(c, user, d, encoder, max_distance, *, track_access=True):
    """在授权范围内合并关键词和向量候选，仅记录最终展示的访问。"""
    q = d.get("q", "").strip()
    require(0 < len(q) <= 2000, "请提供查询内容，浏览记忆请用 memory_list")
    p = user.normalize_project(d.get("project"))
    cond, args = user.scope(d)
    limit = max(1, min(100, int(d.get("limit", 20))))
    budget = int(d.get("max_chars", 0))
    require(0 <= budget <= 200000)
    kw = _keyword_ranks(c, q, cond, args)
    query_vectors = encoder.embed([q])
    ranked = near(c, query_vectors[0], cond, args) if query_vectors else []
    vd = {mid: (i, dist) for i, (mid, dist) in enumerate(ranked, 1) if dist <= max_distance}
    ids = list(set(kw) | set(vd))
    scored = []
    if ids:
        for r in c.execute(
            f"SELECT m.* FROM memories m WHERE {cond} AND m.id IN (" + ",".join("?" * len(ids)) + ")",
            [*args, *ids],
        ):
            scored.append(_score(r, kw, vd, p))
    jobs.enrich(c, scored)
    for item in scored:
        item["score"] = round(item["score"] * policy.ranking_factor(item), 7)
    scored.sort(key=lambda x: (x["score"], x["id"]), reverse=True)
    normal = [x for x in scored if x["layer"] != "public"]
    public = [x for x in scored if x["layer"] == "public"]
    cap = limit if d.get("layer") == "public" else 2
    out = bounded(normal + public[:cap], limit, budget)
    # 管理页自动同步不计作用户主动搜索，避免虚增引用和整理价值分。
    if out and track_access:
        with c:
            jobs.record_access(c, user.name, out)
            c.executemany(
                "UPDATE memories SET access_count=access_count+1,last_accessed_at=unixepoch() WHERE id=? AND generation=?",
                [(x["id"], x["generation"]) for x in out],
            )
    # 受预算或标签约束的旧调用保持原样，普通检索附带至多三份文件证据。
    evidence = []
    if (
        track_access
        and not budget
        and not d.get("tag")
        and d.get("layer") in (None, "", "agent", "project")
    ):
        evidence = files.search(c, user, dict(d, limit=min(3, limit), offset=0), encoder, query_vectors)[
            "files"
        ]
    return {
        "ok": True,
        "file_matches": evidence,
        "count": len(out),
        "vector_ready": encoder.ready.is_set(),
        "memories": encoder.admin_assessments(user, out),
    }


def listing(c, user, d, encoder, context=False):
    cond, args = user.scope(d)
    if d.get("project") and not context and d.get("layer") != "public":
        cond += " AND m.layer<>'public'"
    if d.get("layer") == "session" and d.get("session_id"):
        cond += " AND m.session_id=?"
        args.append(d["session_id"])
    limit = max(1, min(100, int(d.get("limit", 20))))
    offset = max(0, int(d.get("offset", 0)))

    def fetch(extra, n, order):
        results = [
            row_out(r)
            for r in c.execute(
                f"SELECT m.* FROM memories m WHERE {cond} {extra} ORDER BY {order} LIMIT ? OFFSET ?",
                [*args, n, offset],
            )
        ]

        jobs.enrich(c, results)
        return results

    if context:
        return {
            "project_summary": jobs.project_summary(
                c, user.normalize_project(d.get("project")), cond, args
            ),
            "ok": True,
            "rules": bounded(
                fetch("AND layer='public'", 50, "importance DESC,updated_at DESC,id DESC"), 6, 1400
            ),
            "memories": bounded(
                fetch("AND layer<>'public'", 80, "pinned DESC,updated_at DESC,id DESC"), limit, 5000
            ),
        }
    page = fetch("", limit, "updated_at DESC,id DESC")
    return {"ok": True, "memories": encoder.admin_assessments(user, page)}


def stats(c, user, projects, encoder, started_at):
    cond, args = user.scope({}, True)
    if projects:
        rows = c.execute(
            f"""SELECT project,count(*) c,count(distinct agent) agents,sum(access_count) acc,max(updated_at) last_at,
                 (SELECT label FROM desktop_project_names n WHERE n.project=m.project AND n.owner='codex') AS label
                 FROM memories m WHERE {cond} AND project<>'' GROUP BY project ORDER BY last_at DESC""",
            args,
        )
        unassigned = c.execute(
            f"SELECT count(*) FROM memories m WHERE {cond} AND project='' AND layer='agent'", args
        ).fetchone()[0]
        return {
            "ok": True,
            "projects": [
                {"project": r[0], "count": r[1], "agents": r[2], "access": r[3], "last_at": r[4],
                 "display_name": r[5]}
                for r in rows
            ],
            "unassigned": unassigned,
        }
    agents = [
        {"agent": r[0], "count": r[1]}
        for r in c.execute(
            f"SELECT agent,count(*) FROM memories m WHERE {cond} GROUP BY agent ORDER BY count(*) DESC",
            args,
        )
    ]
    n, public = c.execute(
        f"SELECT count(*),sum(layer='public') FROM memories m WHERE {cond}", args
    ).fetchone()
    vectors = c.execute(
        f"SELECT count(*) FROM memories m JOIN vec_mem v ON v.rowid=m.id WHERE {cond}", args
    ).fetchone()[0]
    return {
        "ok": True,
        "version": VERSION,
        "identity": user.name,
        "total": n,
        "public_count": public or 0,
        "agents": agents,
        "vectors": vectors,
        "vector_ready": encoder.ready.is_set(),
        "model": MODEL_NAME,
        "uptime_sec": int(time.time()) - started_at,
    }


def history(c, user, d):
    r = user.own(c, d)
    rows = c.execute("SELECT * FROM memory_versions WHERE id=? ORDER BY rowid DESC LIMIT 100", (r["id"],))
    return {
        "ok": True,
        "versions": [
            dict(row_out(x), archived_at=x["archived_at"])
            for x in rows
            if user.admin or scope_id(x) == scope_id(r)
        ],
    }


def related(c, user, d, encoder, max_distance):
    cond, args = user.scope(d)
    source = c.execute(
        f"SELECT m.id FROM memories m WHERE {cond} AND m.id=?", [*args, int(d["id"])]
    ).fetchone()
    require(source, "记录不存在", 404)
    embedding = c.execute("SELECT embedding FROM vec_mem WHERE rowid=?", (source[0],)).fetchone()
    if not embedding:
        return {"ok": True, "neighbors": [], "vector_ready": False}
    vec = embedding[0]
    out = []
    for mid, dist in near(c, vec, cond, args):
        if mid == source[0] or dist > max_distance:
            continue
        row = c.execute(f"SELECT * FROM memories m WHERE {cond} AND m.id=?", [*args, mid]).fetchone()
        if row:
            out.append(dict(row_out(row), distance=round(dist, 4)))
    page = out[: max(1, min(30, int(d.get("limit", 8))))]
    return {"ok": True, "neighbors": encoder.admin_assessments(user, page)}
