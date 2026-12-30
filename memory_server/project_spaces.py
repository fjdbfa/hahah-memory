"""管理员项目空间目录。归档只改变目录展示，记忆、文件和授权独立保留。"""

import re
import json
import unicodedata
import uuid

import memory_jobs as jobs

from .access import ACTIVE
from .errors import require

KB_PROJECT = "codex-local-kb95598"
PERSONAL = "codex-local-personal"


def initialize(c):
    c.execute("""CREATE TABLE IF NOT EXISTS managed_project_spaces (
        project TEXT PRIMARY KEY, label TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS routed_turn_plans (
        task TEXT PRIMARY KEY, plan TEXT NOT NULL, created_at INTEGER NOT NULL DEFAULT (unixepoch())
    )""")
    # 仅引用已提交的摘要。按宿主已有的作者、工作空间、会话作用域隔离，不复制正文。
    c.execute("""CREATE TABLE IF NOT EXISTS routed_turn_context (
        scope TEXT PRIMARY KEY, task TEXT NOT NULL UNIQUE REFERENCES routed_turn_plans(task) ON DELETE CASCADE,
        mid INTEGER, generation INTEGER, anchored_at INTEGER NOT NULL
    )""")


def archived_projects(c):
    """9598 的两个历史标识共享管理页上的归档状态。"""
    archived = {row[0] for row in c.execute("SELECT project FROM managed_project_spaces WHERE archived=1")}
    if KB_PROJECT in archived:
        archived.add("95598")
    return archived


def turn_plan(c, task, proposed=None, *, scope=None, anchor=None):
    """先保存分组结果，再分组提交。重试沿用同一计划，避免模型变化导致重复入库。"""
    if proposed is not None:
        with c:
            inserted = c.execute("INSERT OR IGNORE INTO routed_turn_plans(task,plan) VALUES (?,?)",
                                 (task, json.dumps(proposed, ensure_ascii=False)))
            if inserted.rowcount and scope:
                # 新一轮先切断上一轮；只有成功提交且主题唯一时才挂接新来源。
                # 重投旧计划不能覆盖后来的项目，继承也不延长原始主题的有效期。
                c.execute("""INSERT INTO routed_turn_context(scope,task,anchored_at)
                             VALUES (?,?,coalesce(?,unixepoch()))
                             ON CONFLICT(scope) DO UPDATE SET task=excluded.task,mid=NULL,
                                 generation=NULL,anchored_at=excluded.anchored_at""", (scope, task, anchor))
            c.execute("DELETE FROM routed_turn_plans WHERE created_at < unixepoch()-604800")
    row = c.execute("SELECT plan FROM routed_turn_plans WHERE task=?", (task,)).fetchone()
    return json.loads(row[0]) if row else None


def previous_topic(c, scope, user, candidates, archived):
    """仅允许最近一轮有效项目成果作为线索，撤权、冷藏、移动或修订后立即失效。"""
    row = c.execute(
        f"""SELECT m.project,m.content,t.anchored_at FROM routed_turn_context t
            JOIN memories m ON m.id=t.mid AND m.generation=t.generation
            WHERE t.scope=? AND m.agent=? AND m.layer IN ('agent','project')
              AND t.anchored_at BETWEEN unixepoch()-86400 AND unixepoch()
              AND {ACTIVE} AND {jobs.VISIBLE}""", (scope, user.name)
    ).fetchone()
    if (row and row["project"] != PERSONAL and row["project"] in candidates
            and row["project"] not in archived and user.writable(row["project"])):
        return row
    return None


def link_outcome(c, task, plan, results):
    """仅挂接唯一、未改写的项目记录。多项目、纯个人、无结果及弱向量归属均不作为锚点。"""
    if len(plan) != 1 or len(results) != 1 or not results[0].get("id"):
        return
    project, (text, _, reason) = next(iter(plan.items()))
    if project == PERSONAL or reason not in ("route-name", "route-turn", "route-followup"):
        return
    with c:
        c.execute("""UPDATE routed_turn_context SET mid=?, generation=1
                     WHERE task=? AND mid IS NULL AND EXISTS (
                         SELECT 1 FROM memories m JOIN routed_turn_plans p ON p.task=?
                         WHERE m.id=? AND m.generation=1 AND m.project=? AND m.content=?
                           AND m.created_at>=p.created_at AND m.deleted=0)""",
                  (results[0]["id"], task, task, results[0]["id"], project, text))


def directory(c, rows):
    """合并旧项目和管理员目录，允许显示还没有记忆的新空间。"""
    projects = {row["project"]: row for row in rows}
    for project, label, archived in c.execute("SELECT project,label,archived FROM managed_project_spaces"):
        if project == KB_PROJECT and "95598" in projects and project not in projects:
            projects[project] = dict(project=project, count=0, agents=0, access=0, last_at=0)
        row = projects.setdefault(project, dict(project=project, count=0, agents=0, access=0, last_at=0))
        row.update(managed_name=label, archived=bool(archived))
    return list(projects.values())


def manage(c, user, data):
    """仅管理员可以创建空空间、修改展示名、归档或恢复。"""
    require(user.admin, "需要管理员权限", 403)
    operation = data.get("action")
    require(operation in ("create", "rename", "archive", "restore"), "无效的项目操作")
    if operation in ("create", "rename"):
        label = data.get("name")
        require(isinstance(label, str), "请输入项目名称")
        label = label.strip()
        require(0 < len(label) <= 80 and not any(unicodedata.category(ch).startswith("C") for ch in label),
                "项目名称须为 1 至 80 字且不可包含控制字符")
    with c:
        c.execute("BEGIN IMMEDIATE")
        if operation == "create":
            require(not c.execute(
                "SELECT 1 FROM managed_project_spaces WHERE label=? COLLATE NOCASE AND archived=0", (label,)
            ).fetchone(), "已有同名的管理空间", 409)
            project = "project-" + uuid.uuid4().hex
            c.execute("INSERT INTO managed_project_spaces(project,label) VALUES (?,?)", (project,label))
        else:
            project = user.normalize_project(data.get("project"))
            if project == "95598":
                project = KB_PROJECT
            require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", project) and project != PERSONAL,
                    "该空间不支持此操作")
            current = c.execute(
                "SELECT label,archived FROM managed_project_spaces WHERE project=?", (project,)
            ).fetchone()
            old = c.execute(
                "SELECT 1 FROM memories WHERE project IN (?,?) AND deleted=0 LIMIT 1",
                (project, "95598" if project == KB_PROJECT else project),
            ).fetchone()
            require(current or old, "项目空间不存在", 404)
            label = label if operation == "rename" else current[0] if current else ""
            archived = int(operation == "archive" or (operation == "rename" and current and current[1]) or 0)
            c.execute(
                """INSERT INTO managed_project_spaces VALUES (?,?,?)
                   ON CONFLICT(project) DO UPDATE SET label=excluded.label, archived=excluded.archived""",
                (project, label, archived),
            )
    return {"ok": True, "project": project}
