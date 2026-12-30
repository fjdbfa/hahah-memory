"""入库默认值和管理页建议共用的纯规则。只接收文本、标签和可选语义类别。"""

import re

from .milestones import milestone_reason

HIGH_IMPORTANCE = 0.85
KEEP_TAGS = frozenset({"keep", "长期保留", "永久保留", "核心规则", "用户规则", "user-rule"})

# 仅在当前进程判断。返回固定原因，禁止将命中的个人信息复制到标签或日志。
PRIVATE_TAGS = frozenset({"private", "personal", "私有", "隐私", "仅自己可见", "个人信息"})
PREFERENCE_TAGS = frozenset({"个人偏好", "用户偏好"})
DECISION_TAGS = frozenset({"架构决策", "开发规范", "重要", "important"})
PRIVATE_INTENT = re.compile(
    r"(?:只|仅)(?:限)?(?:我|本人|自己|作者|个人)(?:可见|查看|使用|保留|知道)"
    r"|(?:不要|不得|禁止|不可|不允许|请勿)(?:对外|在项目中|向他人)?(?:共享|分享|公开|转发)"
    r"|个人(?:笔记|隐私|信息|资料)|私人(?:笔记|信息|事项)|家庭住址|我的(?:住址|电话|邮箱|账号)|请保密"
    r"|(?:设为|标记为|作为|保持)(?:作者)?私有|私密笔记"
    r"|(?:我的|本人的?|家里|自家).{0,8}(?:工资|收入|房贷|病历|体检|就诊|住院|快递|收件|孩子|父母|伴侣)"
    r"|我.{0,6}(?:要还|带|陪|接送|预约|给).{0,6}(?:房贷|孩子|父母|伴侣|医生|家人)"
    r"|(?:别|不要|不许).{0,12}(?:发到群|告诉别人|写进.{0,8}(?:纪要|交接)|让其他人看到)"
    r"|\b(?:private note|personal only|for my eyes only|do not share|keep (?:this |it )?private)\b",
    re.IGNORECASE,
)
# 仅排除完整的防护机制陈述，不放宽含本人信息、附加内容或保密要求的行。
_PROTECTION = re.compile(
    r"(?:继续|仍然)?(?:保留|维持|启用|加强|支持)个人隐私隔离(?:机制)?"
    r"(?:[和及与、](?:敏感信息|敏感数据)(?:过滤|脱敏))?[。.]?"
)


def private_intent(text: str) -> bool:
    """逐行检查，防护机制说明不能抵消同轮其他行的隐私要求。"""
    return any(PRIVATE_INTENT.search(line) and not _PROTECTION.fullmatch(line.strip())
               for line in text.splitlines())


PERSONAL_PREFERENCE = re.compile(
    r"(?:个人|我的|用户)(?:长期)?偏好|(?:我|用户)(?:更|通常|一直)?(?:喜欢|习惯|偏好)"
    r"|(?:我希望|对我来说|我比较|我倾向).{0,16}(?:回答|回复|称呼|沟通|阅读|字体|配色)"
    r"|(?:今后|以后|始终).{0,12}(?:回复我|给我|称呼我)|\b(?:i prefer|my preferences?|user prefers)\b",
    re.IGNORECASE,
)
SENSITIVE_VALUE = re.compile(
    r"(?:密[钥码]|口令|令牌|身份证号?|银行卡号|手机号|password|api[_ -]?key|secret|access[_ -]?token)\s*[:：=]\s*\S+"
    r"|\bBearer\s+\S{8,}|-----BEGIN [\w ]*PRIVATE KEY-----"
    r"|(?<!\d)1[3-9]\d{9}(?!\d)|(?<!\d)\d{17}[\dXx](?!\d)|[\w.+-]@[\w.-]{1,128}\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
LONG_TERM_RULE = re.compile(
    r"长期(?:有效|保留|遵守)|永久(?:保存|保留|执行)|强制(?:要求|规则|规范)|"
    r"必须|务必|禁止|不得|严禁|始终|一律|重要记忆|\b(?:must not|mandatory|always use|never allow)\b",
    re.IGNORECASE,
)
DECISION = re.compile(
    r"架构决策|技术选型|编码规范|开发规范|接口契约|安全基线|(?:决定|确定|统一|约定)(?:采用|使用|改用|沿用)"
    r"|\b(?:architecture decision|decided to use|coding standard)\b",
    re.IGNORECASE,
)
RETIRED_RULE = re.compile(
    r"(?:已(?:经)?|现已|正式)(?:被|经)?(?:取消|解除|撤销|废止|作废|废除|失效|撤回)"
    r"|(?:限制|约束|规则|要求|规定|规矩|禁令)(?:现已|已被|已经|已)?(?:撤销|作废|取消|解除|失效|废止)"
    r"|不再(?:需要|适用|有效|执行|要求|限制|强制|必须|禁止)|(?:无须|无需|不必)再"
    r"|是否(?:需要|必须|应当)|尚未(?:决定|确定|定案)|(?:仅|只是).{0,5}(?:举例|示例|假设)"
    r"|不是(?:新的?)?(?:要求|规定|规范)"
    r"|\b(?:no longer required|was revoked|has been lifted|is obsolete)\b",
    re.IGNORECASE,
)
CLAUSES = re.compile(r"[。！？；;\n]+|[，,](?=但|不过|仍|现在|接下来|改为|必须|不得|后续)")
UNSETTLED = re.compile(r"暂时|尚未|待定|试用|讨论中|待确认|考虑中|还在评估|[?？]")
COMMITMENT = re.compile(
    r"今后|以后|后续|所有|都要|统一|拍板|定下|敲定|商定|评审|原则|未经|不能|从.{1,32}起|前置条件"
)


def active_parts(content: str) -> str:
    """仅过滤撤销、假设所在分句，保留同一条记录里的其他有效约束。"""
    return "\n".join(part for part in CLAUSES.split(content) if not RETIRED_RULE.search(part))


def _scope(content: str, labels: set[str], layer: str, semantic: str, sensitive: bool) -> tuple[str, str]:
    """使用完整原文判断隐私，即使规则已被撤回也保留保密信号。"""
    preference = bool(labels & PREFERENCE_TAGS or PERSONAL_PREFERENCE.search(content))
    if sensitive:
        privacy = "疑似含敏感值，建议移除明文"
    elif labels & PRIVATE_TAGS or private_intent(content):
        privacy = "含个人信息或保密要求"
    elif preference:
        privacy = "涉及个人偏好"
    elif semantic in ("preference", "personal"):
        privacy = "语义判断：个人偏好" if semantic == "preference" else "语义判断：个人事项或保密意图"
    else:
        privacy = ""

    if layer == "session":
        scope, reason = layer, privacy or "保留会话隔离和有效期"
    elif privacy or layer == "agent":
        scope, reason = "agent", privacy or "保持作者私有"
    elif layer == "public":
        scope, reason = layer, "保留管理员设置的公共范围"
    else:
        scope, reason = "project", "限当前授权项目"
    return scope, reason


def _importance(content: str, labels: set[str], semantic: str, sensitive: bool) -> tuple[float, str]:
    """撤销或假设的分句不计入长期约束，其他分句仍可生效。"""
    effective = active_parts(content)
    if labels & KEEP_TAGS or LONG_TERM_RULE.search(effective):
        weight, basis = 0.90, "长期保留标记或明确约束"
    elif labels & PREFERENCE_TAGS or PERSONAL_PREFERENCE.search(effective):
        weight, basis = HIGH_IMPORTANCE, "个人偏好"
    elif labels & DECISION_TAGS or any(
        DECISION.search(active_parts(sentence)) and not UNSETTLED.search(sentence)
        for sentence in re.split(r"[。！？；;\n]+", content)
    ):
        weight, basis = HIGH_IMPORTANCE, "项目决策、规范或重要标记"
    elif semantic == "preference" and effective.strip() and not UNSETTLED.search(content) and not sensitive:
        weight, basis = HIGH_IMPORTANCE, "语义判断：稳定的个人偏好"
    elif semantic == "decision" and COMMITMENT.search(effective) and not UNSETTLED.search(content):
        weight, basis = HIGH_IMPORTANCE, "语义判断：已确定的项目约束"
    elif labels & {"handoff", "auto-session"}:
        weight, basis = 0.70, "项目或会话交接"
    elif milestone := milestone_reason(content, semantic):
        weight, basis = 0.70, milestone
    elif RETIRED_RULE.search(content):
        weight, basis = 0.50, "已撤销或尚未生效的要求"
    else:
        weight, basis = 0.50, "一般记录"
    return weight, basis


def assess(content: str, tags: list[str], layer: str, semantic: str = "") -> dict:
    """独立评估重要程度和可见范围。仅能收窄外部可见性，不能推断项目或提升权限。"""
    labels = {tag.strip().casefold() for tag in tags}
    sensitive = bool(SENSITIVE_VALUE.search(content))
    scope, reason = _scope(content, labels, layer, semantic, sensitive)
    weight, basis = _importance(content, labels, semantic, sensitive)
    return {"layer": scope, "scope_reason": reason, "importance": weight, "importance_reason": basis}


def fill_defaults(row: dict, supplied: dict, semantic: str = "") -> None:
    """只填新增记录的缺省字段。语义复核可以收窄项目可见性，不能扩大共享范围。"""
    if "layer" in supplied and "importance" in supplied:
        return
    advice = assess(row["content"], row["tags"].split(","), row["layer"], semantic)
    if "layer" not in supplied and row["layer"] == "project" and advice["layer"] == "agent":
        row["layer"] = "agent"
    if "importance" not in supplied:
        row["importance"] = advice["importance"]
