"""管理现有 Agent 的项目授权，凭据仅通过独立的管理员操作读取。"""
import json
import os
import re
import tempfile
import threading
import secrets
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from .access import Principal
from .errors import require

LOCK = threading.Lock()
PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def audit(base, user, name, action, **details):
    row = dict(time=datetime.now(timezone.utc).isoformat(), actor=user.name,
               agent=name, action=action, **details)
    fd = os.open(base / "agent-audit.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf8") as log:
        log.write(json.dumps(row, ensure_ascii=False) + "\n")


def issue_key(path):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="ascii") as temp:
        temp.write(secrets.token_urlsafe(36))
        temp.flush()
        os.fsync(temp.fileno())
    try:
        os.chmod(temp.name, 0o600)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def manage(base, user, op, data):
    require(user.admin, "需要管理员权限", 403)
    path = base / "roles.json"
    with LOCK:
        roles = json.loads(path.read_bytes())
        if op == "agent_audit":
            log = base / "agent-audit.jsonl"
            if not log.exists():
                return {"ok": True, "events": []}
            with log.open(encoding="utf8") as stream:
                events = [json.loads(line) for line in deque(stream, maxlen=100)]
            return {"ok": True, "events": events[::-1]}
        if op == "agent_permissions":
            return {"ok": True, "agents": [
                {"name": name, "role": info["role"], "projects": info.get("projects", []),
                 "desktop_projects": info.get("desktop_projects") is True,
                 "readonly_projects": info.get("readonly_projects", []),
                 "revoked": info.get("revoked") is True,
                 "archived": info.get("archived") is True}
                for name, info in sorted(roles.items())
            ]}
        name = data.get("agent")
        require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name),
                "Agent 不存在", 404)
        if op == "agent_create":
            require(name not in roles and not (base / "keys" / name).exists(), "Agent 名称已占用", 409)
            role = data.get("role")
            require(role in ("reader", "writer"), "角色无效")
            key = base / "keys" / name
            issue_key(key)
            roles[name] = {"role": role, "projects": []}
            try:
                save_roles(path, roles)
            except OSError:
                key.unlink(missing_ok=True)
                raise
            audit(base, user, name, "create", role=role)
            return {"ok": True}
        require(name in roles, "Agent 不存在", 404)
        if op == "agent_key":
            key = base / "keys" / name
            require(key.is_file() and not key.is_symlink(), "密钥不可用", 404)
            require(not roles[name].get("revoked"), "密钥已吊销，请先轮换", 409)
            audit(base, user, name, "view_key")
            return {"ok": True, "key": key.read_text().strip()}
        if op == "agent_rotate":
            require(roles[name]["role"] != "admin", "管理员密钥不能在此处修改")
            revoke = data.get("revoke") is True
            if not revoke:
                issue_key(base / "keys" / name)
            roles[name]["revoked"] = revoke
            save_roles(path, roles)
            audit(base, user, name, "revoke_key" if revoke else "rotate_key")
            return {"ok": True}
        archive = data.get("archive")
        role = data.get("role")
        if isinstance(archive, bool):
            require(roles[name]["role"] != "admin", "不能归档管理员")
            roles[name]["archived"] = archive
            save_roles(path, roles)
            audit(base, user, name, "archive" if archive else "restore")
            return {"ok": True}
        require(roles[name]["role"] != "admin" and role in ("reader", "writer"), "管理员权限不可通过此处更改")
        projects = data.get("projects")
        require(isinstance(projects, list) and len(projects) <= 256, "项目列表无效")
        require(all(isinstance(p, str) and (p == "*" or PROJECT_ID.fullmatch(p))
                    for p in projects), "项目标识无效")
        expected = data.get("expected")
        old = roles[name]
        current = {"role": old["role"], "projects": old.get("projects", []),
                   "readonly_projects": old.get("readonly_projects", []),
                   "desktop_projects": old.get("desktop_projects") is True}
        require(expected == current, "授权已变更，请重新打开后再保存", 409)
        desktop = data.get("desktop_projects") is True
        require(not desktop or role == "writer", "仅可写账号支持自动项目权限")
        # 按本次提交后的权限校验只读例外，复用显式、通配和桌面项目的访问规则。
        proposed = Principal(name, {"role": role, "projects": projects, "desktop_projects": desktop})
        readonly = data.get("readonly_projects", [])
        require(isinstance(readonly, list) and len(readonly) <= 256
                and all(isinstance(p, str) and PROJECT_ID.fullmatch(p) and proposed.allowed(p)
                        for p in readonly), "只读项目列表无效")
        old.update(role=role, projects=list(dict.fromkeys(projects)), desktop_projects=desktop,
                   readonly_projects=list(dict.fromkeys(readonly)))
        save_roles(path, roles)
        audit(base, user, name, "grant", before=current,
              after={k: old[k] for k in current})
        return {"ok": True}


def save_roles(path, roles):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(json.dumps(roles, ensure_ascii=False, indent=2).encode() + b"\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        try:
            os.replace(tmp.name, path)
        finally:
            from pathlib import Path
            Path(tmp.name).unlink(missing_ok=True)
        return {"ok": True}
