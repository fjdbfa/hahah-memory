"""用现有离线模型复核项目主题。候选和写入权限由调用方校验。"""
import re
import unicodedata
from collections import Counter
from functools import lru_cache

from hook_summary import RESULT, fit_summary, main_evidence, semantic_candidate_line, short_outcome
from memory_semantics import unit

from .assessment import PERSONAL_PREFERENCE, SENSITIVE_VALUE, private_intent
from .errors import require
from .turn_details import DELIVERY_EXAMPLES, is_delivery_detail, independent_context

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
# “没有提及项目名称”描述输入缺少线索，不等于把一个真实项目当作旁述。
# 先处理真实名称及权限，只有完全未点名的行才排除这类否定表达。
_MISSING_NAME = re.compile(r"(?:未|没有|不)(?:明确|直接|显式)?提(?:到|及)项目名(?:称)?")
# 纯数字也可能是数量、订单号或电话，只有紧邻工程语境才能当作项目简称。
NUMBER_CONTEXT = re.compile(
    r"^(?:项目|知识库|小助手|服务|接口|联调|网关|后端|前端|开发|生产|测试|发布|部署|升级|"
    r"修复|已(?:完成|上线|部署|修复|更新|支持|切换)|的(?:项目|接口|测试|部署|配置|知识库))"
)
MAIN_SUBJECT = re.compile(r"(?:本轮|本次|这次)?(?:主项目|主线|主要任务|主要工作|主要(?:处理|修复|升级|更新)|重点(?:是|为))")
OTHER_WORK = re.compile(
    r"(?:另一个(?:独立)?|其他|其它|别的|无关的?|未命名)(?:项目|工程|系统|服务)|项目未定|项目不明|归属未定"
)
UNKNOWN_OWNER = re.compile(r"(?:计划|建议|准备|假设|如果).{0,10}讨论.{0,32}(?:过滤|脱敏|拦截)|(?:项目|归属)(?:还|尚|暂)?(?:不明|待定|未确认|待确认|不确定|未确定|没确定|没有确定|没定)|不确定归属|未确定归属")
# 未点名的演示和教材不是项目成果，须在逐行向量分类和明细关联之前排除。
ILLUSTRATION = re.compile(r"演示(?:如何|讲解|说明)|(?:培训|教学|教程|讲解).{0,12}(?:示范|如何|怎么|示例)|仅作演示")
PERSONAL_CONTEXT = re.compile(
    r"个人(?:学习|出行|阅读|消费|账单|目标|笔记|网站|网盘|文件|电脑|服务器|相册)|私人|家里|家庭|"
    r"我的(?:行程|日历|计划|预算|照片|相册|手机|网盘|网站|博客|电脑)|"
    r"旅行计划|旅游计划|读书清单|个人博客|个人主页|私人日记|个人生活"
)
# 仅使用有辨识度的组合。单独出现“接口、部署、测试”等通用词不能推翻主项目。
DOMAIN_HINTS = {
    "shared-memory": re.compile(
        r"自动记忆|记忆(?:入库|归类|钩子|管理|共享)|文件记忆|(?:项目|归类|入库).{0,28}个人记忆|"
        r"(?:记忆|摘要).{0,16}(?:自动归类|自动入库|交接|重要度)"
    ),
    "codex-local-kb95598": re.compile(
        r"知识库小助手|portal-assistant-ins|(?:小助手|知识检索).{0,24}nacos|nacos.{0,24}(?:小助手|知识检索)|"
        r"(?:fileids|fileurl|私有云附件).{0,30}adp|adp.{0,30}(?:fileids|fileurl|私有云附件)"
    ),
}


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
            UNION SELECT project,label FROM managed_project_spaces WHERE project IN ({marks})""",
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


def _paired_project(matches, i, clause):
    """并列词本身不能证明数字是项目，另一侧必须有明确的非数字项目名称。"""
    for other in (i - 1, i + 1):
        if 0 <= other < len(matches) and not matches[other][0].isdigit():
            left, right = sorted((i, other))
            if clause[matches[left].end():matches[right].start()].strip() in {"和", "与", "及", "、"}:
                return True
    return False


def named_topic(text, previous, allowed, index):
    """返回唯一且可写的主题，明确歧义返回个人，只有无名称证据时才交给向量。"""
    pattern, owners = index
    if PERSONAL_SUBJECT.search(text):
        return PERSONAL
    topics = set()
    mentioned = False
    for clause in CLAUSE.split(text):
        matches = list(pattern.finditer(clause))
        for i, match in enumerate(matches):
            mentioned = True
            before, after = clause[:match.start()], clause[match.end():].strip()
            if INCIDENTAL.search(before) or REFERENCE_TAIL.search(after):
                continue
            if match[0].isdigit() and not NUMBER_CONTEXT.search(after) and not _paired_project(matches, i, clause):
                continue
            topics.update(owners[match[0]])
    if mentioned:
        if len(topics) != 1:
            return PERSONAL
        target = next(iter(topics))
        return target if target in allowed else PERSONAL
    if INCIDENTAL.search(_MISSING_NAME.sub("", text)):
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


@lru_cache(maxsize=4)
def detail_vectors(encoder):
    """只缓存固定示例。用户摘要继续使用逐行判断时已经算出的向量。"""
    vectors = encoder.embed(list(DELIVERY_EXAMPLES))
    if len(vectors) != len(DELIVERY_EXAMPLES):
        raise ValueError("本地工程明细模型不可用")
    return tuple(unit(vector) for vector in vectors)


def similarity(point, refs):
    return max(sum(x * y for x, y in zip(point, ref, strict=True)) for ref in refs)


@lru_cache(maxsize=4)
def independent_vectors(encoder):
    """只缓存固定反例，防止日常记录或一般讲解借用工程上下文。"""
    examples = [
        "今天整理了我的读书记录和书单，没有新增书目。",
        "这只是一般性的技术原理介绍，不涉及工程改动。",
        "仅仅讲解配置的工作方式，代码没有任何变动。",
        "复盘私人生活和日常安排，整理照片、消费记录和出行日程。",
    ]
    vectors = encoder.embed(examples)
    if len(vectors) != len(examples):
        raise ValueError("独立话题向量不可用")
    return tuple(unit(vector) for vector in vectors)


def turn_destination(encoder, text, point, scores, main, allowed):
    """主项目已确认时，只有独立主题的强证据才拆分，禁止向无权项目写入。"""
    if independent_context(text):
        return PERSONAL, False
    # 比较所有已知主题，防止无权或归档项目的内容被转给主项目。
    ranked = sorted(((value, key) for key, value in scores.items()), reverse=True)
    score, winner = ranked[0]
    gap = score - ranked[1][0] if len(ranked) > 1 else 0
    if winner != main and score >= 0.65 and gap >= 0.08:
        return (winner if winner in allowed else PERSONAL), False
    try:
        independent = similarity(point, independent_vectors(encoder))
        engineering = similarity(point, detail_vectors(encoder))
    except (ValueError, RuntimeError, OSError):
        return PERSONAL, False
    if independent >= 0.68 and independent - engineering >= 0.055:
        return PERSONAL, False
    return main, True


def vector_decisions(encoder, lines, allowed, main=None):
    """有主项目时识别例外，否则逐行找归属。模型不可用的未判定内容仍保留私有。"""
    if not lines:
        return []
    fallback = [(PERSONAL, False)] * len(lines)
    try:
        profiles = profile_vectors(encoder)
        batch = [text for text, _ in lines]
        vectors = encoder.embed(batch)
    except (ValueError, RuntimeError, OSError):
        return fallback
    if len(vectors) != len(batch):
        return fallback
    result = []
    for (text, previous), vector in zip(lines, vectors, strict=True):
        point = unit(vector)
        by_project = {project: similarity(point, refs) for project, refs in profiles.items()}
        if main in allowed and main != PERSONAL:
            result.append(turn_destination(encoder, text, point, by_project, main, allowed))
            continue
        scores = sorted(
            ((value, p) for p, value in by_project.items() if p == PERSONAL or p in allowed),
            reverse=True,
        )
        score, winner = scores[0]
        gap = score - scores[1][0] if len(scores) > 1 else 0
        if winner != PERSONAL and (
            (previous == winner and score >= 0.48 and gap >= 0.035) or (score >= 0.54 and gap >= 0.075)
        ):
            result.append((winner, False))
        else:
            result.append((PERSONAL, False))
    return result


def primary_topic(texts, topics):
    """汇总整轮明确点名的独立陈述。主次冲突或票数不占多数时，不给通用明细猜项目。"""
    votes = Counter()
    focus = set()
    for text, topic in set(zip(texts, topics, strict=True)):
        if topic in (None, PERSONAL):
            continue
        votes[topic] += 1
        if MAIN_SUBJECT.search(main_evidence(text)):
            focus.add(topic)
    if focus:
        return next(iter(focus)) if len(focus) == 1 else None
    if votes:
        winner, count = votes.most_common(1)[0]
        if count * 2 > votes.total():
            return winner
    return None


def domain_topic(text, allowed):
    """判断没有直接点名、但业务术语足以区分项目的一行。不得把无权项目转给主项目。"""
    matches = [project for project, pattern in DOMAIN_HINTS.items() if pattern.search(text)]
    if not matches:
        return None
    if len(matches) != 1 or matches[0] not in allowed:
        return PERSONAL
    return matches[0]


def turn_topics(encoder, lines, texts, named, allowed, hint=None):
    """在同轮内先定主题，再处理逐行例外。通用结果只跟随主项目，不参与投票或独立向量猜测。"""
    main = primary_topic(texts, named)
    topics = list(named)
    details = []
    contextual = set()
    pending = []
    for i, text in enumerate(texts):
        if topics[i] is not None:
            continue
        if OTHER_WORK.search(text) or ILLUSTRATION.search(text):
            topics[i] = PERSONAL
            continue
        topics[i] = domain_topic(text, allowed)
        if topics[i] is not None:
            contextual.add(i)
        # 先区分产品的归类规则说明和无归属的通用进展，后者不能借用主项目。
        elif UNKNOWN_OWNER.search(text):
            topics[i] = PERSONAL
        elif is_delivery_detail(text):
            details.append(i)
        else:
            pending.append(i)

    # 无任何项目点名时，先看业务特征。仍无依据才用整轮的有效业务内容复核逐行向量。
    no_names = not any(topic not in (None, PERSONAL) for topic in named)
    if no_names:
        main = primary_topic(texts, topics)
        # 回复里被摘要过滤的标题或表格只补足缺失的主项目，不能覆盖正文证据或改变个人行。
        if not contextual and isinstance(hint, str) and hint != PERSONAL and hint in allowed:
            main = hint
    batch = [lines[i] for i in pending]
    check_turn = no_names and main is None and bool(details) and bool(pending)
    if check_turn and len(pending) > 1:
        batch.append(("\n".join(sorted(texts[i] for i in pending)), PERSONAL))
    inferred = vector_decisions(encoder, batch, allowed, main)
    for i, (project, follows_main) in zip(pending, inferred[:len(pending)], strict=True):
        topics[i] = project
        if follows_main:
            contextual.add(i)
    if check_turn:
        projects = set(topics) - {None, PERSONAL}
        if len(projects) == 1 and inferred[-1][0] in projects:
            main = inferred[-1][0]
    for i in details:
        topics[i] = main or PERSONAL
    return topics, contextual.union(details)


# 去掉通用交付用语后比较主题。两轮都说“已通过测试”不能证明是同一个功能。
_GENERIC = re.compile(
    r"上线|升级|发布|推送|提交|部署|同步|已完成|完成|已通过|已更新|更新|验证|通过|校验|核验|"
    r"回归|测试|成功|已修复|修复|已调整|调整|检查|远端|本地|线上|本次|本轮|默认|支持|"
    r"项目|服务|功能|配置|代码|仓库|版本|github|gitlab|origin|main"
)
_CONTINUATION = re.compile(r"继续|沿用|上轮|上一轮|上次|刚才|本次改动|这次改动|已调整|已改为|已优化")


def topic_terms(text):
    """中文取相邻双字，英文取完整词，忽略数字与标点以免版本号造成误命中。"""
    words = re.findall(r"[a-z][a-z0-9_-]{2,}|[\u4e00-\u9fff]{2,}", _GENERIC.sub(" ", text))
    terms = set()
    for word in words:
        if word.isascii():
            terms.add(word)
        else:
            terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


def followup_lines(encoder, texts, named, index, previous):
    """只有有交付或延续信号、内容相近的技术行可以借用上一轮。模型离线时保守放弃。"""
    if any(index[0].search(t) or OTHER_WORK.search(t) or UNKNOWN_OWNER.search(t)
           or ILLUSTRATION.search(t) or any(pattern.search(t) for pattern in DOMAIN_HINTS.values())
           for t in texts):
        return set()
    eligible = [i for i, t in enumerate(texts) if named[i] is None and not independent_context(t)
                and not SENSITIVE_VALUE.search(t)]
    details = {i for i in eligible if is_delivery_detail(texts[i])}
    if not details and not any(_CONTINUATION.search(texts[i]) for i in eligible):
        return set()
    prior = normalize_name(previous["content"])
    terms = topic_terms(prior)
    linked = [i for i in eligible if topic_terms(texts[i]) & terms]
    if not linked:
        return set()
    try:
        vectors = encoder.embed([prior, *(texts[i] for i in linked)])
        if len(vectors) != len(linked) + 1:
            return set()
        reference = unit(vectors[0])
        related = {i for i, vector in zip(linked, vectors[1:], strict=True)
                   if similarity(unit(vector), [reference]) >= 0.65}
    except (ValueError, RuntimeError, OSError):
        return set()
    return related | details if related else set()


def classify_lines(encoder, lines, allowed, extra_names=None, *, same_turn=False, hint=None, previous=None,
                   blocked=()):
    """客户端仅提交已过滤的摘要。独立样本使用逐行归类，真实同轮投递共用主项目。"""
    index = name_index(extra_names or {})
    texts = [normalize_name(text) for text, _ in lines]
    named = []
    recognizable = allowed | set(blocked)
    for text, (_, proposed) in zip(texts, lines, strict=True):
        if same_turn and (
            private_intent(text) or PERSONAL_PREFERENCE.search(text) or PERSONAL_CONTEXT.search(text)
        ):
            named.append(PERSONAL)
        else:
            choice = named_topic(text, proposed, recognizable, index)
            if same_turn and proposed in blocked and choice is None:
                choice = proposed
            named.append(choice)

    inherited = set()
    if same_turn:
        topics, contextual = turn_topics(encoder, lines, texts, named, allowed, hint)
        # 显式点名、同轮强线索、独立主题优先，既有项目判断不被历史覆盖。
        if (previous and not hint and previous["project"] in allowed
                and previous["project"] != PERSONAL and all(topic == PERSONAL for topic in topics)):
            inherited = followup_lines(encoder, texts, named, index, previous)
            for i in inherited:
                topics[i] = previous["project"]
    else:
        pending = [line for line, topic in zip(lines, named, strict=True) if topic is None]
        inferred = (project for project, _ in vector_decisions(encoder, pending, allowed))
        topics = [next(inferred) if topic is None else topic for topic in named]
        contextual = set()

    results = []
    for i, project in enumerate(topics):
        if project == PERSONAL:
            reason = "route-personal"
        elif i in inherited:
            reason = "route-followup"
        elif named[i] is not None:
            reason = "route-name"
        elif i in contextual:
            reason = "route-turn"
        else:
            reason = "route-vector"
        results.append((project, reason))
    return results


def route_lines(encoder, lines, allowed):
    """供独立评测复用线上规则，不关联不同样本。"""
    return [project for project, _ in classify_lines(encoder, lines, allowed)]


@lru_cache(maxsize=4)
def summary_examples(encoder):
    """只缓存固定正反例，不缓存用户文本。"""
    outcomes = [
        "隐私隔离仍然生效，敏感信息被过滤。",
        "日志里的身份字段不再明文展示。",
        "接口响应更快了。", "重复请求只执行一次。", "缓存命中率提升。",
        "索引可用。", "请求超时后会再次尝试。",
    ]
    labels = ["接口测试结果。", "数据库配置概览。", "日志和缓存。", "项目权限说明。", "接下来看看接口。"]
    vectors = encoder.embed(outcomes + labels)
    if len(vectors) != len(outcomes) + len(labels):
        raise ValueError("摘要向量不可用")
    refs = tuple(unit(v) for v in vectors)
    return refs[:len(outcomes)], refs[len(outcomes):]


def select_outcomes(encoder, pieces):
    """批量复核简短技术陈述。模型不可用时不凭技术名词单独推断成果。"""
    candidates = [i for i, (line, _) in enumerate(pieces)
                  if len(line) < 25 and semantic_candidate_line(line) and not RESULT.search(line)
                  and not re.search(r"[，,；;]", line)]
    if not candidates:
        return pieces
    keep = {i for i in candidates if short_outcome(pieces[i][0])}
    try:
        outcomes, labels = summary_examples(encoder)
        vectors = encoder.embed([pieces[i][0] for i in candidates])
        for i, vector in zip(candidates, vectors, strict=True):
            point = unit(vector)
            score = similarity(point, outcomes)
            title = similarity(point, labels)
            if score >= 0.53 and score > title + 0.025:
                keep.add(i)
            elif title > score + 0.08:
                keep.discard(i)
    except (ValueError, RuntimeError, OSError):
        keep = {i for i in candidates if short_outcome(pieces[i][0])}
    rejected = set(candidates) - keep
    return [piece for i, piece in enumerate(pieces) if i not in rejected]


def ordered_pieces(targets, line_order):
    """按客户端行序还原过滤后的完整摘要，私有与普通归类共用相同校验。"""
    pieces = [
        (line, project) for project, (text, _, _) in targets.items()
        for line in text.splitlines()
    ]
    # 只接受完整排列，位置基于已过滤的摘要。旧客户端不带行序时保持原行为。
    if line_order is not None:
        require(isinstance(line_order, list) and len(line_order) == len(pieces)
                and all(type(i) is int for i in line_order)
                and sorted(line_order) == list(range(len(pieces))), "摘要行序无效")
        pieces = [piece for _, piece in sorted(zip(line_order, pieces, strict=True))]
    return pieces


def route_turn(c, user, encoder, targets, candidates, archived, *, hint=None, previous=None,
               line_order=None, order=None):
    """对单轮已过滤摘要生成分组计划。保留逐行目的地以便重试时按原顺序重新合并。"""
    allowed = {p for p in candidates if isinstance(p, str) and user.writable(p) and p not in archived}
    pieces = ordered_pieces(targets, line_order)
    pieces = select_outcomes(encoder, pieces)
    known = {p for p in candidates if isinstance(p, str)} | set(targets)
    blocked = {p for p in known if p in archived or not user.writable(p)}
    names = project_names(c, user.name, allowed | blocked, targets)
    decisions = classify_lines(encoder, pieces, allowed, names, same_turn=True, hint=hint,
                               previous=previous, blocked=blocked)
    groups = {}
    reasons = {}
    # 客户端可能打乱分组顺序。归类依据按固定优先级合并，避免同一轮出现不同标签。
    priority = {"route-personal": 0, "route-vector": 1, "route-name": 2, "route-turn": 3,
                "route-followup": 4, "route-archived": 5}
    for (line, proposed), (destination, reason) in zip(pieces, decisions, strict=True):
        if not user.writable(proposed) or not user.writable(destination):
            destination, reason = PERSONAL, "route-personal"
        elif proposed in archived or destination in archived:
            destination, reason = PERSONAL, "route-archived"
        if order is not None:
            order.append(destination)
        groups.setdefault(destination, []).append(line)
        if destination not in reasons or priority[reason] > priority[reasons[destination]]:
            reasons[destination] = reason
    labels = {target: label for target, (_, label, _) in targets.items()}
    return {
        project: ("\n".join(lines) if order is not None else fit_summary(lines), labels.get(project), reasons[project])
        for project, lines in groups.items()
    }
