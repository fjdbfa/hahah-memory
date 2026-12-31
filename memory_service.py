"""Hahah Memory V5.4 启动入口。绑定运行环境、协议处理器和后台任务。"""

import json
import logging
import os
import re
import unicodedata
import sqlite3
import struct
import threading
import time
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

import memory_hooks as hooks
import memory_jobs as jobs
from memory_server import (
    SERVICE_NAME,
    VERSION,
    access,
    admin,
    file_feed,
    file_store,
    files,
    queries,
    storage,
    transfer,
)
from memory_server.access import Principal
from memory_server.project_routing import PERSONAL, ordered_pieces, route_turn
from memory_server import project_spaces
from hook_summary import MAX_LINES, MAX_RESULT, WHOLE_TURN_PRIVATE, fit_summary, recheck_summary, summarize
from memory_server.encoder import MODEL_NAME, LocalEncoder
from memory_server.errors import Problem, require
from memory_server.http import Endpoints, MemoryHandler
from memory_server.live import LiveFeed
from memory_server.mutations import mutate
from memory_server.records import prepare
from memory_server.storage import create_base, insert_row

# 兼容现有部署脚本和开发工具从服务入口导入的函数。
__all__ = [
    "Handler",
    "Principal",
    "Problem",
    "admin_assessments",
    "backfill",
    "backup",
    "close_idle",
    "create_base",
    "db",
    "dispatch",
    "health",
    "identity",
    "init",
    "insert_row",
    "listing",
    "main",
    "migrate",
    "prepare",
]

LOGGER = logging.getLogger("memory.service")
MAINTENANCE_SECONDS = 3600
# Windows 本地启动器将持久化数据和凭据放在用户目录，普通部署沿用源码目录。
BASE = Path(os.environ.get("HAHAH_DATA_DIR") or Path(__file__).resolve().parent).resolve()
DB = BASE / "memory.db"
PORT = int(os.getenv("MEMORY_PORT", "8765"))
_START_TS = int(time.time())
MAX_DISTANCE = float(os.getenv("V5_DISTANCE", "0.39"))
os.umask(0o077)
os.environ["HF_HUB_OFFLINE"] = "1"

alias_file = BASE / "project-aliases.json"
PROJECT_ALIASES = json.loads(alias_file.read_text(encoding="utf-8")) if alias_file.exists() else {}
encoder = LocalEncoder()
live = LiveFeed()


def db():
    return storage.connect(DB)


def migrate():
    storage.migrate(db)
    with closing(db()) as c:
        file_store.initialize(c)
        project_spaces.initialize(c)
        file_feed.initialize(c)
        c.execute("""CREATE TABLE IF NOT EXISTS desktop_project_names (
            project TEXT NOT NULL, owner TEXT NOT NULL, label TEXT NOT NULL,
            PRIMARY KEY (project, owner)
        )""")


def backup():
    with file_store.OBJECTS_LOCK:
        storage.backup(BASE, db)
        with closing(db()) as c:
            file_store.collect(c, BASE)


def backfill():
    if storage.backfill(db, encoder.encode):
        live.changed("memory")
    if file_store.backfill(db, encoder):
        live.changed("files")


def identity(token):
    return access.identity(token, BASE, PROJECT_ALIASES)


def suggest(content):
    return access.suggest(content, PROJECT_ALIASES)


def listing(c, user, d, context=False):
    return queries.listing(c, user, d, encoder, context)


def admin_assessments(user, rows):
    return encoder.admin_assessments(user, rows)


def health():
    """健康检查只读取当前状态，不启动模型或打开数据库。"""
    return {
        "ok": True,
        "version": VERSION,
        "service": SERVICE_NAME,
        "model": MODEL_NAME,
        "vector_ready": encoder.ready.is_set(),
        "semantic_ready": encoder.semantic_ready,
    }


def notify_organization():
    """定时整理提交后通知管理端，失败和纯备份不产生刷新。"""
    live.committed("organization-run", {}, {"ok": True})


organizer = jobs.Organizer(db, BASE, suggest, notify_organization)
SINKS = {}


def init():
    """先准备数据库和整理器，再尝试加载本地模型。"""
    global organizer, SINKS
    organizer = jobs.Organizer(db, BASE, suggest, notify_organization)
    migrate()
    with closing(db()) as c:
        try:
            SINKS = hooks.configure(c, BASE)
        except (KeyError, ValueError, TypeError, OSError, AttributeError) as error:
            SINKS = {}
            LOGGER.error("Webhook 配置无效，已禁用外发 error_type=%s", type(error).__name__)
    if encoder.load(BASE):
        backfill()


def write_outcome(c, user, project, content, tags, keep_private=False):
    """沿用凭据作者和授权项目，入库前判断重要度，个人内容只对作者和管理员可见。"""
    if project in project_spaces.archived_projects(c):
        require(user.allowed(PERSONAL), "归档项目已停止自动入库", 409)
        project = PERSONAL
        tags = [tag for tag in tags if not tag.startswith("route-")] + ["route-archived"]
    data = {"project": project, "content": content, "tags": tags}
    if project == "codex-local-personal" or keep_private:
        data["layer"] = "agent"
    return mutate(c, user, "write", data, encoder)


def writable_routes(user, targets, order):
    """按原始顺序合并无权目标。仅保存每行归属，不再额外保存一份摘要。"""
    accepted = {}
    skipped = 0
    streams = {p: iter(v[0].splitlines()) for p, v in targets.items()}
    destinations = {}
    for project, value in targets.items():
        destination = project if user.writable(project) else PERSONAL
        if not user.writable(destination):
            skipped += 1
            continue
        destinations[project] = destination
    routed = []
    for project in order:
        if project in destinations:
            destination = destinations[project]
            accepted.setdefault(destination, []).append(next(streams[project]))
            routed.append(destination)
    result = {}
    for project, lines in accepted.items():
        _, label, reason = targets.get(project, (None, None, "route-personal"))
        result[project] = ("\n".join(lines), label, reason)
    return result, skipped, routed


def group_summary(items, order):
    """重试时只重排尚未提交且合并到同一目标的行。旧计划没有行序，沿用分组顺序。"""
    streams = {target: iter(text.splitlines()) for target, text, _, _ in items}
    if order is None:
        return fit_summary(line for stream in streams.values() for line in stream)
    return fit_summary(next(streams[p]) for p in order if p in streams)


def desktop_label(user, project, label):
    """只接受受信桌面作者提供的项目显示名称。"""
    if (user.desktop_projects and re.fullmatch(r"codex-local-[a-f0-9]{24}", project)
            and isinstance(label, str) and 1 <= len(label.strip()) <= 80
            and not any(unicodedata.category(char).startswith("C") for char in label)):
        return label.strip()
    return None


def deliver_routes(c, user, project, session, turn, task, plan, skipped, archived, order, turn_at):
    """先确认已提交组，再根据当前权限处理剩余任务并合并个人回退。"""
    receipts = dict(c.execute("SELECT target,mid FROM routed_turn_receipts WHERE task=?", (task,)))
    groups = {}
    results = []
    turn_key = hooks.fingerprint(turn)
    for target, (text, label, reason) in plan.items():
        target_sid = hooks.fingerprint(user.name, target, session)
        mid = receipts.get(target)
        if mid is None:
            # V5.4.14 的待投递计划可能已在部分目标提交，但没有分组回执表。
            old = c.execute("SELECT mid FROM hook_task WHERE sid=? AND turn=?", (target_sid, turn_key)).fetchone()
            mid = old[0] if old else None
        if mid is not None:
            results.append({"id": mid})
            continue
        destination = target
        if not user.writable(target) or target in archived:
            destination = PERSONAL
            label = None
            reason = "route-archived" if target in archived else "route-personal"
        if not user.writable(destination):
            skipped += 1
            continue
        groups.setdefault(destination, []).append((target, text, label, reason))

    for destination, items in groups.items():
        target_sid = hooks.fingerprint(user.name, destination, session)
        # 如果原个人组已成功，迟来的回退组使用独立轮次键，保留原始提交。
        key = turn
        if destination == PERSONAL and all(item[0] != PERSONAL for item in items):
            key = hooks.fingerprint(turn, "personal-fallback", *(item[0] for item in items))
        summary = group_summary(items, order)
        reason = items[0][3]
        label = items[0][2]

        def write_routed(content, tags):
            result = write_outcome(c, user, destination, content, tags + [reason],
                                   keep_private=destination != project or reason == "route-followup")
            row = result["memory"]
            c.executemany("INSERT OR IGNORE INTO routed_turn_receipts VALUES (?,?,?)",
                          [(task, target, row["id"]) for target, _, _, _ in items])
            if label and row["project"] == destination:
                c.execute(
                    "INSERT INTO desktop_project_names VALUES (?,?,?) "
                    "ON CONFLICT(project,owner) DO UPDATE SET label=excluded.label",
                    (destination, user.name, label),
                )
            return result

        result = hooks.complete(c, target_sid, key, summary, write_routed, include_general=True,
                                selected=True, routed_scope=(user.name, destination), turn_at=turn_at)
        # 每组有独立事务。后续组失败也不能吞掉已提交组的更新。
        live.committed("task_complete", {}, result)
        results.append(result)
    project_spaces.link_outcome(c, task, plan, results)
    return {"ok": True, "saved": any(item.get("saved") for item in results), "skipped": skipped,
            "ids": list(dict.fromkeys(item["id"] for item in results if "id" in item))}


def lifecycle(c, user, op, d):
    """所有生命周期调用复用服务的项目授权，只有受信客户端上报真实会话标识。"""
    project = user.normalize_project(d.get("project"))
    require(project and user.allowed(project), "需要授权的项目", 403)
    if op == "changes":
        result = hooks.changes(c, project, int(d.get("cursor", 0)))
        result.update(file_feed.page(c, user, project, int(d.get("file_cursor", 0))))
        return result
    require(not user.reader, "只读凭据不能运行会话钩子", 403)
    sid = hooks.fingerprint(user.name, project, hooks.identifier(d.get("session_id")))

    def write(content, tags):
        # 兼容不发送 routes 的客户端。无个人空间写权限时，仍然收窄为原项目的作者私有。
        confidential = any(WHOLE_TURN_PRIVATE.fullmatch(line) for line in content.splitlines())
        destination = PERSONAL if confidential and user.writable(PERSONAL) else project
        return write_outcome(c, user, destination, content, tags,
                             keep_private=confidential or (op == "task_complete" and d.get("keep_private") is True))

    def context():
        layer = "agent" if project == "codex-local-personal" else "project"
        return listing(c, user, {"project": project, "layer": layer, "limit": 6}, True)

    if op in ("session_start", "session_poll"):
        return hooks.open_session(c, sid, user.name, project, context, op == "session_start",
                                  lambda cursor: file_feed.page(c, user, project, cursor))
    if op == "task_complete":
        require(user.writable(project), "项目没有写权限", 403)
        now = time.time_ns()
        turn_at = d.get("turn_at")
        if type(turn_at) is not int or not now - 86400 * 10**9 <= turn_at <= now + 60 * 10**9:
            turn_at = now
        routes = d.get("routes")
        if routes is not None:
            require(isinstance(routes, list) and 1 <= len(routes) <= MAX_LINES, "无效的归类结果")
            targets = {}
            # 按整轮累计分组之间的换行，防止拆分请求绕过摘要上限。
            remaining = MAX_RESULT + 1
            lines_left = MAX_LINES
            for route in routes:
                require(isinstance(route, dict), "无效的归类结果")
                target = user.normalize_project(route.get("project"))
                text = route.get("summary")
                require(target, "缺少目标项目")
                require(target not in targets and isinstance(text, str) and 0 < len(text) <= MAX_RESULT,
                        "无效的归类摘要")
                remaining -= len(text) + 1
                lines_left -= len(text.splitlines())
                require(remaining >= 0 and lines_left >= 0, "整轮摘要超过限制")
                label = desktop_label(user, target, route.get("display_name"))
                # 分组后的摘要已经过整轮筛选。二次安全检查不能再按分组后的字数筛选。
                candidates = d.get("semantic_projects")
                semantic = user.desktop_projects and isinstance(candidates, list) and len(candidates) <= 64
                safe = recheck_summary(text) if semantic else summarize(text, include_general=True)
                if safe:
                    targets[target] = (safe, label, "route-personal" if target == PERSONAL else "route-name")
            turn = hooks.identifier(d.get("turn_id"))
            task = hooks.fingerprint(sid, "routing-plan", turn)
            stored = project_spaces.turn_plan(c, task, with_meta=True)
            skipped = 0
            candidates = d.get("semantic_projects")
            archived = project_spaces.archived_projects(c)
            if stored is None:
                previous = None
                order = []
                if any(WHOLE_TURN_PRIVATE.fullmatch(line)
                       for text, _, _ in targets.values() for line in text.splitlines()):
                    pieces = ordered_pieces(targets, d.get("line_order"))
                    order = [PERSONAL] * len(pieces)
                    targets = {PERSONAL: ("\n".join(line for line, _ in pieces), None, "route-personal")}
                elif user.desktop_projects and isinstance(candidates, list) and len(candidates) <= 64:
                    if project not in archived:
                        previous = project_spaces.previous_topic(c, sid, user, candidates, archived, turn_at)
                    targets = route_turn(c, user, encoder, targets, candidates, archived,
                                         hint=d.get("turn_project"), previous=previous,
                                         line_order=d.get("line_order"), order=order)
                else:
                    order = [p for _, p in ordered_pieces(targets, d.get("line_order"))]
                labels = d.get("project_labels")
                if isinstance(labels, dict):
                    targets = {target: (text, label or desktop_label(user, target, labels.get(target)), reason)
                               for target, (text, label, reason) in targets.items()}
                targets, skipped, order = writable_routes(user, targets, order)
                require(targets or not skipped, "无可写目标和个人空间", 403)
                inherited = any(reason == "route-followup" for _, _, reason in targets.values())
                anchor = previous["anchored_at"] if inherited and previous else None
                stored = project_spaces.turn_plan(c, task, targets, scope=sid, anchor=anchor,
                                                 skipped=skipped, turn_at=turn_at, order=order, with_meta=True)
            plan, skipped, order, turn_at = stored
            return deliver_routes(c, user, project, hooks.identifier(d.get("session_id")),
                                  turn, task, plan, skipped, archived, order, turn_at)
        return hooks.complete(c, sid, d.get("turn_id"), d.get("summary"), write,
                              include_general=d.get("include_general") is True, turn_at=turn_at)
    require(user.writable(project), "项目没有写权限", 403)
    return hooks.finish(c, sid, user, project)


def close_idle(c, row):
    """空闲收尾前重新读取账户授权，撤销授权后禁止后台写入。"""
    roles = json.loads((BASE / "roles.json").read_text())
    name, project = row["actor"], row["project"]
    info = roles.get(name)
    user = (
        Principal(name, info, PROJECT_ALIASES)
        if info and not info.get("archived") and not info.get("revoked")
        and info.get("role") in ("admin", "writer") else None
    )
    if user is None or not user.writable(project):
        hooks.close_revoked(c, row)
        return
    try:
        hooks.finish(c, row["sid"], user, project, idle=True)
    except Problem as error:
        LOGGER.warning("空闲交接暂缓 status=%d", error.status)


def project_notices(user, op, d, out):
    """已有 MCP 客户端也会在项目调用中收到最新变更，主操作的成功不依赖通知查询。"""
    if op not in ("list", "context", "search", "related", "write", "handoff") or not d.get("project"):
        return
    project = user.normalize_project(d["project"])
    if not user.allowed(project):
        return
    try:
        with closing(db()) as c:
            out["notifications"] = hooks.recent(c, project)
            if "project_files" not in out and d.get("layer") in (None, "", "project"):
                out.update(file_feed.page(c, user, project))
    except (sqlite3.Error, OSError) as error:
        LOGGER.warning("读取通知失败 error_type=%s", type(error).__name__)


def dispatch(user, op, d):
    """REST 和 MCP 共用业务分发与授权，管理请求只从同一入口进入。"""
    require(isinstance(d, dict))
    if op == "live":
        return live.poll(user, d)
    if op == "stats" and user.admin:
        marker = live.snapshot()
        return dict(_dispatch(user, op, d), live=marker)
    result = _dispatch(user, op, d)
    if op != "task_complete" or d.get("routes") is None:
        live.committed(op, d, result)
    return result


def _dispatch(user, op, d):
    """数据库连接关闭、事务结束后，由外层统一发布变更。"""
    if op in ("agent_permissions", "agent_grant", "agent_key", "agent_create", "agent_rotate", "agent_audit"):
        from memory_server import agent_access
        return agent_access.manage(BASE, user, op, d)
    if op in ("analytics", "graph"):
        # 这两个只读视图在认证后、建立连接前就应拒绝普通用户。
        require(user.admin, "需要管理员权限", 403)
        with closing(db()) as c:
            if op == "analytics":
                return admin.analytics(c, BASE, encoder)
            return admin.graph(c, d)
    with closing(db()) as c:
        if op in ("session_start", "session_poll", "task_complete", "session_end", "changes"):
            return lifecycle(c, user, op, d)
        if op.startswith("file_"):
            return files.dispatch(c, user, op, d, encoder, BASE)
        if op == "search":
            return queries.search(
                c, user, d, encoder, MAX_DISTANCE, track_access=not (user.admin and d.get("live") == "1")
            )
        if op in ("list", "context"):
            result = listing(c, user, d, op == "context")
            if op == "context" and d.get("project") and d.get("layer") in (None, "", "project"):
                result.update(file_feed.page(c, user, user.normalize_project(d["project"])))
            return result
        if op == "project_manage":
            return project_spaces.manage(c, user, d)
        if op == "memory_move":
            require(user.admin, "需要管理员权限", 403)
            old = user.own(c, d)
            target = user.normalize_project(d.get("project"))
            require(old["layer"] in ("agent", "project") and target and target != old["project"], "请选择其他有效空间")
            require(target not in project_spaces.archived_projects(c), "不能移动到归档空间", 409)
            catalog = project_spaces.directory(c, queries.stats(c, user, True, encoder, _START_TS)["projects"])
            require(target == PERSONAL or any(row["project"] == target for row in catalog), "项目空间不存在", 404)
            tags = [tag for tag in old["tags"].split(",") if tag and not tag.startswith("route-")]
            return mutate(c, user, "update", {"id": old["id"], "expected_revision": d.get("expected_revision"),
                                               "project": target, "layer": "agent", "tags": (tags + ["route-manual"])[:64]},
                          encoder)
        if op in ("stats", "projects"):
            result = queries.stats(c, user, op == "projects", encoder, _START_TS)
            if op == "projects":
                file_feed.include_projects(c, user, result)
            if op == "projects" and user.admin:
                result["projects"] = project_spaces.directory(c, result["projects"])
            return result
        if op in ("neighbors", "related"):
            return queries.related(c, user, d, encoder, MAX_DISTANCE)
        if op == "history":
            return queries.history(c, user, d)
        if op in ("write", "update", "handoff", "pin", "supersede", "delete", "restore"):
            return mutate(c, user, op, d, encoder)
        require(user.admin, "需要管理员权限", 403)
        return _admin_action(c, user, op, d)


def _admin_action(c, user, op, d):
    """管理端操作只能由已校验管理员身份的分发入口调用。"""
    if op == "organization-cold":
        return queries.cold_records(c, user, d)
    if op == "organization":
        organization = organizer.status(c)
        organization["hooks"] = hooks.status(c, SINKS)
        return organization
    if op == "organization-run":
        return {"ok": True, "batch": organizer.execute("manual")}
    if op == "organization-config":
        require(set(d) == {"enabled", "archive_days", "merge_enabled", "archive_enabled"}, "策略参数不完整")
        organizer.configure(d)
        return {"ok": True}
    if op == "organization-undo":
        organizer.undo(int(d["batch"]))
        return {"ok": True}
    if op == "export":
        return transfer.export_json(c)
    if op == "import":
        return transfer.import_json(c, user, d, BASE, encoder)
    if op == "consolidation-report":
        return admin.report(c)
    if op == "trash":
        return admin.trash(c)
    raise Problem("接口不存在", 404)


class Handler(MemoryHandler):
    """所有请求复用同一限流器，运行目录沿用当前服务配置。"""

    api = Endpoints(
        base=lambda: BASE,
        health=health,
        identity=identity,
        dispatch=dispatch,
        notices=project_notices,
    )


def maintain():
    """定期备份并修复缺失的向量索引。"""
    while True:
        try:
            backup()
        except FileNotFoundError:
            LOGGER.error("定期备份缺少文件，请检查原件和备份目录")
        except (RuntimeError, sqlite3.Error, OSError, struct.error, Problem) as e:
            LOGGER.error("定期备份失败 error_type=%s", type(e).__name__)
        try:
            if encoder.ready.is_set() or encoder.load(BASE):
                backfill()
        except (RuntimeError, sqlite3.Error, OSError, struct.error, Problem) as e:
            LOGGER.error("向量索引补建失败 error_type=%s", type(e).__name__)
        time.sleep(MAINTENANCE_SECONDS)


def main():
    """就绪后再启动各后台任务与本机 HTTP 服务。"""
    init()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=maintain, daemon=True).start()
    threading.Thread(target=organizer.serve, name="memory-organizer", daemon=True).start()
    threading.Thread(
        target=hooks.serve, args=(db, close_idle, SINKS), name="memory-hooks", daemon=True
    ).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
