"""记忆整理的纯规则层。仅计算派生信息，不读写数据库，不改变权限归属。"""

from __future__ import annotations

import json
import math
import re
import struct
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from memory_server.assessment import HIGH_IMPORTANCE, KEEP_TAGS, assess

try:
    from math import sumprod
except ImportError:
    def sumprod(left, right):
        """Windows 的 Python 3.11 没有 math.sumprod，保留严格维度检查与精确累加。"""
        return math.fsum(x * y for x, y in zip(left, right, strict=True))

# 整理任务和历史调用方使用的公开入口，自动评估实现在独立的纯规则模块中。
__all__ = [
    "DAY",
    "HIGH_IMPORTANCE",
    "KEEP_TAGS",
    "VECTOR",
    "Decision",
    "Policy",
    "assess",
    "normalize_tags",
    "plan",
    "ranking_factor",
    "sumprod",
    "tags_for",
]

DAY = 86_400
LOW_SCORE = 20
MERGE_DISTANCE = 0.12
SIMILAR_DISTANCE = 0.16
BRIEF_SIZE = 6
MAX_EXCERPT = 160
WINDOW_SIZE = 32
FRESHNESS_HALF_LIFE = 60 * DAY
PROJECT_HALF_LIFE = 45 * DAY
GRACE = 30 * DAY
ORDINARY_HALF_LIFE = 90 * DAY
IMPORTANT_HALF_LIFE = 180 * DAY
HANDOFF_HALF_LIFE = 30 * DAY
FULL_ACCESS_COUNT = 50
FULL_READER_COUNT = 3
DISPUTE_WEIGHT = 0.45
WEIGHTS = (35, 20, 15, 15, 10, 5)
FACT = re.compile(r"^([\w.\- /]{1,48})\s*[:：=]\s*([^\r\n]{1,160})$")
# 自然语言只识别单行、单值、明确命名的配置。保留环境前缀、路径和大小写。
CONFIG_UPDATE = re.compile(
    r"^([\w.\-]{0,32}(?:端口|服务地址|入口地址|默认分支|模型版本|服务版本))"
    r"\s*(?:已改为|已更新为|已切换为|现为|当前为)\s*([a-zA-Z0-9._/-]{1,80})[。]?$"
)
TAG_WORDS = ("部署", "接口", "数据库", "安全", "测试", "交接", "开发规范", "偏好", "架构", "配置")
VECTOR = struct.Struct("<512f")


def normalize_tags(text: str) -> str:
    """按首次出现顺序去重，消除标签大小写和两端空白的差异。"""
    return ",".join(dict.fromkeys(t.strip().casefold() for t in text.split(",") if t.strip()))


def ranking_factor(item: dict) -> float:
    """原业务相关度优先，整理价值仅微调排序；争议信息不能独占结果。"""
    if item.get("organization") == "disputed":
        return DISPUTE_WEIGHT
    return 0.9 + item.get("value_score", 50) / 500


@dataclass(frozen=True)
class Policy:
    """可调策略。低分天数为连续观察期，不能根据历史时间追溯认定。"""

    enabled: bool = True
    archive_days: int = 90
    merge_enabled: bool = True
    archive_enabled: bool = True

    def __post_init__(self) -> None:
        if type(self.archive_days) is not int or not 30 <= self.archive_days <= 3650:
            raise ValueError("归档周期须为 30 至 3650 天")
        if any(type(flag) is not bool for flag in (self.enabled, self.merge_enabled, self.archive_enabled)):
            raise ValueError("策略开关必须为布尔值")


@dataclass
class Decision:
    """派生状态只在原记录版本匹配时有效。目标版本用于防止旧内容被错误隐藏。"""

    mid: int
    generation: int
    value: float
    low_since: int | None
    category: str
    labels: str
    state: str = "active"
    target: int | None = None
    target_generation: int | None = None
    similar: int | None = None
    position: int = 0
    excerpt: str = ""


def tags_for(row: dict) -> list[str]:
    """保留原始标签，另外生成去重后的检索标签，不修改正文及用户标记。"""
    tags = list(dict.fromkeys(t.strip().casefold() for t in row["tags"].split(",") if t.strip()))
    extra = [word for word in TAG_WORDS if word in row["content"] and word not in tags]
    return tags + extra[:3]


def protected(row: dict) -> bool:
    """公共、置顶、长期保留及高重要度记忆不参与自动隐藏。"""
    return bool(
        row["pinned"]
        or row["layer"] == "public"
        or row["importance"] >= HIGH_IMPORTANCE
        or KEEP_TAGS.intersection(tags_for(row))
    )


def score(row: dict, now: int, project_time: int) -> float:
    """六项权重依次为重要度、访问时效、频次、项目活跃度、独立读者、完整度。"""
    last = max(row["updated_at"], row["last_accessed_at"] or 0)
    freshness = math.exp2(-max(0, now - last) / FRESHNESS_HALF_LIFE)
    activity = math.exp2(-max(0, now - project_time) / PROJECT_HALF_LIFE) if project_time else 0
    frequency = min(1, math.log1p(max(0, row["access_count"])) / math.log1p(FULL_ACCESS_COUNT))
    completeness = (int(bool(row["tags"])) + int(bool(row["project"])) + int(len(row["content"]) >= 12)) / 3
    dimensions = (
        row["importance"],
        freshness,
        frequency,
        activity,
        min(1, row["readers"] / FULL_READER_COUNT),
        completeness,
    )
    value = sumprod(WEIGHTS, dimensions)
    # 完整普通记忆的固定分已有 22.5 分。对总分施加衰减，避免活跃项目长期托高旧记录。
    if last + GRACE < now and row["layer"] != "session" and not protected(row):
        half_life = IMPORTANT_HALF_LIFE if row["importance"] >= 0.7 else ORDINARY_HALF_LIFE
        if "auto-session" in tags_for(row):
            half_life = HANDOFF_HALF_LIFE
        value *= math.exp2(-(now - last - GRACE) / half_life)
    return round(value, 2)


def fact(row: dict) -> tuple[str, str] | None:
    """仅解析单行、单键的显式事实，不把自然语言中的数字变化推断为冲突。"""
    text = row["content"].strip()
    match = FACT.fullmatch(text) or CONFIG_UPDATE.fullmatch(text)
    if not match or not match[2].strip():
        return None
    return match[1].strip(), match[2].strip()


def priority(row: dict) -> tuple:
    """只信任管理员标注的来源等级。普通 Agent 无法通过自填标签冒充用户。"""
    labels = set(tags_for(row)) if row["agent"] == "admin" else set()
    rank = next(
        (
            weight
            for tag, weight in (("user-rule", 6), ("user-request", 5), ("verified", 4))
            if tag in labels
        ),
        1 if "inferred" in tags_for(row) else 2,
    )
    return rank, row["updated_at"], row["importance"], row["id"]


def classify(
    row: dict, previous: dict, now: int, project_time: int, policy: Policy, suggest: Callable[[str], str]
) -> Decision:
    """给一条记忆分类。私有内容的建议项目仅作元数据，不改变实际项目或共享层。"""
    value = score(row, now, project_time)
    item = Decision(
        row["id"],
        row["generation"],
        value,
        None,
        row["project"] or (suggest(row["content"]) if row["layer"] == "agent" else ""),
        json.dumps(tags_for(row), ensure_ascii=False),
    )
    if row["expires_at"] is not None and row["expires_at"] <= now:
        item.state = "expired"
    elif policy.archive_enabled and not protected(row) and row["layer"] != "session" and value < LOW_SCORE:
        since = previous.get("low_since") or now
        if max(row["updated_at"], row["last_accessed_at"] or 0) > since:
            since = now
        item.low_since = since
        if now - since >= policy.archive_days * DAY:
            item.state = "cold"
    return item


def group_facts(group: list[dict], items: dict[int, Decision], vectors: dict, policy: Policy) -> None:
    """同作者、同项目、同层、同会话内归并。向量接近本身不足以隐藏原文。"""
    leaders = {}
    for row in sorted(group, key=priority, reverse=True):
        mid = row["id"]
        item = items[mid]
        if protected(row) or row["layer"] == "session" or item.state != "active":
            continue
        parsed = fact(row)
        key = (("fact", parsed[0]) if parsed else ("literal", row["content"].strip()), row["expires_at"])
        if key not in leaders:
            leaders[key] = row
            continue
        leader = leaders[key]
        ref = leader["id"]
        equal = row["content"].strip() == leader["content"].strip()
        if not equal and parsed and fact(leader) != parsed:
            # 仅显式标注为单值配置的资料允许自动取代；无充分依据时双方降权。
            if not all("single-value" in tags_for(x) for x in (leader, row)):
                item.state = "disputed"
                items[ref].state = "disputed"
                continue
            reason = "replaced"
        elif equal or (
            parsed
            and mid in vectors
            and ref in vectors
            and distance(vectors[mid], vectors[ref]) <= MERGE_DISTANCE
        ):
            reason = "merged"
        else:
            continue
        if policy.merge_enabled:
            item.state = reason
            item.target = ref
            item.target_generation = leader["generation"]


def distance(left: tuple, right: tuple) -> float:
    """以归一化 BGE 向量计算余弦距离。"""
    return 1 - math.fsum(a * b for a, b in zip(left, right))


def analyze_vectors(rows: list[dict], items: dict[int, Decision], vectors: dict) -> None:
    """抽取代表性项目片段，选择最近的相似项。摘要只引用共享项目内的有效资料。"""
    projects = defaultdict(list)
    scopes = defaultdict(list)
    for row in rows:
        mid = row["id"]
        if items[mid].state != "active" or mid not in vectors:
            continue
        if row["layer"] == "project" and row["project"] and "auto-session" not in tags_for(row):
            projects[row["project"]].append(row)
        scopes[(row["layer"], row["project"], row["agent"], row["session_id"])].append(mid)
    for ids in scopes.values():
        # 在有限时间窗口内比较，避免导入大量数据时形成无界两两计算。
        for i, mid in enumerate(ids):
            candidates = ids[max(0, i - WINDOW_SIZE) : i] + ids[i + 1 : i + WINDOW_SIZE + 1]
            if candidates:
                dist, similar = min((distance(vectors[mid], vectors[x]), x) for x in candidates)
                if dist <= SIMILAR_DISTANCE:
                    items[mid].similar = similar
    for group in projects.values():
        center = tuple(math.fsum(axis) / len(group) for axis in zip(*(vectors[r["id"]] for r in group)))

        def relevance(row: dict, centroid: tuple = center) -> float:
            """结合价值分与中心向量，优先选择能代表当前项目的记忆。"""
            mid = row["id"]
            return items[mid].value / 100 + 1 - distance(vectors[mid], centroid)

        chosen = []
        for row in sorted(group, key=relevance, reverse=True):
            mid = row["id"]
            if any(distance(vectors[mid], vectors[other]) < MERGE_DISTANCE for other in chosen):
                continue
            chosen.append(mid)
            items[mid].position = len(chosen)
            content = row["content"]
            items[mid].excerpt = content[:MAX_EXCERPT] + ("…" if len(content) > MAX_EXCERPT else "")
            if len(chosen) >= BRIEF_SIZE:
                break


def plan(
    rows: list[dict], previous: dict, policy: Policy, now: int, suggest: Callable[[str], str], deep: bool
) -> dict[int, Decision]:
    """按可见范围计算整理计划。调用方负责提交前校验输入快照。"""
    latest = defaultdict(int)
    groups = defaultdict(list)
    vectors = {}
    for r in rows:
        if r["layer"] == "project" and (r["expires_at"] is None or r["expires_at"] > now):
            latest[r["project"]] = max(latest[r["project"]], r["updated_at"])
        groups[(r["layer"], r["project"], r["agent"], r["session_id"])].append(r)
        if r["embedding"] is not None:
            vectors[r["id"]] = VECTOR.unpack(r["embedding"])
    items = {}
    for r in rows:
        old = previous.get((r["id"], r["generation"]), {})
        item = classify(r, old, now, latest[r["project"]], policy, suggest)
        if not deep and item.state == "active" and "auto-session" not in tags_for(r):
            item.excerpt = old.get("excerpt", "")
            item.position = old.get("position", 0)
            item.similar = old.get("similar")
        items[r["id"]] = item
    for group in groups.values():
        group_facts(group, items, vectors, policy)
    # 小时任务继承上批摘要时，冲突和被取代条目必须立即退出，不能等到次日深度整理。
    for item in items.values():
        if item.state != "active":
            item.excerpt = ""
            item.position = 0
            item.similar = None
        elif item.similar is not None:
            neighbor = items.get(item.similar)
            if not neighbor or neighbor.state != "active":
                item.similar = None
    if deep:
        analyze_vectors(rows, items, vectors)
    return items
