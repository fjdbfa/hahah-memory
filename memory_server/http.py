"""HTTP 传输层。所有外部依赖在启动入口显式绑定。"""

import collections
import json
import logging
import re
import sqlite3
import struct
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import mcp
from .access import Principal
from .errors import Problem, require

LOGGER = logging.getLogger("memory.service")
MAX_BODY = 256 * 1024
MAX_IMPORT = 32 * 1024 * 1024
POST = {
    "agent_create",
    "agent_rotate",
    "agent_grant",
    "agent_key",
    "project_manage",
    "memory_move",
    "file_upload",
    "file_update",
    "file_delete",
    "file_restore",
    "session_start",
    "session_poll",
    "task_complete",
    "session_end",
    "organization-run",
    "organization-config",
    "organization-undo",
    "write",
    "update",
    "pin",
    "restore",
    "import",
    "supersede",
    "delete",
    "handoff",
}


class RateLimiter:
    """同一服务内，各身份维护独立的 60 秒滑动窗口。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._hits = {}

    def check(self, name: str) -> None:
        with self._lock:
            now = time.monotonic()
            bucket = self._hits.setdefault(name, collections.deque())
            while bucket and bucket[0] < now - 60:
                bucket.popleft()
            require(len(bucket) < 300, "请求过于频繁", 429)
            bucket.append(now)


@dataclass(frozen=True)
class Endpoints:
    """传输层只持有与请求相关的操作，无需导入服务进程或启动后台任务。"""

    base: Callable[[], Path]
    health: Callable[[], dict]
    identity: Callable[[str], Principal]
    dispatch: Callable[[Principal, str, dict], dict]
    notices: Callable[[Principal, str, dict, dict], None]
    limiter: RateLimiter = field(default_factory=RateLimiter)


class MemoryHandler(BaseHTTPRequestHandler):
    """负责 HTTP 头、限流、请求体及状态码。业务操作统一交给 API。"""

    api: Endpoints
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_data(self, status, body, mime, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if attachment:
            self.send_header("Content-Disposition", "attachment; filename=" + attachment)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data):
        self.send_data(
            status,
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode(),
            "application/json; charset=utf-8",
        )

    def mcp(self, user, req):
        response = mcp.handle(user, req, self.api.dispatch, self.api.notices)
        if response is None:
            return self.send_data(202, b"", "application/json")
        return self.send_json(200, response)

    def request_api(self, method):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if method == "GET" and path in ("/health", "/memory/health"):
            return self.send_json(200, self.api.health())
        if method == "GET" and path == "/memory/admin":
            return self.send_data(
                200, (self.api.base() / "admin.html").read_bytes(), "text/html; charset=utf-8"
            )
        token = self.headers.get("Authorization", "").removeprefix("Bearer ") or self.headers.get(
            "X-API-Key", ""
        )
        user = self.api.identity(token)
        self.api.limiter.check(user.name)
        require(path.startswith("/memory/"), "接口不存在", 404)
        op = path[8:]
        if method == "POST":
            size = int(self.headers.get("Content-Length", "0"))
            maximum = MAX_IMPORT if op == "import" and user.admin else MAX_BODY
            if op in ("file_upload", "mcp") and not user.reader:
                maximum = 14 * 1024 * 1024
            require(
                0 < size <= maximum,
                "请求体过大或为空",
                413,
            )
            d = json.loads(self.rfile.read(size))
            require(isinstance(d, dict))
            if op == "mcp":
                if size > MAX_BODY:
                    require(
                        d.get("method") == "tools/call"
                        and d.get("params", {}).get("name") == "memory_file_upload",
                        "请求体过大",
                        413,
                    )
                return self.mcp(user, d)
        else:
            d = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        require((op in POST) == (method == "POST"), "请求方法错误", 405)
        if op == "backup":
            require(user.admin, "需要管理员权限", 403)
            return self.send_backup(d.get("name", ""))
        if op == "agent_key":
            require(self.headers.get("Origin", "").startswith("https://"), "请使用 HTTPS 管理页查看密钥", 403)
        out = self.api.dispatch(user, op, d)
        self.send_json(201 if op == "write" and not out.get("duplicate") else 200, out)

    def send_backup(self, name):
        """只允许下载备份目录中符合固定命名规则的普通文件。"""
        require(re.fullmatch(r"v5-\d{4}-\d\d-\d\d\.db", name), "备份名称无效")
        f = self.api.base() / "backups" / name
        require(f.is_file() and not f.is_symlink(), "备份不存在", 404)
        return self.send_data(200, f.read_bytes(), "application/octet-stream", name)

    def safe(self):
        try:
            self.connection.settimeout(60)
            return self.request_api(self.command)
        except (ConnectionResetError, BrokenPipeError, TimeoutError):
            self.close_connection = True
            return
        except Problem as e:
            status, msg = e.status, str(e)
        except (AttributeError, ValueError, TypeError, KeyError, OverflowError):
            status, msg = 400, "无效的请求参数"
        except (RuntimeError, sqlite3.Error, OSError, struct.error, ArithmeticError) as e:
            LOGGER.error(
                "请求处理失败 error_type=%s line=%d",
                type(e).__name__,
                traceback.extract_tb(e.__traceback__)[-1].lineno,
            )
            status, msg = 500, "服务异常"
        self.close_connection = True
        self.send_json(status, {"ok": False, "error": msg})

    do_GET = safe
    do_POST = safe
