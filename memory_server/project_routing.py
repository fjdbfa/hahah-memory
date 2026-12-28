"""用现有离线模型复核项目主题。候选和写入权限由调用方校验。"""
from functools import lru_cache
import re

from memory_semantics import unit

PERSONAL = "codex-local-personal"
PROFILES = {
    "codex-local-kb95598": (
        "95598 知识库小助手，PortalAssistant 的启动配置、Nacos 联调、检索接口和渠道地域筛选",
        "知识库小助手如何上传对话附件，私有云 405 授权下载，fileIds、FileUrl 与 ADP 工作流",
        "知识库业务服务的小助手、知识检索、采编管理、渠道地域参数、MyBatis 分页和测试库",
    ),
    "shared-memory": (
        "Hahah 项目记忆系统的项目空间、自动记忆入库、摘要分类、独立会话和隐私隔离",
        "共享记忆管理后台实时刷新、长轮询、恢复连接、文件记忆列表和回收站管理",
        "多 Agent 记忆管理，MCP 钩子、附件索引、向量检索、重要度和项目归类",
    ),
    PERSONAL: (
        "个人安排、周末家庭生活、旅行清单、购物预算、阅读和饮食习惯",
        "个人学习笔记、私人想法、时间安排、日常偏好和没有决定归属的事项",
        "会议安排、一般软件设计讨论、未确认是哪个项目的需求、比较不同项目",
    ),
}
ALIASES = {
    "codex-local-kb95598": ("9598知识库", "9598 知识库", "95598", "kb95598", "portalassistant"),
    "shared-memory": ("hahah memory", "hahah", "记忆管理器", "记忆工作台"),
}
PERSONAL_SUBJECT = re.compile(r"个人(?:预算|安排|偏好|计划|日程)|购物|旅行清单|家人|周末|下班后|私事")
INCIDENTAL = re.compile(r"(?:顺带|顺便|仅提到|曾用|曾经用|借鉴|参考过|类似于)")


@lru_cache(maxsize=4)
def profile_vectors(encoder):
    """缓存固定语义原型。模型离线时返回空结果，调用方后续可重试。"""
    samples = [sample for phrases in PROFILES.values() for sample in phrases]
    vectors = encoder.embed(samples)
    if len(vectors) != len(samples):
        raise ValueError("本地项目模型不可用")
    profiles = {}
    start = 0
    for project, phrases in PROFILES.items():
        end = start + len(phrases)
        profiles[project] = [unit(vector) for vector in vectors[start:end]]
        start = end
    return profiles


def route_lines(encoder, lines, allowed):
    """先识别歧义和个人主题，再要求项目相似度、类别间距同时达标。"""
    if not lines:
        return []
    try:
        profiles = profile_vectors(encoder)
        vectors = encoder.embed([text for text, _ in lines])
    except (ValueError, RuntimeError, OSError):
        vectors = []
    result = []
    for index, (text, previous) in enumerate(lines):
        normalized = text.casefold()
        mentioned = {p for p, aliases in ALIASES.items() if any(a in normalized for a in aliases)}
        if PERSONAL_SUBJECT.search(text) or len(mentioned) > 1:
            result.append(PERSONAL)
            continue
        # 新登记项目仍可由自己的明确名称命中，向量不会把它重归入某个旧项目。
        if previous != PERSONAL and previous not in ALIASES:
            result.append(PERSONAL if INCIDENTAL.search(text) else previous)
            continue
        if len(vectors) != len(lines):
            result.append(PERSONAL)
            continue
        point = unit(vectors[index])
        scores = sorted(
            ((max(sum(x * y for x, y in zip(point, ref, strict=True)) for ref in refs), p)
             for p, refs in profiles.items() if p == PERSONAL or p in allowed),
            reverse=True,
        )
        score, winner = scores[0]
        gap = score - scores[1][0] if len(scores) > 1 else 0
        if winner == PERSONAL or INCIDENTAL.search(text) or (mentioned and winner not in mentioned):
            result.append(PERSONAL)
        elif previous == winner and score >= 0.48 and gap >= 0.035:
            result.append(winner)
        elif not mentioned and score >= 0.54 and gap >= 0.075:
            result.append(winner)
        else:
            result.append(PERSONAL)
    return result
