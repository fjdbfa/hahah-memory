"""上传入口和本地抽取流水线。只接收调用方主动提交的文件字节。"""

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections import Counter
from pathlib import Path

from .assessment import SENSITIVE_VALUE, assess
from .errors import Problem, require

MAX_BYTES = 10 * 1024 * 1024
FORMATS = frozenset(
    [
        "txt",
        "md",
        "sql",
        "csv",
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "png",
        "jpg",
        "jpeg",
        "webp",
        "bmp",
    ]
)
PARSER = Path(__file__).with_name("file_worker.py").resolve()
INGEST_LOCK = threading.Lock()
SECRET = re.compile(
    r"(?:\b(?:sk|ghp|github_pat|AKIA)[_-]?[a-zA-Z0-9_-]{16,}|(?:token|密码|密钥|口令|secret|password|api[_ -]?key)[\s|：:=]{1,12}\S+)",
    re.IGNORECASE,
)


def decode(data):
    """拒绝目录、控制字符、异常扩展名和超限请求。原始名称不会用于磁盘寻址。"""
    name = data.get("filename", "")
    require(
        isinstance(name, str)
        and 0 < len(name) <= 180
        and name.strip() == name
        and not re.search(r'[\\/:*?"<>|]', name)
        and not name.startswith(".")
        and all(not unicodedata.category(x).startswith("C") for x in name),
        "文件名无效",
    )
    _, dot, ext = name.rpartition(".")
    ext = ext.lower()
    require(dot and ext in FORMATS, "不支持该文件类型", 415)
    value = data.get("content_base64")
    require(isinstance(value, str) and value, "请上传文件内容")
    require(len(value) <= 4 * ((MAX_BYTES + 2) // 3), "单个文件不能超过 10 MiB", 413)
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as error:
        raise Problem("文件编码无效") from error
    require(0 < len(raw) <= MAX_BYTES, "文件为空或超过 10 MiB", 413)
    return name, ext, raw, hashlib.sha256(raw).hexdigest()


def parse(raw, ext):
    """独立解释器不继承业务配置，超时终止。只接受有界的定位文本。"""
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    with tempfile.TemporaryDirectory() as folder:
        env.update(HOME=folder, TMPDIR=folder, TEMP=folder, TMP=folder)
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(PARSER), ext],
                input=raw,
                cwd=folder,
                env=env,
                timeout=50,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as error:
            raise Problem("文件解析超时，请拆分后上传", 422) from error
    require(result.returncode != 3, "超过 120 页、12000 段或 12 万字符，请拆分文件", 413)
    require(result.returncode != 4, "缺少本地文件解析依赖", 503)
    require(result.returncode == 0, "解析失败，请检查文件格式、加密状态或大小", 422)
    sections = json.loads(result.stdout.splitlines()[-1])
    require(sections, "未识别出可检索的文字", 422)
    return sections


def chunks(sections):
    """短行合并并保留起止位置，长段按字符重叠切分，控制模型输入长度。"""
    first = last = body = ""
    for where, value in sections:
        if body and len(body) + len(value) >= 320:
            yield first if first == last else first + " 至 " + last, body
            body = ""
        if len(value) > 320:
            for n in range(0, len(value) - 48, 272):
                yield f"{where} · 字符 {n + 1}–{min(n + 320, len(value))}", value[n : n + 320]
        else:
            if not body:
                first = where
            last = where
            body = (body + "\n" + value).strip()
    if body:
        yield first if first == last else first + " 至 " + last, body


def keywords(text):
    """按词频选择中英文关键词，不把整篇文档复制进标签。"""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,35}|[\u4e00-\u9fff]{2,}", text.lower())
    counts = Counter()
    for token in tokens:
        if token in {"the", "and", "for", "with", "that", "this", "from"}:
            continue
        if len(token) > 8 and not token.isascii():
            counts.update(token[i : i + 2] for i in range(len(token) - 1))
        else:
            counts[token] += 1
    return [word for word, n in counts.most_common(8) if n > 1 or len(word) > 2]


def analyze(encoder, name, raw, ext):
    """逐块复用 BGE 向量，按最严格的可见性和最高重要度合成版本建议。"""
    sections = parse(raw, ext)
    parts = list(chunks(sections))
    require(len(parts) <= 640, "文件分块过多，请拆分后上传", 413)
    vectors = []
    labels = []
    for i in range(0, len(parts), 12):
        texts = [value for _, value in parts[i : i + 12]]
        batch = encoder.embed(texts)
        vectors.extend(batch or [None] * len(texts))
        labels.extend(encoder.classify(texts, batch) if batch else [""] * len(texts))
    text = "\n".join(value for _, value in sections)
    metadata = (
        name
        + "\n"
        + "\n".join(dict.fromkeys(loc.split(" · 第 ")[0] for loc, _ in sections if " · 第 " in loc))
    )
    # 分段扫描保留重叠，避免长无空格字符串使邮箱等正则出现二次复杂度。
    full = unicodedata.normalize("NFKC", metadata + "\n" + text)
    checks = [full[i : i + 768] for i in range(0, len(full), 640)]
    secret = any(SENSITIVE_VALUE.search(s) or SECRET.search(s) for s in checks)
    advice = [assess(value, [], "project", label) for (_, value), label in zip(parts, labels, strict=True)]
    advice.extend(assess(s, [], "project") for s in checks)
    importance = max(advice, key=lambda a: a["importance"])
    blocked = next((a["scope_reason"] for a in advice if a["layer"] == "agent"), "")
    if secret:
        blocked = "疑似含敏感值"
    if ext in ("doc", "ppt"):
        blocked = blocked or "旧版二进制文档仅限私有"
    if secret:
        summary = "疑似含敏感信息，已隐藏摘要与关键词。"
        tags = []
    else:
        tags = keywords(text)
        sentences = [s.strip()[:180] for s in re.split(r"(?<=[。！？.!?])\s*|\n+", text) if s.strip()]
        best = sorted(
            range(len(sentences)), key=lambda i: -sum(word in sentences[i].lower() for word in tags)
        )[:3]
        summary = " ".join(sentences[i] for i in sorted(best))[:260]
    return {
        "summary": summary,
        "keywords": json.dumps(tags, ensure_ascii=False),
        "blocked": blocked,
        "importance": importance["importance"],
        "importance_reason": importance["importance_reason"],
        "chunks": len(parts),
        "characters": len(text),
    }, [(loc, value, v) for (loc, value), v in zip(parts, vectors, strict=True)]
