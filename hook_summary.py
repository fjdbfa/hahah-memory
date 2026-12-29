"""客户端与服务端共用的保守摘要规则。只处理完成消息，不读取用户输入或会话文件。"""

from pathlib import Path
import re
import unicodedata

MAX_RESULT = 640
MAX_INPUT = 16384
MAX_LINES = 8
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
    r"保护|泄露|明文保存|加密存储|保密|权限|校验规则|安全策略|有效期|过期机制"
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


def sensitive_line(line: str) -> bool:
    """只允许有明确语境的术语或计量单位。疑似凭据、未知值及混合行整体跳过。"""
    text = unicodedata.normalize("NFKC", line).replace("\x60", "")
    if re.search(r"[\u200b-\u200f\ufeff]", text):
        return True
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
LINK = re.compile(r"!?\[([^\]\n]{0,120})\]\([^)]+\)|(?:https?|file|ssh)://\S+", re.IGNORECASE)
LOCAL_PATH = re.compile(r"[a-z]:[\\/]|\\\\|(?:^|\s)/(?:[^/\s]+/)+", re.IGNORECASE)


TECHNICAL = re.compile(r"启动|配置|原理|流程|机制|事务|索引|调用|参数|依赖|路由|架构|测试环境|接口|字段|校验|请求")
INLINE = re.compile(r"\x60([^\x60]+)\x60")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,79}")
API_ROUTE = re.compile(r"/(?:api|chat|rest|rpc|v[0-9]+)(?:/[a-z][a-z0-9_-]{0,29}){1,4}", re.I)
STEPS = re.compile(r"^\d{1,2}[.)、]\s*")


def filtered_lines(message: str, *, for_routing: bool = False):
    """只在本机判断项目时允许表格和短标题参与。两条路径共用敏感信息、链接和代码过滤。"""
    if not isinstance(message, str) or len(message) > MAX_INPUT:
        return
    fence = ""
    for raw in message.splitlines():
        stripped = raw.strip()
        if fence:
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = ""
            continue
        opening = re.match(r"(?:\x60{3,}|~{3,})", stripped)
        if opening:
            fence = opening[0]
            continue
        if not stripped or stripped.startswith(">") or len(raw) > MAX_RESULT * 3:
            continue
        # Markdown 表格可省略首尾竖线，含分隔符的行一律不写入摘要。
        if "|" in raw and not for_routing:
            continue
        line = LINK.sub(r"\1", raw).replace("**", "").strip(" \t*#-•")
        if not line or sensitive_line(line) or "?" in line or "？" in line:
            continue
        spans = INLINE.findall(line)
        if any(not (IDENTIFIER.fullmatch(value) or API_ROUTE.fullmatch(value)) for value in spans):
            continue
        prose = INLINE.sub("字段", line)
        if LOCAL_PATH.search(prose) or "\x60" in prose:
            continue
        if for_routing and raw.startswith(("    ", "\t")):
            continue
        if for_routing and spans:
            # 普通行不拿行内代码推断项目。表格中允许反引号标注的简单名称，不使用 API 路径。
            if "|" not in raw:
                continue
            line = INLINE.sub(lambda m: m[1] if IDENTIFIER.fullmatch(m[1]) else " ", line)
        yield line


# 独立标题不占用八行配额。带数字、状态或结论的行继续按正文判断。
_HEADING = re.compile(
    r"^(?:[一二三四五六七八九十0-9]+[、.．]\\s*)?(?:本次|线上|本轮|上轮|部署后)?(?:对话)?"
    r"(?:回放|回归|上线|部署|接口|功能|验收|性能|验证|测试|检查|升级|修复|优化|改动){1,3}"
    r"(?:结果|情况|总结|明细|报告|清单|概览|说明|内容)?[：:。]?$"
)
_SHORT_CHANGE = re.compile(r"(?:优化|改进|修复|调整|完善|增强).{0,12}(?:归类|分流|路由|摘要|匹配|识别|索引|过滤|检索)")


# 技术对象和动作可以前后互换。标题只列主题，没有动作或状态。
_OBJECT = re.compile(r"隐私|敏感信息|权限|鉴权|登录|缓存|日志|密文|签名|证书|并发|备份|限流|熔断|重试|队列|连接|锁|超时|令牌|数据|请求|幂等|回滚|校验|隔离|脱敏|去重")
_ACTION = re.compile(r"保留|维持|支持|开启|启用|禁用|关闭|增加|移除|取消|阻止|禁止|拦截|修正|改用|切换|允许|跳过|自动|生效|失效|就绪|正常|恢复|超时|降级|重试|回滚|去重|加密|脱敏|隔离|丢失|可用|拒绝")
_LABEL = re.compile(r"(?:结果|明细|概览|报告|清单|总结|说明|情况|指南|方案|步骤|进展|详情|注意事项)[：:。]?$")


def short_outcome(line: str) -> bool:
    """仅把同一陈述中不重叠的对象和动作视为短成果。"""
    subjects = list(_OBJECT.finditer(line)) + list(TECHNICAL.finditer(line))
    return any(a.end() <= b.start() or b.end() <= a.start()
               for a in subjects for b in _ACTION.finditer(line))


def semantic_candidate_line(line: str) -> bool:
    """只把已通过安全检查、具备技术语境的短陈述交给本地模型复核。"""
    return bool(line.endswith(("。", ".", "！")) and (TECHNICAL.search(line) or _OBJECT.search(line))
                and not _LABEL.search(line))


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
    for line in dict.fromkeys(filtered_lines(message)):
        if len(line) > MAX_RESULT or _HEADING.fullmatch(line) or line.endswith(("：", ":")):
            continue
        if _LABEL.search(line) and not re.search(r"已|成功|失败|通过|[，,：:]|(?:以上|上述|以下|这些)(?:均|都)?(?:为|是|来自)", line):
            continue
        yield line


def recheck_summary(message):
    """服务端只复核已选内容安全性，不用逐行长度规则重新丢弃整轮选出的结论。"""
    if not isinstance(message, str) or len(message) > MAX_RESULT:
        return ""
    return "\n".join(list(checked_lines(message))[:MAX_LINES])


def summarize(message: str, include_general: bool = False) -> str:
    """选取至多八条不含敏感标记的结果或遗留问题。代码块和疑问句不进入共享层。"""
    lines = list(checked_lines(message))
    scores = turn_scores(lines) if include_general else {}
    clean = []
    for line in lines:
        semantic = line in scores and (line.endswith(("。", "！", ".")) or short_outcome(line))
        compact = include_general and (short_outcome(line) or semantic_candidate_line(line))
        if len(line) < 5 and not (compact or semantic):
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
        if RESULT.search(line) or technical or substantive or compact or semantic:
            clean.append(line)
    # 超额时优先保留语义明确的成果，再恢复行序；不把截断的半句写入摘要。
    selected = set()
    remaining = MAX_RESULT
    for line in sorted(clean, key=lambda item: scores.get(item, 0), reverse=True):
        cost = len(line) + bool(selected)
        if cost <= remaining:
            selected.add(line)
            remaining -= cost
        if len(selected) == MAX_LINES:
            break
    return "\n".join(line for line in clean if line in selected)
