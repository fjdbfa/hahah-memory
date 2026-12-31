"""本机主动绑定的单向项目同步。服务端不能指定本机路径或增加授权。"""

import argparse
import base64
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_client


MAX_BYTES = 10 * 1024 * 1024
FORMATS = frozenset("txt md sql csv pdf doc docx xls xlsx ppt pptx png jpg jpeg webp bmp".split())
PRIVATE = re.compile(
    r"password|passwd|secret|token|api[-_ ]?key|private[-_ ]?key|credential|密码|密钥|口令|凭据|"
    r"(?:^|[. _-])(?:keys?|env|config|settings|pem|pfx)(?:$|[. _-])", re.I
)
TEMPORARY = re.compile(r"(?:^|[. _-])(?:tmp|bak|swp|part|crdownload)(?:$|[. _-])", re.I)
SENSITIVE_TEXT = re.compile(
    r"""(?:password|passwd|secret|token|api[-_ ]?key|密码|口令|密钥)['"\s]{0,8}[:：=,|]\s*\S+|"""
    r"authorization:\s*bearer\s+\S+|-----BEGIN [^\n-]*PRIVATE KEY-----|"
    r"\b(?:sk-|ghp_|github_pat_|AKIA)[a-z0-9_-]{16,}", re.I
)
BAD_ATTRIBUTES = (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE
                  | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)


def _directory():
    root = memory_client.BASE / ".project-sync"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError("本机同步目录无效")
    return root


@contextmanager
def _mutex(name):
    """操作系统在进程退出时自动释放锁。监听、同步和短时登记各自互斥。"""
    path = _directory() / (name + ".lock")
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BlockingIOError("已有任务正在运行") from exc
        yield


def _bindings():
    path = _directory() / "bindings"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    if sys.platform == "win32":
        from attachment_inbox import protect
        raw = protect(raw, decrypt=True)
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("绑定记录损坏")
    return rows


def _save(rows):
    """本机只保存授权范围、版本回执和状态。文件内容与凭据均不入队。"""
    raw = json.dumps(rows, ensure_ascii=False).encode()
    if sys.platform == "win32":
        from attachment_inbox import protect
        raw = protect(raw)
    directory = _directory()
    temp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    try:
        with temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, directory / "bindings")
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _identity():
    config = json.loads((memory_client.BASE / "client.local.json").read_text("utf-8-sig"))
    author = hashlib.sha256(memory_client.credential(config["key_env"]).encode("ascii")).hexdigest()
    target = json.dumps([config["endpoint"], config["key_env"], author]).encode()
    return config, author, hashlib.sha256(target).hexdigest()


def _safe_part(name):
    return (0 < len(name) <= 180 and name.strip() == name and not name.endswith(".")
            and not name.startswith((".", "~")) and not re.search(r'[\\/:*?"<>|]', name)
            and not TEMPORARY.search(name)
            and not PRIVATE.search(unicodedata.normalize("NFKC", name))
            and not any(unicodedata.category(ch).startswith("C") for ch in name))


def _stat(path):
    """逐级检查，避免路径中的链接、重解析点、隐藏文件及备用数据流。"""
    if (not path.is_absolute() or path in (Path(path.anchor), Path.home())
            or path in Path.home().parents or ".." in path.parts or str(path).startswith(("\\\\", "//"))):
        raise ValueError("请选择本机具体文件或子目录")
    if sys.platform == "win32":
        import ctypes
        if not re.fullmatch("[a-zA-Z]:", path.drive) or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise ValueError("仅支持本机磁盘")
    current = Path(path.anchor)
    for name in path.parts[1:]:
        current /= name
        if (name.startswith(".") or ":" in name or name.endswith((" ", ".")) or current.is_reserved()
                or PRIVATE.search(unicodedata.normalize("NFKC", name))):
            raise ValueError("路径包含隐藏或保留名称")
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & BAD_ATTRIBUTES:
            raise ValueError("路径包含链接、隐藏、系统或脱机文件")
    if not _safe_part(path.name):
        raise ValueError("敏感或临时路径")
    if stat.S_ISDIR(info.st_mode):
        return info
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.suffix[1:].lower() not in FORMATS
            or not 0 < info.st_size <= MAX_BYTES):
        raise ValueError("不支持的文件、空文件、硬链接或超过 10 MiB")
    return info


def _summary(row):
    summary = {key: row[key] for key in ("id", "project", "path", "prefix", "status")}
    summary["files"] = [
        {"project_path": name, "status": item["status"], "version": item.get("version")}
        for name, item in sorted(row["files"].items())
    ]
    return summary


def list_bindings():
    """列出本机授权与最近一次状态，绝不向服务端读取绑定信息。"""
    return [_summary(row) for row in _bindings()]


def bind(project, path, prefix=""):
    """只登记用户明确给出的文件或目录。重复登记保留已确认的版本。"""
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", project) or project == "codex-local-personal":
        raise ValueError("请填写项目代码")
    if prefix and not all(_safe_part(part) for part in prefix.split("/")):
        raise ValueError("请填写项目内相对路径")
    local = Path(path)
    if not str(path).strip() or ".." in local.parts:
        raise ValueError("本机路径无效")
    local = local.absolute()
    try:
        folder = stat.S_ISDIR(_stat(local).st_mode)
    except OSError as exc:
        raise ValueError("请选择可访问的文件或目录") from exc
    if len(prefix) + bool(prefix) + (4 if folder else len(local.name)) > 512:
        raise ValueError("项目内路径过长")
    target = _identity()[2]
    with _mutex("registry"):
        rows = _bindings()
        for row in rows:
            if (row["project"], Path(row["path"]), row["prefix"]) == (project, local, prefix):
                if row["target"] != target or row["folder"] != folder:
                    raise ValueError("原绑定已变化，请先解绑")
                break
        else:
            row = dict(id=uuid.uuid4().hex, project=project, path=str(local), prefix=prefix,
                       folder=folder, target=target, status="pending", files={})
            rows.append(row)
            _save(rows)
    kick()
    return _summary(row)


def unbind(identifier):
    """撤销本机授权，保留本机文件和服务端所有版本。"""
    with _mutex("registry"):
        rows = _bindings()
        kept = [row for row in rows if row["id"] != identifier]
        if len(kept) != len(rows):
            _save(kept)
            return True
        return False


def _snapshot(row):
    """从本机登记的根逐层列举，不跟随链接，不把服务端字段用作文件路径。"""
    root = Path(row["path"])
    info = _stat(root)
    if stat.S_ISDIR(info.st_mode) != row["folder"]:
        raise ValueError("绑定类型已变化")
    if not row["folder"]:
        yield root, root.name, info
        return
    stack = [root]
    while stack:
        folder = stack.pop()
        _stat(folder)
        for path in folder.iterdir():
            try:
                info = _stat(path)
            except (OSError, ValueError):
                continue
            if stat.S_ISDIR(info.st_mode):
                stack.append(path)
            else:
                yield path, path.relative_to(root).as_posix(), info


def _stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink]


def _read(path, before):
    """候选、打开的句柄、读完的句柄和最终路径必须指向同一快照。"""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if _stamp(_stat(path)) != before:
        return None
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if _stamp(opened) != before:
            return None
        data = stream.read(MAX_BYTES + 1)
        if _stamp(os.fstat(stream.fileno())) != before:
            return None
    if len(data) == opened.st_size and _stamp(_stat(path)) == before:
        return data
    return None


def _request(row, operation, body):
    # 查询与提交之间可能发生解绑、改址或密钥轮换。每次发送都核对原始授权。
    config, author, target = _identity()
    if target != row["target"] or not any(b["id"] == row["id"] for b in _bindings()):
        raise ValueError("本机授权已变化")
    result = memory_client.request(config, operation, body, expected_key_hash=author)
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ValueError("无效服务回执")
    return result


def _receipt(meta, query, filename):
    """只认精确项目、库和相对路径的可写最新版本。回执不带回任何本机路径。"""
    if (not isinstance(meta, dict) or any(meta.get(key) != value for key, value in query.items())
            or meta.get("filename") != filename or meta.get("can_write") is not True
            or type(meta.get("version")) is not int or meta["version"] < 1 or meta.get("latest") != meta["version"]
            or not all(isinstance(meta.get(key), str) and 0 < len(meta[key]) <= 128 for key in ("file_id", "revision"))
            or not re.fullmatch("[0-9a-f]{64}", meta.get("sha256", ""))):
        raise ValueError("回执不匹配或已失去写权限")
    return {key: meta[key] for key in ("file_id", "revision", "sha256", "version")}


def _publish(row, path, name, item, data, stamp):
    digest = hashlib.sha256(data).hexdigest()
    if item.get("status") == "synced" and item["sha256"] == digest:
        return "synced"
    if path.suffix.lower() in (".txt", ".md", ".csv", ".sql"):
        # 即使文件名正常，也不主动上传文本里明显的口令和密钥赋值。
        if SENSITIVE_TEXT.search(data.replace(b"\0", b"").decode("utf8", "replace")):
            return "skipped"
    # 远端路径和回执统一使用 NFC，本地读取仍使用原始文件名。
    name = unicodedata.normalize("NFC", name)
    filename = name.rsplit("/", 1)[-1]
    query = {"project": row["project"], "library": "project", "project_path": name}
    listing = _request(row, "file_list", query)
    files = listing["files"]
    if not isinstance(files, list) or len(files) > 1 or listing["total"] != len(files):
        raise ValueError("项目路径不唯一")
    upload = dict(query, filename=filename)
    if files:
        current = _receipt(files[0], query, filename)
        if item.get("file_id", current["file_id"]) != current["file_id"]:
            return "conflict"
        if current["sha256"] == digest:
            # 上传已落库但响应丢失，或者首次绑定时已有相同版本。
            item.update(current)
            return "synced"
        if any(item.get(key) != value for key, value in current.items()):
            return "conflict"
        upload.update(file_id=current["file_id"], expected_revision=current["revision"])
    elif "file_id" in item:
        return "conflict"
    if _stamp(_stat(path)) != stamp:
        return "pending"
    upload["content_base64"] = base64.b64encode(data).decode("ascii")
    result = _request(row, "file_upload", upload)
    saved = _receipt(result["file"], query, filename)
    if saved["sha256"] != digest or item.get("file_id", saved["file_id"]) != saved["file_id"]:
        return "conflict"
    item.update(saved)
    return "synced"


def _sync(row):
    """同一目录合并等待保存稳定的时间。只有收到有效回执后才记为同步成功。"""
    try:
        if _identity()[2] != row["target"]:
            return "paused"
    except (OSError, ValueError, KeyError, TypeError):
        return "paused"
    try:
        candidates = list(_snapshot(row))
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError, KeyError, TypeError):
        return "paused"
    missing = set(row["files"])
    pending = []
    for path, relative, info in candidates:
        name = row["prefix"] + "/" + relative if row["prefix"] else relative
        if len(name) > 512:
            continue
        missing.discard(name)
        item = row["files"].setdefault(name, {"status": "pending"})
        stamp = _stamp(info)
        if item["status"] not in ("synced", "skipped", "paused") or item.get("stamp") != stamp:
            pending.append((path, name, item, stamp))
    for name in missing:
        row["files"][name]["status"] = "missing"
    if pending:
        time.sleep(0.35)
    for path, name, item, stamp in pending:
        try:
            data = _read(path, stamp)
            item["status"] = "pending" if data is None else _publish(row, path, name, item, data, stamp)
        except (OSError, http.client.HTTPException, RuntimeError) as exc:
            status = getattr(exc, "status", None)
            if status == 409:
                item["status"] = "conflict"
            elif status in (400, 401, 403, 404, 413, 415, 422):
                item["status"] = "paused"
            else:
                item["status"] = "retry"
        except (ValueError, KeyError, TypeError):
            item["status"] = "paused"
        # 明确拒绝的快照等待本地修改或解绑后重新绑定，避免每次轮询都再次发送相同文件。
        if item["status"] in ("synced", "skipped", "paused"):
            item["stamp"] = stamp
    statuses = {item["status"] for item in row["files"].values()}
    for status in ("conflict", "paused", "retry", "pending", "missing"):
        if status in statuses:
            return status
    return "synced" if "synced" in statuses else "skipped"


def once():
    """同步全部本机绑定一次。只合并仍然有效的登记，网络等待不会阻塞解绑。"""
    with _mutex("processing"):
        updates = {}
        for row in _bindings():
            row["status"] = _sync(row)
            updates[row["id"]] = row
        with _mutex("registry"):
            rows = _bindings()
            merged = [updates.get(row["id"], row) for row in rows]
            if merged != rows:
                _save(merged)
            return [_summary(row) for row in merged]


def kick():
    """Windows 有绑定且无监听进程时启动后台监听，宿主钩子无需等待上传。"""
    if sys.platform != "win32" or not (memory_client.BASE / ".project-sync" / "bindings").is_file():
        return False
    try:
        with _mutex("watch"):
            if not _bindings():
                return False
            # 子进程尚未获得监听锁时合并连续唤醒。进程崩溃后标记自动过期。
            starting = _directory() / "starting"
            if starting.exists() and 0 <= time.time() - starting.stat().st_mtime < 10:
                return False
            starting.touch()
        subprocess.Popen([sys.executable, "-I", "-B", str(memory_client.BASE / "project_sync.py"), "watch"],
                         cwd=memory_client.BASE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return True
    except (OSError, ValueError):
        return False


def watch(interval=5):
    """持续轮询本机授权，最后一项解绑后停止。"""
    if not 1 <= interval <= 86400:
        raise ValueError("间隔须为 1 到 86400 秒")
    with _mutex("watch"):
        (_directory() / "starting").unlink(missing_ok=True)
        while _bindings():
            try:
                once()
            except OSError:
                pass
            time.sleep(interval)
    # 最后一次检查与释放监听锁之间可能又发生了绑定。
    kick()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    register = commands.add_parser("bind", help="绑定本机文件或目录")
    register.add_argument("--project", required=True)
    register.add_argument("--path", required=True)
    register.add_argument("--prefix", default="")
    commands.add_parser("list", help="查看本机绑定和状态")
    commands.add_parser("unbind", help="只解除本机绑定").add_argument("--id", required=True)
    commands.add_parser("once", help="同步一次")
    commands.add_parser("watch", help="持续监听").add_argument("--interval", type=int, default=5)
    args = parser.parse_args(argv)
    try:
        if args.action == "bind":
            result = bind(args.project, args.path, args.prefix)
        elif args.action == "unbind":
            result = {"removed": unbind(args.id)}
        elif args.action == "watch":
            watch(args.interval)
            return 0
        else:
            result = once() if args.action == "once" else list_bindings()
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("绑定或同步失败，请检查本机授权、配置和运行状态", type(exc).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
