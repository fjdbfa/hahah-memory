"""仅供管理员查看的统计、记忆图谱与合并报告。授权在统一分发入口检查。"""

import logging
import os
import sqlite3
import struct
import time
from collections import Counter

import memory_jobs as jobs
import memory_policy as policy

from .access import ACTIVE
from .encoder import MODEL_NAME
from .queries import hints
from .records import row_out

LOGGER = logging.getLogger("memory.service")


def analytics(conn, base, encoder):
    """按现有展示口径汇总近 30 天增长、作者、标签和最近备份。"""
    now_ts = int(time.time())
    growth = conn.execute(
        "SELECT date(created_at,'unixepoch','+8 hours') d, COUNT(*) c FROM memories WHERE deleted=0 AND created_at>? GROUP BY d ORDER BY d",
        (now_ts - 30 * 86400,),
    ).fetchall()
    agents = conn.execute(
        "SELECT agent, COUNT(*) c, SUM(access_count) acc FROM memories WHERE deleted=0 GROUP BY agent ORDER BY c DESC"
    ).fetchall()
    tag_rows = conn.execute("SELECT tags FROM memories WHERE deleted=0 AND tags<>''").fetchall()

    tags = Counter(t for r in tag_rows for t in r["tags"].split(",") if t)
    top_accessed = conn.execute(
        "SELECT * FROM memories WHERE deleted=0 ORDER BY access_count DESC, id DESC LIMIT 10"
    ).fetchall()
    counts = {
        k: conn.execute(q, (now_ts,) if "?" in q else ()).fetchone()["c"]
        for k, q in {
            "pinned": "SELECT COUNT(*) c FROM memories WHERE deleted=0 AND pinned=1",
            "superseded": "SELECT COUNT(*) c FROM memories WHERE deleted=0 AND superseded_by IS NOT NULL",
            "expired": "SELECT COUNT(*) c FROM memories WHERE deleted=0 AND expires_at IS NOT NULL AND expires_at<=?",
            "never_accessed": "SELECT COUNT(*) c FROM memories WHERE deleted=0 AND access_count=0",
            "total_access": "SELECT COALESCE(SUM(access_count),0) c FROM memories WHERE deleted=0",
        }.items()
    }
    db_size = (
        os.path.getsize(os.path.join(base, "memory.db"))
        if os.path.exists(os.path.join(base, "memory.db"))
        else 0
    )
    backups = []
    bdir = os.path.join(base, "backups")
    if os.path.isdir(bdir):
        for name in sorted((n for n in os.listdir(bdir) if n.endswith(".db")), reverse=True)[:5]:
            fp = os.path.join(bdir, name)
            if os.path.isfile(fp):
                backups.append(
                    {"name": name, "size": os.path.getsize(fp), "mtime": int(os.path.getmtime(fp))}
                )
    return {
        "ok": True,
        "growth": [{"date": r["d"], "count": r["c"]} for r in growth],
        "agents": [{"agent": a["agent"], "count": a["c"], "access": a["acc"] or 0} for a in agents],
        "tags": [{"tag": t, "count": c} for t, c in tags.most_common(30)],
        "top_accessed": [row_out(r) for r in top_accessed],
        "counts": counts,
        "db_size": db_size,
        "backups": backups,
        "vector_ready": encoder.ready.is_set(),
        "model": MODEL_NAME,
    }


def graph(conn, qs):
    """返回图谱节点，索引不可用时仍展示节点。"""
    limit = max(10, min(int(qs.get("limit", 80)), 150))
    threshold = float(qs.get("threshold", 0.55))
    rows = conn.execute(
        "SELECT * FROM memories WHERE deleted=0 AND superseded_by IS NULL AND (expires_at IS NULL OR expires_at>unixepoch()) AND id NOT IN (SELECT mid FROM org_live WHERE state IN ('cold','merged','replaced')) ORDER BY pinned DESC, access_count DESC, id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    nodes = [
        {
            "id": r["id"],
            "agent": r["agent"],
            "label": r["content"][:40],
            "content": r["content"][:300],
            "tags": [t for t in r["tags"].split(",") if t],
            "pinned": bool(r["pinned"]),
            "access_count": r["access_count"],
        }
        for r in rows
    ]

    vecs = {}
    try:
        for vr in conn.execute("SELECT rowid, embedding FROM vec_mem").fetchall():
            vecs[vr["rowid"]] = policy.VECTOR.unpack(vr["embedding"])
    except (sqlite3.DatabaseError, struct.error) as error:
        LOGGER.error("图谱向量不可用 error_type=%s", type(error).__name__)
        vecs = {}
    return {"ok": True, "nodes": nodes, "edges": _edges(nodes, vecs, threshold)}


def _edges(nodes, vecs, threshold):
    """仅在当前节点集内比较向量，每个起点最多保留四个符合阈值的邻居。"""
    edges = []
    ids = [n["id"] for n in nodes if n["id"] in vecs]
    for i, a in enumerate(ids):
        va = vecs[a]
        na = sum(x * x for x in va) ** 0.5 or 1
        sims = []
        for b in ids[i + 1 :]:
            vb = vecs[b]
            nb = sum(x * x for x in vb) ** 0.5 or 1
            sim = sum(x * y for x, y in zip(va, vb)) / (na * nb)
            if sim >= threshold:
                sims.append((sim, b))
        for sim, b in sorted(sims, reverse=True)[:4]:
            edges.append({"source": a, "target": b, "similarity": round(sim, 3)})
    return edges


def trash(c):
    """按最近更新时间返回最多 500 条待恢复记录。"""
    return {
        "ok": True,
        "memories": [
            row_out(r)
            for r in c.execute("SELECT * FROM memories WHERE deleted=1 ORDER BY updated_at DESC LIMIT 500")
        ],
    }


def report(c):
    rows = c.execute(
        f"SELECT * FROM memories m WHERE {ACTIVE} AND {jobs.VISIBLE} ORDER BY id DESC LIMIT 500"
    ).fetchall()
    pairs = {}
    for r in rows:
        v = c.execute("SELECT embedding FROM vec_mem WHERE rowid=?", (r["id"],)).fetchone()
        if v:
            for pair in hints(c, r, v[0]):
                if pair["id"] != r["id"]:
                    pairs[tuple(sorted((pair["id"], r["id"])))] = pair["distance"]
    counts = c.execute(f"""SELECT sum(({ACTIVE}) AND {jobs.VISIBLE}),sum(superseded_by IS NOT NULL),sum(expires_at<=unixepoch()),
                 sum(({ACTIVE}) AND pinned=0 AND access_count=0 AND created_at<unixepoch()-7776000)
                 FROM memories m WHERE deleted=0""").fetchone()
    return {
        "ok": True,
        "active": counts[0] or 0,
        "superseded": counts[1] or 0,
        "expired": counts[2] or 0,
        "stale_never_accessed_90d": counts[3] or 0,
        "near_duplicate_pairs": [
            {"ids": k, "distance": v} for k, v in sorted(pairs.items(), key=lambda z: z[1])[:50]
        ],
    }
