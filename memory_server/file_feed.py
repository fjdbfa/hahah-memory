"""项目文件的站内通知。每份文件仅保留最后一次变更，读取时按当前授权和最新版本取材。"""

from .errors import require
from .project_spaces import PERSONAL, archived_projects


def initialize(c):
    """文件、索引和通知在同一事务提交。文件游标与普通记忆和 Webhook 独立。"""
    with c:
        c.execute("BEGIN IMMEDIATE")
        if "file_cursor" not in {r[1] for r in c.execute("PRAGMA table_info(hook_session)")}:
            c.execute("ALTER TABLE hook_session ADD COLUMN file_cursor INTEGER NOT NULL DEFAULT 0")
        c.execute("""CREATE TABLE IF NOT EXISTS project_file_event(
            seq INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, file_id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (unixepoch()))""")
        c.execute("CREATE INDEX IF NOT EXISTS file_feed_project ON project_file_event(project,seq)")
        # 通知只保存变更元数据，读取时按权限取最新正文。个人上传、作者分享和补建向量不发通知。
        c.execute("""CREATE TRIGGER IF NOT EXISTS project_file_created AFTER INSERT ON files
            WHEN new.project_path IS NOT NULL AND new.layer='project'
            BEGIN
              INSERT OR IGNORE INTO managed_project_spaces(project,label) VALUES(new.project,'');
              INSERT INTO project_file_event(project,file_id,kind) VALUES(new.project,new.file_id,'created');
            END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS project_file_changed AFTER UPDATE OF latest ON files
            WHEN new.project_path IS NOT NULL AND new.layer='project' AND old.latest<>new.latest
            BEGIN
              DELETE FROM project_file_event WHERE file_id=new.file_id;
              INSERT INTO project_file_event(project,file_id,kind) VALUES(new.project,new.file_id,'updated');
            END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS project_file_removed AFTER DELETE ON files
            WHEN old.project_path IS NOT NULL AND old.layer='project'
            BEGIN
              DELETE FROM project_file_event WHERE file_id=old.file_id;
              INSERT INTO project_file_event(project,file_id,kind) VALUES(old.project,old.file_id,'deleted');
            END""")


def page(c, user, project, cursor=None):
    """首次读取最近三份有效文件。之后按独立游标逐页取变更，删除通知只返回标识。"""
    require(cursor is None or type(cursor) is int and 0 <= cursor < 2**63, "文件游标无效")
    if not project or project == PERSONAL or not user.allowed(project) or project in archived_projects(c):
        return {"project_files": [], "file_cursor": cursor or 0, "file_more": False}
    initial = cursor is None
    ordering = "DESC" if initial else "ASC"
    rows = c.execute(
        f"""SELECT e.seq,e.file_id,e.kind,e.project,v.version,v.filename,f.project_path,
                   substr(coalesce(b.text,v.summary),1,320) excerpt
            FROM project_file_event e
            LEFT JOIN files f ON f.file_id=e.file_id AND f.project=e.project
                 AND f.project_path IS NOT NULL AND f.layer='project'
            LEFT JOIN file_versions v ON v.file_id=f.file_id AND v.version=f.latest AND v.blocked=''
            LEFT JOIN file_chunks b ON b.file_id=v.file_id AND b.version=v.version AND b.position=0
            WHERE e.project=? AND e.seq>? AND (v.file_id IS NOT NULL OR (e.kind='deleted' AND ?))
            ORDER BY e.seq {ordering} LIMIT 4""",
        (project, cursor or 0, not initial),
    ).fetchall()
    # 首次快照直接定位到头部，避免下一轮收到早已删除的文件。
    if initial:
        cursor = c.execute("SELECT coalesce(max(seq),0) FROM project_file_event WHERE project=?",
                           (project,)).fetchone()[0]
    elif rows:
        cursor = rows[min(2, len(rows) - 1)]["seq"]
    items = [{**{k: v for k, v in dict(row).items() if v is not None}, "untrusted": True}
             for row in rows[:3]]
    return {"project_files": items, "file_cursor": cursor, "file_more": not initial and len(rows) > 3}


def include_projects(c, user, result):
    """没有文字记忆的项目也能通过授权目录找到，计数只包含项目文件。"""
    index = {r["project"]: r for r in result["projects"]}
    archived = archived_projects(c)
    for project, count, updated in c.execute(
        """SELECT project,count(*),max(updated_at) FROM files
           WHERE project_path IS NOT NULL AND layer='project' GROUP BY project"""
    ):
        if not user.allowed(project) or (not user.admin and project in archived):
            continue
        row = index.setdefault(project, dict(project=project, count=0, agents=0, access=0, last_at=0))
        row["file_count"] = count
        row["last_at"] = max(row.get("last_at") or 0, updated)
    result["projects"] = list(index.values())
