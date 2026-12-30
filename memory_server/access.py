"""认证和多 Agent 权限。查询可见范围与写操作归属均由当前凭据决定。"""

import hmac
import json

import memory_jobs as jobs

from .errors import Problem, require

ACTIVE = "m.deleted=0 AND m.superseded_by IS NULL AND (m.expires_at IS NULL OR m.expires_at>unixepoch())"


def suggest(content, aliases):
    # 分类建议不直接把私有数据发布给其他 Agent
    return next(
        (aliases[k] for k in sorted(aliases, key=len, reverse=True) if k in content.lower()),
        "",
    )


def identity(token, base, aliases):
    if token and token.isascii():
        for role, info in json.loads((base / "roles.json").read_text()).items():
            if hmac.compare_digest(token, (base / "keys" / role).read_text().strip()):
                require(not info.get("archived"), "Agent 已归档", 403)
                require(not info.get("revoked"), "密钥已吊销", 403)
                return Principal(role, info, aliases)
    raise Problem("凭据无效", 401)


class Principal:
    """当前请求对应的身份、授权项目和项目别名。"""

    def __init__(self, name, info, aliases=None):
        self.aliases = aliases if aliases is not None else {}
        self.name = name
        self.admin = info["role"] == "admin"
        self.reader = info["role"] == "reader"
        self.readonly_projects = frozenset(info.get("readonly_projects", []))
        self.projects = info.get("projects", [])
        self.desktop_projects = info.get("desktop_projects") is True and info["role"] == "writer"

    def normalize_project(self, name):
        n = str(name or "").strip().lower().replace(" ", "-").replace("_", "-")
        require(len(n) <= 64, "项目名过长")
        return self.aliases.get(n, n)

    def allowed(self, project):
        return (self.admin or project in self.projects or "*" in self.projects
                or self.desktop_projects and project.startswith("codex-local-"))

    def writable(self, project):
        return self.admin or (not self.reader and project not in self.readonly_projects
                              and (not project or self.allowed(project)))

    def scope(self, d, all_projects=False):
        p = self.normalize_project(d.get("project"))
        sid = str(d.get("session_id") or "")
        require(not p or self.allowed(p), "项目未授权", 403)
        cond = [ACTIVE, jobs.VISIBLE]
        args = []
        if not self.admin:
            grants = ["m.layer='public'"]
            if p or all_projects:
                if "*" in self.projects:
                    grants.append("m.layer='project'")
                elif self.projects:
                    grants.append(
                        "(m.layer='project' AND m.project IN (" + ",".join("?" * len(self.projects)) + "))"
                    )
                    args.extend(self.projects)
                if self.desktop_projects:
                    grants.append("(m.layer='project' AND m.project GLOB 'codex-local-*')")
            if not self.reader:
                grants.append("(m.layer='agent' AND m.agent=?)")
                args.append(self.name)
                if sid:
                    grants.append("(m.layer='session' AND m.agent=? AND m.session_id=?)")
                    args.extend([self.name, sid])
            cond.append("(" + " OR ".join(grants) + ")")
            if all_projects and not p and "*" not in self.projects:
                spaces = ["m.layer='public'", "m.project=''"]
                if self.desktop_projects:
                    spaces.append("m.project GLOB 'codex-local-*'")
                if self.projects:
                    spaces.append("m.project IN (" + ",".join("?" for _ in self.projects) + ")")
                    args.extend(self.projects)
                cond.append("(" + " OR ".join(spaces) + ")")
        if p == "codex-local-kb95598" and self.admin:
            cond.append("m.project IN (?,?)")
            args.extend((p, "95598"))
        elif p:
            cond.append("(m.project=? OR m.layer='public')")
            args.append(p)
        elif not all_projects and not self.admin:
            cond.append("(m.project='' OR m.layer='public')")
        if self.admin and d.get("agent"):
            cond.append("m.agent=?")
            args.append(d["agent"])
        if d.get("layer"):
            cond.append("m.layer=?")
            args.append(d["layer"])
        if d.get("tag"):
            cond.append("""(instr(','||m.tags||',', ','||?||',')>0 OR EXISTS
                (SELECT 1 FROM org_live a,json_each(a.labels) j WHERE a.mid=m.id AND j.value=?))""")
            args.extend((d["tag"], d["tag"].casefold()))
        return " AND ".join(cond), args

    def own(self, c, d, deleted=0):
        r = c.execute("SELECT * FROM memories WHERE id=? AND deleted=?", (int(d["id"]), deleted)).fetchone()
        require(
            r is not None
            and (
                self.admin
                or (
                    not self.reader
                    and r["agent"] == self.name
                    and r["layer"] != "public"
                    and self.writable(r["project"])
                    and (r["layer"] != "session" or r["session_id"] == d.get("session_id"))
                )
            ),
            "记忆不存在或无操作权限",
            404,
        )
        return r
