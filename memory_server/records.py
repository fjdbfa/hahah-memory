"""记忆字段、版本摘要、作用域与输入校验。新增、编辑和导入共用同一规则。"""

import hashlib
import json
import time

from .assessment import fill_defaults
from .errors import require

FIELDS = (
    "agent",
    "content",
    "tags",
    "importance",
    "pinned",
    "layer",
    "project",
    "session_id",
    "expires_at",
)
VERSIONED = FIELDS + ("deleted", "superseded_by", "generation")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def revision(r):
    return digest(json.dumps([r[k] for k in ("id",) + VERSIONED], ensure_ascii=False))


def row_out(r):
    out = {
        k: r[k] for k in ("id", "created_at", "updated_at", "access_count", "last_accessed_at") + VERSIONED
    }
    out.update(revision=revision(r), tags=[t for t in r["tags"].split(",") if t], pinned=bool(r["pinned"]))
    return out


def _base_record(data, user, old):
    """编辑从已有记录复制，普通作者不可改写身份。"""
    row = (
        dict(old)
        if old
        else {
            "agent": user.name,
            "layer": "project" if data.get("project") else "agent",
            "project": "",
            "tags": "",
            "pinned": 0,
            "importance": 0.5,
            "session_id": "",
            "expires_at": None,
        }
    )
    if user.admin and not old:
        row["agent"] = str(data.get("agent") or "admin").strip()
    elif not user.admin:
        require(data.get("agent", user.name) == user.name, "凭据与 Agent 名不一致", 403)
    require(0 < len(row["agent"]) <= 64)
    return row


def _apply_scope(row, data, user, importing):
    """先检查请求的层级与授权项目，保留管理员导入时的置顶状态。"""
    row["project"] = user.normalize_project(data.get("project", row["project"]))
    row["layer"] = data.get("layer", row["layer"])
    require(row["layer"] in ("project", "public", "agent", "session"), "无效记忆层")
    if row["layer"] == "project":
        require(row["project"], "共享记忆必须指定项目")
    if row["layer"] == "public":
        require(user.admin, "仅管理员可发布公共规则", 403)
        row["pinned"] = int(bool(data.get("pinned", True))) if importing else 1
    else:
        row["pinned"] = int(bool(data.get("pinned", row["pinned"])))
    require(not row["project"] or user.allowed(row["project"]), "项目未授权", 403)


def _apply_text(row, data, importing):
    """限制正文和标签长度。导入时保留原始正文，避免改变版本摘要。"""
    text = data.get("content", row.get("content"))
    require(isinstance(text, str) and 0 < len(text.strip()) <= 20000, "正文长度应为 1 至 20000")
    row["content"] = text if importing else text.strip()
    if "tags" in data:
        tags = data["tags"]
        if isinstance(tags, str):
            tags = tags.split(",")
        require(
            isinstance(tags, list)
            and len(tags) <= 64
            and all(isinstance(t, str) and len(t) <= 128 for t in tags),
            "标签不合法",
        )
        row["tags"] = ",".join(t for t in tags if t)


def _apply_expiry(row, data, importing):
    """会话记忆最多保留一天，导入保留原时间戳。"""
    if "expires_days" in data:
        days = int(data["expires_days"])
        require(0 <= days <= 3650)
        row["expires_at"] = int(time.time()) + days * 86400 if days else None
    if importing:
        row["expires_at"] = int(data["expires_at"]) if data.get("expires_at") is not None else None
    if row["layer"] == "session":
        row["session_id"] = str(data.get("session_id") or row["session_id"]).strip()
        require(0 < len(row["session_id"]) <= 100, "会话记忆需要 session_id")
        if not importing:
            row["expires_at"] = min(int(time.time()) + 86400, row["expires_at"] or int(time.time()) + 86400)
    else:
        row["session_id"] = ""


def prepare(d, user, old=None, importing=False):
    """构造待写入的记录。编辑和导入不会重新推断已有字段。"""
    row = _base_record(d, user, old)
    _apply_scope(row, d, user, importing)
    _apply_text(row, d, importing)
    if old is None and not importing:
        fill_defaults(row, d)
    row["importance"] = float(d.get("importance", row["importance"]))
    require(0 <= row["importance"] <= 1, "重要度应为 0 至 1")
    _apply_expiry(row, d, importing)
    row["content_digest"] = digest(row["content"])
    return row


def scope_id(row):
    layer = row["layer"]
    return (
        layer,
        row["project"] if layer != "public" else "",
        row["agent"] if layer in ("agent", "session") else "",
        row["session_id"],
    )
