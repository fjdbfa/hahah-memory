"""本机 Windows 摘要重试队列。只保存筛选后的负载，不保存原始对话。"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

BASE = Path(__file__).resolve().parent
if sys.flags.isolated:
    sys.path.insert(0, str(BASE))
from attachment_inbox import protect

MAX_PENDING = 128
MAX_AGE = 86400


def binding(config):
    """服务地址、凭据引用或项目规则变化时，旧队列不会自动投递到新位置。"""
    scope = {name: config.get(name) for name in (
        "endpoint", "key_env", "projects", "route_by_content",
        "default_private_project", "semantic_project_routing", "routing_aliases",
    )}
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def queue_path():
    directory = BASE / "pending-summaries"
    directory.mkdir(exist_ok=True)
    if directory.resolve() != directory:
        raise OSError("invalid summary queue directory")
    return directory


def submit(config, payload):
    """先以当前用户的 DPAPI 加密落盘，再启动后台投递。"""
    directory = queue_path()
    identity = [binding(config), payload["session_id"], payload["project"], payload["turn_id"]]
    ticket = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    job = directory / (ticket + ".job")
    if any(job.with_suffix(ext).exists() for ext in (".job", ".done", ".failed")):
        return
    if len(list(directory.glob("*.job"))) >= MAX_PENDING:
        raise OSError("summary queue full")
    packet = protect(json.dumps({"binding": identity[0], "payload": payload}).encode())
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        temp.write(packet)
        temp.flush()
        os.fsync(temp.fileno())
    try:
        os.rename(temp.name, job)
    except FileExistsError:
        Path(temp.name).unlink(missing_ok=True)


def kick():
    directory = BASE / "pending-summaries"
    if directory.exists() and directory.resolve() == directory and any(directory.glob("*.job")):
        subprocess.Popen([sys.executable, "-I", "-B", str(BASE / "summary_outbox.py")],
                         cwd=BASE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)


def drain_jobs(directory, config, send):
    """优先处理较早的轮次，失败的轮次保留供后续触发重试。"""
    for receipt in directory.glob("*.done"):
        if time.time() - receipt.stat().st_mtime > MAX_AGE:
            receipt.unlink(missing_ok=True)
    for job in sorted(directory.glob("*.job"), key=lambda path: path.stat().st_mtime):
        if job.resolve() != job or len(job.stem) != 64:
            continue
        if time.time() - job.stat().st_mtime > MAX_AGE:
            job.replace(job.with_suffix(".failed"))
            continue
        try:
            item = json.loads(protect(job.read_bytes(), decrypt=True))
            if item["binding"] != binding(config):
                job.replace(job.with_suffix(".failed"))
                continue
            for pause in (0, 2, 8):
                if pause:
                    time.sleep(pause)
                try:
                    response = send(config, "task_complete", item["payload"])
                    if response.get("ok") is True:
                        job.with_suffix(".done").touch()
                        job.unlink()
                        break
                except (OSError, ValueError, RuntimeError, http.client.HTTPException):
                    continue
        except (OSError, ValueError, KeyError, TypeError):
            continue


def main():
    import msvcrt
    directory = queue_path()
    sys.path.insert(0, str(BASE))
    from memory_client import request
    config = json.loads((BASE / "client.local.json").read_text("utf-8-sig"))
    if config.get("queue_summaries") is not True:
        return
    with (directory / "worker.lock").open("a+b") as handle:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        drain_jobs(directory, config, request)


if __name__ == "__main__" and sys.platform == "win32":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
