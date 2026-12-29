"""用现有离线模型复核项目主题。候选和写入权限由调用方校验。"""
import re
import unicodedata
from functools import lru_cache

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
    "codex-local-kb95598": (
        "9598知识库", "9598 知识库", "9598项目", "9598 项目", "9598", "95598", "kb95598",
        "portalassistant", "405 私有云小助手", "私有云小助手",
    ),
    "shared-memory": ("hahah memory", "hahah", "hahah 记忆管理", "记忆管理器", "记忆工作台", "shared-memory"),
}
PERSONAL_SUBJECT = re.compile(
    r"个人(?:预算|安排|偏好|计划|日程|开支|生活)|购物|旅行清单|家人|周末|下班后|私事|私人(?:计划|安排)|生活安排"
)
# 限定在提及项目的分句内，避免“主项目已上线，顺便提到另一个项目”丢掉真正的主语。
CLAUSE = re.compile(r"[。！？；，,;\n]|(?=但这次|而是|本次主要|实际项目是)")
INCIDENTAL = re.compile(
    r"顺带|顺便|随口|附带|顺手|捎带|提(?:到|及|过|了下|了一下)|曾(?:经)?用|用过|参考|借鉴|类似(?:于)?|"
    r"仿照|参照|举例|例如|比如|来自|看了(?:一眼|一下)|无关|不属于|不涉及|不是|并非|"
    r"仅作|对比|比较|对照|in passing|mention(?:ed|ing)?|inspired by|similar to|for example"
)
REFERENCE_TAIL = re.compile(
    r"^(?:项目|的(?:界面|方案|样式|设计|文档|截图|代码|做法|页面))?\s*"
    r"(?:(?:只是|仅是|仅供|仅作为?|只作为?|作为|用作|仅为|是个|是)\s*(?:用来)?(?:参考|例子|示例|对照|举例|参照)|"
    r"(?:仅|只是|只|是)?被?(?:顺便|顺带|提到|提及)|为例|作参考|无关|不相关|不涉及|没有改动|未改动)"
)
# 纯数字也可能是数量、订单号或电话，只有紧邻工程语境才能当作项目简称。
NUMBER_CONTEXT = re.compile(
    r"^(?:项目|知识库|小助手|服务|接口|联调|网关|后端|前端|开发|生产|测试|发布|部署|升级|"
    r"修复|已(?:完成|上线|部署|修复|更新|支持|切换)|的(?:项目|接口|测试|部署|配置|知识库))"
)
# 仅在单一主题的同一轮内承接明确的技术明细，不让任意邻行继承项目的共享范围。
DETAIL = re.compile(
    r"^(?:使用\s*\d+\s*(?:个|条|组)?\s*(?:合成|测试|评测)样本|"
    r"(?:最终|继续)(?:保留|采用|使用).{0,40}(?:模型|检索|索引|服务端|架构|推理)|"
    r"(?:自动整理|向量索引|管理界面|自动入库|回归测试)(?:已|升级|优化|修复|测试|通过))", re.I
)


def normalize_name(text):
    """统一大小写、全半角和空格，英文项目名仍需按完整单词匹配。"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def project_names(c, owner, allowed, targets):
    """只读取当前作者登记的桌面名称和管理员命名，不扩大本轮可写候选。"""
    names = {}
    if not allowed:
        return names
    marks = ",".join("?" for _ in allowed)
    rows = c.execute(
        f"""SELECT project,label FROM desktop_project_names WHERE owner=? AND project IN ({marks})
            UNION SELECT project,label FROM managed_project_spaces WHERE archived=0 AND project IN ({marks})""",
        [owner, *allowed, *allowed],
    )
    for project, label in rows:
        names.setdefault(project, set()).add(label)
    for project, (_, label, _) in targets.items():
        if label and project in allowed:
            names.setdefault(project, set()).add(label)
    return names


def name_index(extra):
    """相同名称保留所有归属，重名时不能按字典顺序猜项目。"""
    owners = {}
    for source in (ALIASES, extra):
        for project, labels in source.items():
            for label in labels:
                name = normalize_name(label)
                if project != PERSONAL and (len(name) >= 4 or re.search(r"[\u4e00-\u9fff]{2}", name)):
                    owners.setdefault(name, set()).add(project)
    # 先匹配完整名称，避免一个项目的简称截走另一个项目的全称。
    alternatives = "|".join(re.escape(k) for k in sorted(owners, key=lambda s: (-len(s), s)))
    return re.compile(r"(?<![a-z0-9_])(?:" + alternatives + r")(?![a-z0-9_])"), owners


def named_topic(text, previous, allowed, index):
    """返回唯一且可写的主题，明确歧义返回个人，只有无名称证据时才交给向量。"""
    pattern, owners = index
    if PERSONAL_SUBJECT.search(text):
        return PERSONAL
    topics = set()
    mentioned = False
    for clause in CLAUSE.split(text):
        for match in pattern.finditer(clause):
            mentioned = True
            before, after = clause[:match.start()], clause[match.end():].strip()
            if INCIDENTAL.search(before) or REFERENCE_TAIL.search(after):
                continue
            if match[0].isdigit() and not (
                NUMBER_CONTEXT.search(after)
                or re.search(r"(?:和|与|及|、)\s*$", before)
                or re.match(r"^(?:和|与|及|、)", after)
            ):
                continue
            topics.update(owners[match[0]])
    if mentioned:
        if len(topics) != 1:
            return PERSONAL
        target = next(iter(topics))
        return target if target in allowed else PERSONAL
    if INCIDENTAL.search(text):
        return PERSONAL
    # 首次登记或客户端自定义简称可能只有客户端能识别。仍需检查本轮候选和侧面引用。
    if previous != PERSONAL and previous not in ALIASES:
        if re.search(r"仅供参考|作(?:为)?(?:例子|参考)|只是(?:示例|举例)|无关|为例", text):
            return PERSONAL
        return previous if previous in allowed else PERSONAL
    return None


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


def vector_topics(encoder, lines, allowed):
    """只为无明确项目名的摘要编码。缺模型或置信度不足时保留私有。"""
    if not lines:
        return []
    fallback = [PERSONAL] * len(lines)
    try:
        profiles = profile_vectors(encoder)
        vectors = encoder.embed([text for text, _ in lines])
    except (ValueError, RuntimeError, OSError):
        return fallback
    if len(vectors) != len(lines):
        return fallback
    result = []
    for (_, previous), vector in zip(lines, vectors, strict=True):
        point = unit(vector)
        scores = sorted(
            ((max(sum(x * y for x, y in zip(point, ref, strict=True)) for ref in refs), p)
             for p, refs in profiles.items() if p == PERSONAL or p in allowed),
            reverse=True,
        )
        score, winner = scores[0]
        gap = score - scores[1][0] if len(scores) > 1 else 0
        if winner != PERSONAL and (
            (previous == winner and score >= 0.48 and gap >= 0.035) or (score >= 0.54 and gap >= 0.075)
        ):
            result.append(winner)
        else:
            result.append(PERSONAL)
    return result


def classify_lines(encoder, lines, allowed, extra_names=None, *, same_turn=False):
    """返回每行的归属及判断依据。批量独立评测不可共享主题，只有同轮摘要能承接明细。"""
    index = name_index(extra_names or {})
    topics = [named_topic(normalize_name(text), previous, allowed, index) for text, previous in lines]
    explicit = set(topics) - {PERSONAL, None}
    if same_turn and len(explicit) == 1:
        project = next(iter(explicit))
        for i, (text, previous) in enumerate(lines):
            if (
                topics[i] is None
                and previous == PERSONAL
                and project in topics[:i]
                and DETAIL.match(text)
                and not re.search(r"个人|私人|另一个|其他项目|我的|另外", text)
            ):
                topics[i] = project
    pending = [line for line, topic in zip(lines, topics, strict=True) if topic is None]
    inferred = iter(vector_topics(encoder, pending, allowed))
    results = []
    for topic in topics:
        destination = next(inferred) if topic is None else topic
        reason = "route-name" if topic is not None else "route-vector"
        results.append((destination, "route-personal" if destination == PERSONAL else reason))
    return results


def route_lines(encoder, lines, allowed):
    """供独立评测复用线上规则，不关联不同样本。"""
    return [project for project, _ in classify_lines(encoder, lines, allowed)]
