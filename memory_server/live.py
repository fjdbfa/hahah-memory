"""管理页的实时变更信号。单进程内广播，等待时不占用数据库连接。"""

import threading
import uuid

from .errors import require

TIMEOUT_SECONDS = 20
MAX_WAITERS = 24
MEMORY_WRITES = frozenset(
    {
        "project_manage",
        "memory_move",
        "write",
        "handoff",
        "update",
        "pin",
        "supersede",
        "delete",
        "restore",
        "organization-run",
        "organization-config",
        "organization-undo",
    }
)
FILE_WRITES = frozenset({"file_upload", "file_update", "file_delete", "file_restore"})


class LiveFeed:
    """仅保留两个随机版本标记，不缓存正文、身份或历史。进程重启会自动触发重读。"""

    def __init__(self):
        self._condition = threading.Condition()
        self._slots = threading.BoundedSemaphore(MAX_WAITERS)
        self._versions = {"memory": uuid.uuid4().hex, "files": uuid.uuid4().hex}

    def snapshot(self):
        """读列表前取得版本，写入恰好发生在读请求期间时，下一次等待会立即返回。"""
        with self._condition:
            return self._versions.copy()

    def poll(self, user, data):
        """只有管理员可以等待全局变更，接口不返回项目名、记录 ID 或变化明细。"""
        require(user.admin, "需要管理员权限", 403)
        known = {key: data.get(key) for key in ("memory", "files")}
        if known == self.snapshot():
            require(self._slots.acquire(blocking=False), "实时连接较多，请稍后重试", 429)
            try:
                with self._condition:
                    self._condition.wait_for(lambda: self._versions != known, timeout=TIMEOUT_SECONDS)
            finally:
                self._slots.release()
        return {"ok": True, "live": self.snapshot()}

    def committed(self, op, data, result):
        """仅在外层事务成功返回后调用。忽略预检、空交接、重复上传以及纯读取。"""
        if not result.get("ok") or result.get("duplicate"):
            return
        if op in ("task_complete", "session_end"):
            if not result.get("saved"):
                return
        elif op == "import":
            if data.get("dry_run") or not result.get("added"):
                return
        elif op not in MEMORY_WRITES and op not in FILE_WRITES:
            return
        self.changed("files" if op in FILE_WRITES else "memory")

    def changed(self, key):
        """已提交的业务或索引变更唤醒对应列表，不传递正文。"""
        with self._condition:
            self._versions[key] = uuid.uuid4().hex
            self._condition.notify_all()
