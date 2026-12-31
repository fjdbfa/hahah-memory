"""客户端与服务端共用的保守摘要规则。只处理完成消息，不读取用户输入或会话文件。"""

from pathlib import Path
import re
import unicodedata

MAX_RESULT = 1200
MAX_INPUT = 16384
MAX_LINES = 16
WHOLE_TURN_PRIVATE = re.compile(
    r"^(?:以上|上述|以下|本轮|整轮)(?:的)?(?:所有|全部)?(?:内容|结果|信息|记录)?[，, ]*"
    r"(?:请勿共享|不要共享|不能共享|禁止共享|仅自己可见|请?保密)[。！.!]?$"
)
# 否定主项目的分句仍可记录该项目本身的工作，但不能拿它指定整轮归属。
_NEGATIVE_MAIN = re.compile(
    r"(?:并?不是|并?非|不属于|不可作为|不是指)\s*(?:本轮|本次|这次)?的?\s*"
    r"(?:主项目|主线|主要任务|主要工作|本轮项目|本次项目|目标项目|重点)"
)


def main_evidence(text):
    """客户端与服务端使用一致的主项目证据。"""
    return _NEGATIVE_MAIN.sub("", text)


SENSITIVE = re.compile(
    r"密[钥码]|口令|令牌|凭[据证]|私钥|连接串|访问码|验证码|授权码|签名链接|身份证|手机号|"
    r"password|passwd|secret|api[_ -]?key|private.key|bearer|cookie|authorization|"
    r"access[_ -]?key|BEGIN .*KEY|ssh-(rsa|ed25519)|[a-z0-9_+=/-]{28,}|"
    r"\b\d{11,}\b|[\w.+-]+@[\w.-]+\.[\w-]+|(?:\d{1,3}\.){3}\d{1,3}|"
    r"[\w.-]+\s*[=:]\s*\S{5,}|[\x00-\x08\x0b-\x1f\u202a-\u202e\u2066-\u2069]",
    re.IGNORECASE,
)
# 先排除真实值的信号，再逐个判断 Token。不能因同一行提到费用就放行另一处赋值。
_KEY_SHAPE = re.compile(
    r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|ASIA)[a-z0-9_-]{8,}|"
    r"eyJ[a-z0-9_-]{4,}\.[a-z0-9_-]+\.[a-z0-9_-]+",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"tokens?", re.IGNORECASE)
# 只在检查副本里遮去明确讨论安全机制的术语，原文不改。每个词都必须单独通过检查。
_CREDENTIAL_TERM = re.compile(r"凭据|密钥|密码|口令|令牌|私钥|api[ _-]?key|credentials?|password", re.I)
_POLICY = re.compile(
    r"过滤|脱敏|屏蔽|误判|误拦|敏感词|提到|提及|讨论|术语|概念|字样|轮换|管理|审计|"
    r"保护|泄露|明文保存|加密存储|保密|权限|校验规则|安全策略|有效期|过期机制|"
    r"冒号被(?:误)?识别为(?:可能的)?赋值$"
)
_VALUE = re.compile(
    r"""^[\s"'“”‘’]*[:=|→<>【\[{]|^\s*(?:的?值|内容|明文|示例|已?更新|已?设置|已?设|已?更换|已?改)?"""
    r"\s*(?:为|是|如下|见下|[:=]|->)|^\s+[a-z0-9_./+-]|^[a-z0-9_-]",
    re.I,
)


def _inspection_text(line: str) -> str:
    """只放行安全策略说明。赋值、疑似短值或同句出现不明确的字面量时保持拦截。"""
    def inspect(match):
        left = re.split(r"[,;。!|]", line[:match.start()])[-1]
        right = re.split(r"[,;。!|]", line[match.end():], maxsplit=1)[0]
        if _VALUE.search(line[match.end():]) or not _POLICY.search(left[-24:] + right[:24]):
            return match[0]
        if re.search(r"""[:=→]|["'“‘<\[{]|[a-z0-9_/-]{3,}""", re.sub(r"tokens?", "", right, flags=re.I), re.I):
            return match[0]
        return "术语"

    return _CREDENTIAL_TERM.sub(inspect, line)


_TOKEN_FIELD = re.compile(
    r"(?<![a-z])(?:access|refresh|auth|session|id|api|client|csrf|x)[_ -]*tokens?(?![a-z])|"
    r"tokens?\s*(?:的?值|内容|明文|对应的值|value|已?更新|已?设置|已?替换|已?刷新)?\s*(?:[:=]|为|是|如下|见下|->)|"
    r"tokens?\s+(?:is|was|equals?)\b|tokens?.{0,8}(?:设定?|设置|改|更换|刷新|替换|重置)(?:成|为)",
    re.IGNORECASE,
)
_USAGE = re.compile(
    r"消耗|额外|用量|使用量|计费|费用|成本|预算|额度|配额|上限|限制|上下文|窗口|"
    r"用掉|节省|开销|计算|统计|计数|数量|花费|价格|输入|输出|推理|模型|分词|"
    r"速率|吞吐|缓存|单价|扣费|计量|长度|过期|有效期|续期|刷新|校验|机制|过滤|误判|提到|讨论|"
    r"术语|概念|敏感词|鉴权|认证|验证|计价|花销|分配|节约|占用|"
    r"\b(?:usage|budget|costs?|limits?|count|consumption|billing|input|output|context|extra)\b",
    re.IGNORECASE,
)
# 用量小标题与真实字段都可能以 Token 加冒号结尾。仅当整句是明确的用量声明和
# 本地推理说明时才将冒号视为标点。两侧都不接受任意字面量，避免短值夹在说明里。
_LOCAL_MODEL = r"(?:现有的?|已有的?|原有的?)?(?:本地|本机|离线)(?:的)?\s*(?:BGE\s*)?(?:向量|语义|嵌入)?模型"
_USAGE_EXPLANATION = re.compile(
    r"(?:✅\s*|【已完成】\s*)?(?:本次|本轮|当前|此次|现在)?(?:无需|不会|不再|不|未)"
    r"(?:额外(?:使用|消耗|占用|花费)?|(?:消耗|使用|占用|花费)(?:额外)?)\s*tokens?\s*:\s*"
    rf"(?:(?:仍然?|继续|直接|仅|只|优先)?(?:使用|采用|沿用|复用|调用|依靠|改用){_LOCAL_MODEL}"
    rf"|(?:推理|计算|语义分析|向量计算|语义判断|项目归类)(?:均|全部|都)?由{_LOCAL_MODEL}(?:完成|处理)"
    r"|(?:推理|计算|数据|语义分析)?(?:均|全部|都|完全)?在(?:本地|本机|离线)(?:完成|处理|运行|执行))"
    r"(?:,\s*(?:不|无需|不会)(?:再|额外)?调用(?:外部|远程|在线|第三方)(?:接口|模型|API))?\s*[。.!]?",
    re.IGNORECASE,
)


def sensitive_line(line: str) -> bool:
    """只允许有明确语境的术语或计量单位。疑似凭据、未知值及混合行整体跳过。"""
    text = unicodedata.normalize("NFKC", line).replace("\x60", "")
    if re.search(r"[\u200b-\u200f\ufeff]", text):
        return True
    if ":" in text and "\x60" not in line and _USAGE_EXPLANATION.fullmatch(text):
        # 仅在检查副本中替换冒号，原摘要和下游敏感信息检查保持不变。
        line = text = text.replace(":", "，", 1)
    inspection = _inspection_text(text) if _CREDENTIAL_TERM.search(text) else line
    if SENSITIVE.search(inspection) or _KEY_SHAPE.search(text) or _TOKEN_FIELD.search(text):
        return True
    for match in _TOKEN.finditer(text):
        before = text[:match.start()]
        after = text[match.end():]
        if re.search(r"[a-zA-Z_-]$", before) or re.match(r"[a-zA-Z0-9_-]", after):
            return True
        # 分句独立判断。禁止短值、带引号或空格分隔的值借用附近的正常术语。
        left = re.split(r"[,。;!|]", before[-24:])[-1]
        right = re.split(r"[,。;!|]", after[:24], maxsplit=1)[0]
        if re.match(r"""[\s"'“”‘’]*[:=|]""", after) or re.match(r"""\s*["'“‘<\[{]""", after):
            return True
        literal = re.match(r"\s+([a-zA-Z0-9_./+-]+)", after)
        if literal and not _USAGE.fullmatch(literal[1].rstrip(".")):
            return True
        if not (_USAGE.search(left) or _USAGE.search(right) or re.search(r"\d+\s*个?\s*$", left)):
            return True
    return False


RESULT = re.compile(
    r"已|完成|修复|更新|部署|上线|测试|通过|验证|新增|实现|调整|决定|采用|迁移|升级|合并|"
    r"待办|待处理|下一步|仍需|未能|阻塞|失败|待验证|"
    r"\b(fixed|added|implemented|completed|updated|tested|passed|failed|deployed|pending|next steps?)\b",
    re.IGNORECASE,
)
LINK = re.compile(
    r"!?\[([^\]\n]{0,120})\]\(([^)]+)\)|\x60https?://[^\s\x60]+\x60|"
    r"(?:https?|file|ssh)://[^\s，。；！、,;\x60]+", re.I
)
LOCAL_PATH = re.compile(r"[a-z]:[\\/]|\\\\|(?:^|[^a-z0-9_./-])/(?:[^/\s]+/|[\w.-]*[a-z_.-][\w.-]*)", re.IGNORECASE)
# 只替换反引号内无值的用量标题，保留整行其他内容做安全检查；带实际值的行不能命中。
_EMPTY_USAGE_LABEL = re.compile(
    r"\x60(?:无需额外|不额外消耗|额外消耗|输入|输出)\s*tokens?\s*[:：]\x60(?=\s*(?:后面|中)?的?冒号)", re.I
)


TECHNICAL = re.compile(r"启动|配置|原理|流程|机制|事务|索引|调用|参数|依赖|路由|架构|测试环境|接口|字段|校验|请求")
INLINE = re.compile(r"\x60([^\x60]+)\x60")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,79}")
API_ROUTE = re.compile(r"/(?:api|chat|rest|rpc|v[0-9]+)(?:/[a-z][a-z0-9_-]{0,29}){1,4}", re.I)
STEPS = re.compile(r"^\d{1,2}[.)、]\s*")


# 只提取带表头和分隔行的结果表。字段表、通讯录和任意键值对不能靠拆列绕开凭据检查。
_TABLE_SUBJECT = re.compile(
    r"(?:测试|回放|验收|性能|技术|优化|检查|评估|功能|验证|统计|对比|核心|服务|回归|变更|修正|历史)?"
    r"(?:指标|项目|检查项|项|记忆|内容|明细|功能|模块|场景|维度|用例|任务|操作|类别|阶段|模型|结果|服务|版本)"
    r"|metric|test|item|feature|model", re.I
)
_TABLE_FIELD = re.compile(
    r"(?:优化|修正|修改|升级|部署|更新|调整|改动|改进|变更|迁移)?[前后]|原版|新版|旧版|基线|当前|"
    r"(?:实际|测试|验证|检查|执行|回放|预期|验收|最新)?(?:结果|状态|数值|数据|耗时|延迟|数量|值|结论)|"
    r"是否(?:保存|通过|完成|入库)|变化|提升|差异|通过率|准确率|正确率|召回率|重要度|归属|"
    r"p(?:50|90|95|99)|qps|before|after|result|status|value|v\d+(?:\.\d+){1,3}", re.I
)
_TABLE_PRIVATE = re.compile(
    r"密码|密钥|口令|凭据|令牌|私钥|授权码|验证码|访问码|签名链接|连接串|身份证|电话|手机|邮箱|"
    r"个人信息|姓名|联系人|地址|账号|账户|银行卡|用户\s*(?:名|ID|标识)|证件|"
    r"user[_ -]?(?:id|name)|password|passwd|secret|credential|cookie|"
    r"authorization|bearer|api[ _-]*key|access[ _-]*key|private[ _-]*key|e-?mail|phone|"
    r"[/\\][\w.-]+[/\\]|://|[<>\x60@＝=「」?？]|\b[a-f0-9]{20,}\b|"
    r"(?<!\d)\d{3}[- ]?\d{4}[- ]?\d{4}(?!\d)|(?<!\w)(?:key|auth|pin|jwt|pwd)(?!\w)", re.I
)
_TABLE_VALUE = re.compile(
    r"\d|✅|❌|⚠|通过|失败|成功|完成|异常|正常|生效|就绪|保留|遗漏|上线|部署|已启用|已修复|"
    r"拒绝|共享|私有|回滚|未通过|已保存|未保存|未入库|无重复|\b(?:pass|fail|ok)\b", re.I
)


_MEASUREMENT = re.compile(
    r"[+-]?\d+(?:[.,/]\d+)*(?:\s*(?:%|个|枚|条|次|万|千|元|ms|s|秒|毫秒|[kmg]i?b))?", re.I
)
_TABLE_PROSE = re.compile(r"[\u4e00-\u9fff]{2,}[\u4e00-\u9fff、，,。；; ]*")
_TOKEN_RULE = re.compile(r"(?:说明|规则|策略|机制|过滤|识别|判断|校验)$")


def _cells(raw):
    """不尝试还原转义竖线或嵌套代码，遇到歧义时跳过。"""
    return [cell.strip().replace("**", "") for cell in raw.strip().removeprefix("|").removesuffix("|").split("|")]


def _text_change(headers, label, results):
    """只在明确的前后对照列中接纳文字差异，不把普通结果栏扩展成任意键值表。"""
    if len(results) != 2 or results[0] == results[1] or not all(_TABLE_PROSE.fullmatch(v) for v in results):
        return False
    if _TOKEN.search(label):
        # 两侧都需说明规则，防止一侧的正常描述给另一侧未知的中文短值放行。
        if not _TOKEN_RULE.search(label) or not all(
                _USAGE.search(v) or _POLICY.search(v) or re.search(r"识别|判断|检查|拦截|放行", v)
                for v in results):
            return False
    before, after = (h.casefold() for h in headers[1:])
    return ((before.endswith("前") and after == before[:-1] + "后")
            or (before, after) in (("原版", "新版"), ("旧版", "新版"), ("基线", "当前"), ("before", "after"))
            or (before != after and all(re.fullmatch(r"v\d+(?:\.\d+){1,3}", h) for h in (before, after))))


def _table_fact(headers, values):
    """输出完整的、含列含义的事实句。危险行整行跳过，不能删除敏感列后拼接其余单元格。"""
    if len(values) != len(headers):
        return None
    # 数字时间戳中的冒号不是键值分隔符。仅限明确时间栏和完整时间格式。
    if len(values) == 2 and values[0] in ("入库时间", "创建时间", "更新时间", "发布时间"):
        timestamp = re.fullmatch(r"(\d{4}-\d\d-\d\d) (\d\d):(\d\d):(\d\d)", values[1])
        if timestamp:
            values[1] = timestamp.expand(r"\1 \2时\3分\4秒")
    for index, cell in enumerate(values):
        normalized = unicodedata.normalize("NFKC", cell)
        # 仅完整的链接处理说明可使用“地址”一词，其他列、实际地址和混入的值仍然拦截。
        policy = (index > 0 and values[0] in ("发布链接", "提交链接", "链接处理")
                  and re.fullmatch(r"(?:✅\s*)?(?:移除|删除|去除|隐藏)地址,\s*保留(?:说明|文字|标题)[。.]?", normalized))
        if (not cell or len(cell) > 96 or (not policy and _TABLE_PRIVATE.search(normalized)) or sensitive_line(normalized)
                or LINK.search(cell) or LOCAL_PATH.search(cell) or re.search(r"[\x00-\x1f|\\]", normalized)):
            return None
    label, *results = values
    normalized_label = unicodedata.normalize("NFKC", label)
    change = _text_change(headers, normalized_label, results)
    # 仅明确的规则说明可以比较文字。实际用量行仍逐格限制为计量值或检查状态。
    usage = _TOKEN.search(normalized_label) and not change
    for result in results:
        value = unicodedata.normalize("NFKC", result).strip()
        measured = _MEASUREMENT.fullmatch(value)
        if usage and not measured and value not in ("✅", "❌", "是", "否", "通过", "无"):
            return None
        if not measured and re.fullmatch(r"[a-z0-9_-]+", value, re.I) and re.search(r"\d", value):
            return None
    if not (change or any(_TABLE_VALUE.search(v) for v in results)
            or re.fullmatch(r"(?:所属)?项目|项目归属|判断依据", label)
            or all(v in ("是", "否") for v in results)):
        return None
    # 布尔结果显式保留否定，避免把“未保存的上线说明”写成已交付事实。
    if headers[1:] == ["是否保存"] and results[0] in ("✅", "❌", "是", "否"):
        state = "已保存" if results[0] in ("✅", "是") else "未保存"
        return f"保存检查，{state}「{label}」。"
    if headers[0] == "检查项" and headers[1:] == ["实际结果"]:
        return f"检查结果，{label}「{results[0]}」。"
    parts = [f"{key} {value}" for key, value in zip(headers, values, strict=True)]
    return "，".join(parts).rstrip("。") + "。"


def _table_facts(headers, rows):
    """归类之前保持一行一条事实，服务端才能识别本机未知的项目名和私有内容。"""
    for row in rows:
        if row.startswith(("    ", "\t")) or row.lstrip().startswith(">"):
            continue
        fact = _table_fact(headers, _cells(row))
        if fact and not sensitive_line(fact):
            yield fact


_COMPACT_CHECK = re.compile(
    r"(?:(保存检查，(?:已保存|未保存))|"
    r"(检查结果，)(?:记忆编号|入库时间|自动重要度|判断依据|整轮统一归属|可见权限|重复交接记忆|技术明细完整性))"
    r"「[^「」]+」。"
)


def _compact_checks(lines):
    """仅在目标空间确定后合并相邻的同类检查，保存状态必须相同，拼接后再次检查。"""
    pending = ""
    for fact in lines:
        match = _COMPACT_CHECK.fullmatch(fact)
        prefix = (match[1] or match[2]) if match else ""
        if prefix and pending.startswith(prefix) and len(pending) + len(fact) <= 110:
            combined = pending[:-1] + "、" + fact[len(prefix):]
            if not sensitive_line(combined):
                pending = combined
                continue
        if pending:
            yield pending
        pending = fact if prefix else ""
        if not prefix:
            yield fact
    if pending:
        yield pending


def _separator(line):
    return "|" in line and all(re.fullmatch(r":?-{3,}:?", cell) for cell in _cells(line))


def _source_lines(message, for_routing):
    """先确定代码块和表格边界。缺失表头的竖线行只可提供本机项目线索。"""
    lines = message.splitlines()
    fence = ""
    table_end = 0
    for i, raw in enumerate(lines):
        if i < table_end:
            continue
        stripped = raw.strip()
        if fence:
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = ""
            continue
        opening = re.match(r"(?:\x60{3,}|~{3,})", stripped)
        if opening:
            fence = opening[0]
            continue
        if not stripped or stripped.startswith(">") or raw.startswith(("    ", "\t")):
            continue
        if "|" not in raw:
            yield raw
            continue
        if i + 1 < len(lines) and _separator(lines[i + 1]):
            headers = _cells(raw)
            table_end = i + 2
            while table_end < len(lines) and "|" in lines[table_end]:
                # 紧邻的下一张表有自己的列约束，不能将其数据解释为当前表的后续行。
                if table_end + 1 < len(lines) and _separator(lines[table_end + 1]):
                    break
                table_end += 1
            if (not 2 <= len(headers) <= 6 or len(headers) != len(_cells(lines[i + 1]))
                    or not _TABLE_SUBJECT.fullmatch(headers[0])
                    or not all(_TABLE_FIELD.fullmatch(cell) for cell in headers[1:])):
                continue
            if for_routing:
                for row in lines[i + 2:table_end]:
                    values = _cells(row)
                    if (len(values) == len(headers) and not row.startswith(("    ", "\t"))
                            and not row.lstrip().startswith(">") and not sensitive_line(row)
                            and re.search(r"主项目|主线|归属", row)):
                        yield row
            yield from _table_facts(headers, lines[i + 2:table_end])
        elif for_routing:
            yield raw


# 只认明确的 Git 上下文，不把任意十六进制字面量加入行内代码白名单。
_GIT_ID = r"(?:[0-9a-f]{7,12}|[0-9a-f]{40}|[0-9a-f]{64})"
_COMMIT = re.compile(
    rf"(提交号|提交编号|提交哈希|提交|(?<![a-z0-9_])commit(?: id)?)\s*(?:为|是|[:：])?\s*"
    rf"(\x60?)({_GIT_ID})\2(?![a-z0-9_/+=\x60-]|\.(?!\s|$))", re.I
)
_COMMIT_TARGET = re.compile(rf"https://(?:github|gitlab)\.com/[\w.-]+/[\w.-]+/(?:-/)?commit/({_GIT_ID})", re.I)
_RELEASE_TARGET = re.compile(r"https://(?:github|gitlab)\.com/[\w.-]+/[\w.-]+/(?:-/)?releases(?:/.*)?", re.I)
_UNSAFE_LINK = re.compile(
    r"://[^/\s]+@|[?&#](?:[\w-]*(?:token|signature|secret|password|credential)|sig|key|api[_-]?key)=",
    re.I
)
_BACKUP_PATH = re.compile(
    r"(恢复点|回滚点|备份(?:路径|目录|位置|文件|地址|完成[，,]\s*保存)?)\s*(?:为|是|位于|在|至|到|[:：])?\s*"
    r"(?:\x60(?:/(?!/)|[a-z]:[\\/])[^\x60\r\n]+\x60|"
    r"(?:/(?!/)|[a-z]:[\\/])[\w./\\+%-]+(?=\s*(?:[，。；、,;（(]|$)))", re.I
)


def _link_label(match):
    """丢弃地址。无说明的短提交号必须和链接目标吻合，不能从链接中提取项目。"""
    label = match[1] or ""
    url = match[2] or match[0].strip("\x60")
    target = _COMMIT_TARGET.fullmatch(url)
    if not label and (target or _RELEASE_TARGET.fullmatch(url)):
        return "发布链接"
    if target and re.fullmatch(rf"\x60?{_GIT_ID}\x60?", label, re.I):
        short = label.strip("\x60")
        if target[1].lower().startswith(short.lower()):
            return "提交 " + short[:12]
    return label


def _release_prose(raw):
    """仅保留可公开的提交前缀，先移除备份位置，余下正文仍需整行检查。"""
    if any(_UNSAFE_LINK.search(m[2] or m[0]) for m in LINK.finditer(raw)):
        return ""
    line = LINK.sub(_link_label, raw).replace("**", "").strip(" \t*#-•")
    line = _COMMIT.sub(lambda m: m[1] + " " + m[3][:12], line)
    return _BACKUP_PATH.sub(r"\1（路径已脱敏）", line)


def filtered_lines(message: str, *, for_routing: bool = False):
    """表格转成事实句后和普通正文一样检查。项目提示不上传原始表格。"""
    if not isinstance(message, str) or len(message) > MAX_INPUT:
        return
    for raw in _source_lines(message, for_routing):
        if len(raw) > MAX_RESULT * 3:
            continue
        line = _release_prose(raw)
        line = _EMPTY_USAGE_LABEL.sub("Token 用量标题", line)
        if not line or sensitive_line(line) or "?" in line or "？" in line:
            continue
        spans = INLINE.findall(line)
        if any(not (IDENTIFIER.fullmatch(value) or API_ROUTE.fullmatch(value)) for value in spans):
            continue
        prose = INLINE.sub("字段", line)
        if LOCAL_PATH.search(prose) or "\x60" in prose:
            continue
        if for_routing and spans:
            # 普通行不拿行内代码推断项目。表格中允许反引号标注的简单名称，不使用 API 路径。
            if "|" not in raw:
                continue
            line = INLINE.sub(lambda m: m[1] if IDENTIFIER.fullmatch(m[1]) else " ", line)
        yield line


# 独立标题不占用摘要配额。带数字、状态或结论的行继续按正文判断。
_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十0-9]+[、.．]\s*)?(?:本次|线上|本轮|上轮|部署后)?(?:对话)?"
    r"(?:回放|回归|上线|部署|接口|功能|验收|性能|验证|测试|检查|升级|修复|优化|改动){1,3}"
    r"(?:结果|情况|总结|明细|报告|清单|概览|说明|内容)?[：:。]?$"
)
_SHORT_CHANGE = re.compile(r"(?:优化|改进|修复|调整|完善|增强).{0,12}(?:归类|分流|路由|摘要|匹配|识别|索引|过滤|检索)")


# 技术对象和动作可以前后互换。标题只列主题，没有动作或状态。
_OBJECT = re.compile(r"隐私|敏感信息|权限|鉴权|登录|缓存|日志|密文|签名|证书|并发|备份|限流|熔断|重试|队列|连接|锁|超时|令牌|数据|请求|幂等|回滚|校验|隔离|脱敏|去重")
_ACTION = re.compile(r"保留|维持|支持|开启|启用|禁用|关闭|增加|移除|取消|阻止|禁止|拦截|修正|改用|切换|允许|跳过|自动|生效|失效|就绪|正常|恢复|超时|降级|重试|回滚|去重|加密|脱敏|隔离|丢失|可用|拒绝")
_LABEL = re.compile(r"(?:结果|明细|概览|报告|清单|总结|说明|情况|指南|方案|步骤|进展|详情|注意事项)[：:。]?$")


# 有明确数值的验收结果无需依赖模型，兼顾模型未加载时的本地提取与服务端复核。
RELEASE_CHECK = re.compile(
    r"^(?:(?:发布)?提交(?:号|编号|哈希)?|commit(?: id)?)\s+[0-9a-f]{7,12}[。.]?$|"
    r"^(?:紧急|立即|随即|已(?:经)?)(?:回滚|回退)[。！.!]?$|"
    r"(?:windows|linux|macos|回归|测试|用例)\s*(?:共|已)?(?:通过|跳过|失败)\s*\d+\s*项|"
    r"(?:健康接口|健康检查|管理页|管理界面|http)\s*(?:均|都)?返回\s*(?:http\s*)?[1-5]\d{2}(?!\d)|"
    r"(?:核对|核验|校验)(?:了)?\s*\d+\s*(?:条(?:记忆|历史版本|记录)|份原件)", re.I
)


def short_outcome(line: str) -> bool:
    """仅把同一陈述中不重叠的对象和动作视为短成果。"""
    if RELEASE_CHECK.search(line):
        return True
    subjects = list(_OBJECT.finditer(line)) + list(TECHNICAL.finditer(line))
    return any(a.end() <= b.start() or b.end() <= a.start()
               for a in subjects for b in _ACTION.finditer(line))


def semantic_candidate_line(line: str) -> bool:
    """只把已通过安全检查、具备技术语境的短陈述交给本地模型复核。"""
    return bool(line.endswith(("。", ".", "！")) and (TECHNICAL.search(line) or _OBJECT.search(line))
                and not _LABEL.search(line) and not RELEASE_CHECK.search(line))


# 模型仅处理过滤后的本轮文本，不下载文件、不记录候选正文。
_MODEL_DIR = Path(__file__).resolve().parent / "turn-model"
_OUTCOMES = (
    "系统通过本地模型理解技术描述并推断语义。",
    "自动提取摘要并限制每条内容的长度。",
    "历史记录补充了缺失的说明，原权限和评分不变。",
    "改进过滤与分类策略，避免同一内容重复入库。",
    "请求失败后自动重试，服务恢复正常。",
    "数据只在本机处理，不上传原文。",
)
_NOISE = ("请看下面的详细介绍。", "好的，谢谢。", "测试结果与配置概览。", "下面是几个可选方案。")


def local_vectors(texts):
    """离线 BGE 批量推理。仅从受控安装目录加载依赖，避免项目目录影响模型位置。"""
    import sys
    lib = str(_MODEL_DIR / "lib")
    if lib not in sys.path:
        sys.path.insert(0, lib)
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    session = ort.InferenceSession(str(_MODEL_DIR / "model_optimized.onnx"), options,
                                   providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(_MODEL_DIR / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding()
    vectors = []
    for start in range(0, len(texts), 16):
        tokens = tokenizer.encode_batch(texts[start:start + 16])
        fields = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        feed = {i.name: np.asarray([getattr(t, fields[i.name]) for t in tokens], dtype=np.int64)
                for i in session.get_inputs()}
        result = session.run(None, feed)[0]
        vectors.extend(result[:, 0] if result.ndim == 3 else result)
    return np.asarray(vectors)


def turn_scores(lines):
    """比较整轮中心、工程结果与空泛表达，在选择行数前完成分析。"""
    if not lines or not (_MODEL_DIR / "model_optimized.onnx").is_file():
        return {}
    try:
        vectors = local_vectors([*lines, *_OUTCOMES, *_NOISE])
        import numpy as np
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
        points = vectors[:len(lines)]
        center = points.mean(axis=0)
        related = points @ center / max(float(np.linalg.norm(center)), 1e-9)
        positive = (points @ vectors[len(lines):-len(_NOISE)].T).max(axis=1)
        negative = (points @ vectors[-len(_NOISE):].T).max(axis=1)
        scores = positive - negative + 0.15 * (related - 0.5)
        return {line: float(score) for line, score, value in zip(lines, scores, positive)
                if value >= 0.54 and score >= 0.055}
    except Exception as exc:
        # 不打印异常详情，避免输出输入内容或本机路径。
        import sys
        print("turn model unavailable:", type(exc).__name__, file=sys.stderr)
        return {}


def checked_lines(message):
    """先排除敏感值、代码、链接和无结论标题。此处不按技术关键词或摘要配额截断。"""
    for line in filtered_lines(message):
        if len(line) > MAX_RESULT or _HEADING.fullmatch(line) or line.endswith(("：", ":")):
            continue
        if _LABEL.search(line) and not re.search(r"已|成功|失败|通过|[，,：:]|(?:以上|上述|以下|这些)(?:均|都)?(?:为|是|来自)", line):
            continue
        yield line


def recheck_summary(message):
    """服务端只复核已选内容安全性，不用逐行长度规则重新丢弃整轮选出的结论。"""
    if not isinstance(message, str) or len(message) > MAX_RESULT or "|" in message:
        return ""
    return "\n".join(list(checked_lines(message))[:MAX_LINES])


_TECH_RESULT = re.compile(
    r"备份|核验|恢复|发布|上线|回滚|生产环境|回归|验收|测试通过|服务正常|已部署|"
    r"模型|向量|语义|架构|隐私|权限|过滤|重要度|准确率|完整性|继承|脱敏|自动入库|摘要上限|行上限|"
    r"tokens?|"
    r"\d+(?:\.\d+)?\s*(?:%|ms\b|毫秒|分钟|小时|MiB\b|MB\b|条记录|项测试)", re.I
)
_TEMPORARY = re.compile(
    r"本轮回复自身|等(?:待)?宿主钩子|还在等待|稍后再看|正在(?:检查|核对|确认|处理)|"
    r"待(?:钩子|会话).*确认|接下来我会|我(?:将|会)先|还有待确认"
)


def _fact_line(line):
    """本机及服务端都能识别转换后的短事实，不依赖语义模型是否可用。"""
    first, separator, _ = line.partition("，")
    return bool(separator and line.endswith("。") and (
        first in ("保存检查", "检查结果") or _TABLE_SUBJECT.fullmatch(first.partition(" ")[0])
    ))


def fit_summary(lines, scores=None, *, compact_checks=True):
    """共用整句预算。优先保留技术结论和对照数据，同级按模型分数选择，最终恢复原始行序。"""
    scores = scores or {}
    candidates = []
    for line in _compact_checks(lines) if compact_checks else lines:
        if not candidates or candidates[-1] != line:
            candidates.append(line)

    def priority(line):
        if _TEMPORARY.search(line) and not re.search(r"误判|误过滤|遗漏|丢失|挤掉|占用了", line):
            return (0, 0)
        if WHOLE_TURN_PRIVATE.fullmatch(line):
            return (3, 0)
        if _fact_line(line) or _TECH_RESULT.search(line) or RELEASE_CHECK.search(line):
            return (2, scores.get(line, 0))
        return (1, scores.get(line, 0))

    selected = set()
    remaining = MAX_RESULT
    for index in sorted(range(len(candidates)), key=lambda i: priority(candidates[i]), reverse=True):
        line = candidates[index]
        cost = len(line) + bool(selected)
        if line and cost <= remaining:
            selected.add(index)
            remaining -= cost
        if len(selected) == MAX_LINES:
            break
    return "\n".join(candidates[i] for i in sorted(selected))


def summarize(message: str, include_general: bool = False) -> str:
    """用整轮摘要预算选取事实和成果。代码块和疑问句不进入共享层。"""
    lines = list(checked_lines(message))
    scores = turn_scores(lines) if include_general else {}
    clean = []
    for line in lines:
        semantic = line in scores and (line.endswith(("。", "！", ".")) or short_outcome(line))
        compact = include_general and (short_outcome(line) or semantic_candidate_line(line))
        if len(line) < 5 and not (WHOLE_TURN_PRIVATE.fullmatch(line) or compact or semantic):
            continue
        spans = INLINE.findall(line)
        prose = INLINE.sub("字段", line)
        technical = len(line) >= 25 and (
            TECHNICAL.search(line) or (spans and (STEPS.match(line) or re.search(r"上传|下载|前端|后端|返回", line)))
        )
        # 有实质信息的短用量结论也可保存，仍须先通过整行敏感检查。
        usage = _TOKEN.search(line) and _USAGE.search(line)
        policy = _CREDENTIAL_TERM.search(line) and _POLICY.search(line)
        # 两个相连的分句可完整表达动作和效果，不要求命中工程词表。
        statement = re.search(r"[。！.]$", line) and (
            len(line) >= 25 or re.search(r"[^，,；;。]{3,}[，,；;][^，,；;。]{3,}", line)
        )
        substantive = include_general and (usage or policy or _SHORT_CHANGE.search(line) or statement)
        if (WHOLE_TURN_PRIVATE.fullmatch(line) or _fact_line(line) or RESULT.search(line)
                or technical or substantive or compact or semantic):
            clean.append(line)
    # 开启内容归类时，客户端预算内保留独立事实，最终项目分组再调用 fit_summary 压缩。
    return fit_summary(clean, scores, compact_checks=not include_general)
