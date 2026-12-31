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
import memory_client

MAX_PENDING = 128
MAX_AGE = 86400


def binding(config):
    """服务地址、凭据引用或项目规则变化时，旧队列不会自动投递到新位置。"""
    scope = {name: config.get(name) for name in (
        "endpoint", "key_env", "projects", "route_by_content",
        "default_private_project", "semantic_project_routing", "routing_aliases",
    )}
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def key_hash(config):
    """只将不可逆的作者凭据指纹写进 DPAPI 密文，凭据本身不落盘。"""
    key = memory_client.credential(config["key_env"])
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def queue_path():
    directory = BASE / "pending-summaries"
    directory.mkdir(exist_ok=True)
    if directory.resolve() != directory:
        raise OSError("invalid summary queue directory")
    return directory


def submit(config, payload):
    """先以当前用户的 DPAPI 加密落盘，再启动后台投递。"""
    directory = queue_path()
    target, author = binding(config), key_hash(config)
    identity = [target, author, payload["session_id"], payload["project"], payload["turn_id"]]
    ticket = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    job = directory / (ticket + ".job")
    if any(job.with_suffix(ext).exists() for ext in (".job", ".done", ".failed")):
        return
    if len(list(directory.glob("*.job"))) >= MAX_PENDING:
        raise OSError("summary queue full")
    # 新旧格式互不投递。旧 worker 只识别 binding，无法校验作者。
    packet = protect(json.dumps({"target": target, "key_hash": author, "payload": payload}).encode())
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


def drain_jobs(directory, config, send, *, attempted=None, load_config=None):
    """本次唤醒期间补扫新任务，每个轮次最多发送三次，失败留待后续唤醒。"""
    if attempted is None:
        attempted = set()
    for receipt in directory.glob("*.done"):
        if time.time() - receipt.stat().st_mtime > MAX_AGE:
            receipt.unlink(missing_ok=True)
    while True:
        pending = [job for job in directory.glob("*.job") if job not in attempted]
        if not pending:
            return
        for job in sorted(pending, key=lambda path: path.stat().st_mtime_ns):
            attempted.add(job)
            if job.resolve() == job and len(job.stem) == 64:
                current = load_config() if load_config else config
                if current.get("queue_summaries") is False:
                    return
                drain_one(job, current, send, load_config=load_config)


def drain_one(job, config, send, *, load_config=None):
    """旧格式缺少作者证明，或配置、凭据改变时保留密文，禁止改投。"""
    try:
        if time.time() - job.stat().st_mtime > MAX_AGE:
            job.replace(job.with_suffix(".failed"))
            return
        item = json.loads(protect(job.read_bytes(), decrypt=True))
        if item.get("target") != binding(config) or not item.get("key_hash"):
            job.replace(job.with_suffix(".failed"))
            return
        for pause in (0, 2, 8):
            if pause:
                time.sleep(pause)
            # 退避期间允许停用队列；绑定或身份变化时隔离旧任务，不能沿用休眠前的目标。
            if load_config:
                config = load_config()
                if config.get("queue_summaries") is not True:
                    return
            if (time.time() - job.stat().st_mtime > MAX_AGE or item["target"] != binding(config)
                    or item["key_hash"] != key_hash(config)):
                job.replace(job.with_suffix(".failed"))
                return
            try:
                response = send(config, "task_complete", item["payload"], expected_key_hash=item["key_hash"])
            except (OSError, ValueError, RuntimeError, http.client.HTTPException):
                continue
            if response.get("ok") is True:
                job.with_suffix(".done").touch()
                job.unlink()
                return
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return


def main():
    import msvcrt
    directory = queue_path()
    def load_config():
        return json.loads((BASE / "client.local.json").read_text("utf-8-sig"))

    config = load_config()
    if config.get("queue_summaries") is not True:
        return
    attempted = set()
    while True:
        with (directory / "worker.lock").open("a+b") as handle:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return
            drain_jobs(directory, config, memory_client.request, attempted=attempted, load_config=load_config)
        # 先释放锁再复查。此前抢锁失败者留下的任务由本进程接手，此后新进程能自行抢锁。
        if load_config().get("queue_summaries") is not True or not any(
                job not in attempted for job in directory.glob("*.job")):
            return


if __name__ == "__main__" and sys.platform == "win32":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
