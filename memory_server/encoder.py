"""离线模型的生命周期、分块向量及语义辅助。每个实例使用独立的推理锁和缓存。"""

import logging
import struct
import threading

import memory_policy as policy
from memory_semantics import SemanticMatcher

from .assessment import assess, fill_defaults

LOGGER = logging.getLogger("memory.service")
MODEL_NAME = "BAAI/bge-small-zh-v1.5"


def primary_text(content, tags):
    """与既有检索索引使用相同的文本截断和标签顺序，保证写入与建议的输入一致。"""
    return content[:2000] + " " + tags.replace(",", " ")[:96]


class LocalEncoder:
    """检索和分类共用一个本地模型，分类失败只回退到规则。"""

    def __init__(self):
        self.ready = threading.Event()
        self._infer = threading.Lock()
        self._model = None
        self.matcher: SemanticMatcher | None = None

    @property
    def semantic_ready(self) -> bool:
        return self.ready.is_set() and self.matcher is not None

    def open_model(self, base):
        """默认读取 FastEmbed 离线缓存，允许本地启动器提供同规格的推理实现。"""
        from fastembed import TextEmbedding

        return TextEmbedding(
            model_name=MODEL_NAME, cache_dir=str(base / "models"), threads=2, local_files_only=True
        )

    def load(self, base) -> bool:
        """仅允许本地模型；加载失败时由维护任务重试，不向第三方发送原文。"""
        self.matcher = None
        try:
            self._model = self.open_model(base)
        except (ImportError, ValueError, RuntimeError, OSError, TypeError) as error:
            self.ready.clear()
            LOGGER.error("本地模型加载失败，使用关键词检索 error_type=%s", type(error).__name__)
            return False
        try:
            self.matcher = SemanticMatcher(self._semantic_embed)
        except Exception as error:  # noqa: BLE001 - 第三方推理异常只降级语义建议
            LOGGER.warning("语义原型不可用，保留规则判断 error_type=%s", type(error).__name__)
        self.ready.set()
        return True

    def embed(self, texts):
        """本地推理失败时仅停用向量召回，FTS 和记忆写入仍可使用。"""
        if not self.ready.is_set():
            return []
        with self._infer:
            try:
                return [policy.VECTOR.pack(*v) for v in self._model.embed(texts, batch_size=16)]
            except (ValueError, RuntimeError, OSError, struct.error, TypeError) as error:
                self.ready.clear()
                LOGGER.error("向量推理已降级 error_type=%s", type(error).__name__)
                return []

    def encode(self, row):
        # 重叠分块保留段落交界处的语义；首个向量用于图谱和短文本检索
        text = row["content"]
        tags = " " + row["tags"].replace(",", " ")[:96]
        pieces = [primary_text(text, row["tags"])]
        if len(text) > 320:
            pieces.extend(text[i : i + 320] + tags for i in range(0, len(text) - 48, 272))
        return self.embed(pieces)

    def _semantic_embed(self, texts):
        """仅为原型和缺少缓存的页面记录计算向量，短批次间释放模型锁。"""
        results = []
        for start in range(0, len(texts), 8):
            with self._infer:
                batch = texts[start : start + 8]
                results.extend(policy.VECTOR.pack(*v) for v in self._model.embed(batch, batch_size=8))
        return results

    def classify(self, texts, vectors=None):
        """辅助判断失败时仍采用原有规则，既不阻断记忆写入也不关闭正常检索。"""
        matcher = self.matcher
        if matcher is not None and self.ready.is_set():
            try:
                return matcher.classify(texts, vectors)
            except Exception as error:  # noqa: BLE001 - 第三方推理异常只降级语义建议
                LOGGER.warning("语义判断已回退到规则 error_type=%s", type(error).__name__)
        return [""] * len(texts)

    def admin_assessments(self, user, rows):
        """仅为管理页当前可见的记录生成建议，不写表、不修改原记录或版本摘要。"""
        if not user.admin:
            return rows
        texts = [primary_text(row["content"], ",".join(row["tags"])) for row in rows]
        return [
            dict(row, assessment=assess(row["content"], row["tags"], row["layer"], label))
            for row, label in zip(rows, self.classify(texts), strict=True)
        ]

    def refine_new_memory(self, row, supplied, vectors):
        """只补充普通新增/钩子成果的缺省判断，复用写索引的首向量，不改手动设置。"""
        if not vectors or ("layer" in supplied and "importance" in supplied):
            return
        text = primary_text(row["content"], row["tags"])
        label = self.classify([text], [vectors[0]])[0]
        if label not in ("preference", "personal", "decision", "milestone"):
            return
        fill_defaults(row, supplied, label)
