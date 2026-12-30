"""用现有本地检索向量与固定合成例句比较，不收集用户样本或调用远程服务。"""

from __future__ import annotations

import hashlib
import math
import threading
from collections import OrderedDict
from collections.abc import Callable

from memory_policy import VECTOR, sumprod

# 每类覆盖不同表达方式。日常记录和失效规则作为对照，避免按主题相近就判为重要。
EXAMPLES = {
    "preference": (
        "给我的答复尽量简短，先说结论再解释原因。",
        "下次请用中文跟我交流，英文术语保留原文。",
        "往后叫我小林，不用每次都称呼全名。",
        "对我来说，用表格对比方案比长段文字更容易看懂。",
        "跟我沟通时少些客套话，直接给可执行的步骤。",
        "给我发提醒放在上午，晚上不要打扰。",
        "我平时用深色界面，字号调大一点看得清。",
        "以后给我的代码示例带上中文注释和使用方法。",
        "Please keep your replies to me short and start with the answer.",
    ),
    "personal": (
        "这段只留给我自己，其他人不需要看到。",
        "这件事先别跟同事提，也别放进团队交接。",
        "这是我自己的收支记录，本月工资和房贷都记在这里。",
        "我的体检结果和医生开的药，请单独记下来。",
        "我今天要带孩子去医院复诊，下午请假。",
        "家里的收件地址改到了新小区三号楼。",
        "我的家人和紧急联系人资料放在个人档案里。",
        "我的奖金准备存下来用于还清个人贷款。",
        "这是我私下写的日记和一些不方便分享的想法。",
        "Keep these details between us and out of the team notes.",
    ),
    "decision": (
        "团队最终敲定以 MySQL 作为唯一的业务存储。",
        "评审通过的技术方案是使用消息队列处理异步任务。",
        "从现在起，所有服务都遵循同一套接口返回格式。",
        "今后每次发布前都要完成备份和回滚演练。",
        "未经审批不允许将生产环境数据复制到外部。",
        "后续所有新增接口都要先进行身份校验。",
        "团队约定分支合并前至少经过两人审核。",
        "系统架构已经定稿，统一由网关负责鉴权和路由。",
        "The team settled on a single database for all services going forward.",
    ),
    "milestone": (
        "已完成上线部署，测试记录同步完毕。",
        "本轮升级已经在正式环境生效，用户可以用上新版了。",
        "生产环境已启用升级后的功能，线上验证符合预期。",
        "改动已推送至代码仓库，远程主分支与本地提交核对一致。",
        "本次发版已经结束，线上服务健康检查正常，回归全部通过。",
        "已完成系统备份、生产环境切换和发布后的验证。",
        "所有生产流量都已切到新版，新集群开始对外提供服务。",
        "这次升级顺利收官，正式环境已经跑在新版本上。",
        "线上现在运行的是最新一版，生产检查都正常。",
        "数据已全部迁入新库，核对通过，旧库下线。",
        "项目最后一轮验收顺利通过，客户已经签收交付成果。",
        "The release is live in production and all post-release checks passed.",
    ),
    "routine": (
        "今天完成了接口测试，结果正常。",
        "代码仅在本地提交，尚未核验远端分支。",
        "完成了发布准备，计划明天部署到正式环境。",
        "The production deployment failed and the system was restored from a backup.",
        "已经修复列表翻页的问题并同步了代码。",
        "正在讨论几个技术选项，还没有最终结论。",
        "测试环境暂时用 MySQL 做了一次验证。",
        "更新了用户资料编辑页和隐私设置界面。",
        "产品增加了中文回复、字体大小与暗色主题的选项。",
        "已验证个人中心的地址管理、手机号和偏好设置功能。",
        "会议纪要和上线结果已经发给项目组。",
        "这是一次临时安排，下周再确定正式流程。",
        "查阅了文档中的权限校验和备份示例。",
        "更新了团队交接摘要和项目说明。",
    ),
    "retired": (
        "之前要求所有模块统一使用这一方案的规定已经取消。",
        "旧版接口必须登录的限制已经作废，不再执行。",
        "以前强制执行的发布流程已废止，当前没有这个限制。",
        "不再强制要求代码使用指定的框架。",
        "原来禁止导出的要求现已撤销。",
        "会上讨论了是否需要强制检查，尚未作出决定。",
    ),
}

# 向量是本地 BGE 的检索向量，分数是余弦相似度而非概率。自动成果的固定后缀
# 会抬高各类短句的基线，因此使用同样后缀的独立对照组与相应门槛。
THRESHOLDS = {False: (0.58, 0.032), True: (0.64, 0.022)}
CACHE_SIZE = 2048


def unit(packed: bytes) -> tuple[float, ...]:
    """检查维度并归一化，异常向量不可用于分类。"""
    values = VECTOR.unpack(packed)
    norm = math.hypot(*values)
    if not math.isfinite(norm) or not norm:
        raise ValueError("无效的本地向量")
    return tuple(x / norm for x in values)


class SemanticMatcher:
    """只保存固定原型和有限数量的摘要键、判别类别，不缓存记忆正文或用户向量。"""

    def __init__(self, embed: Callable[[list[str]], list[bytes]]):
        self._embed = embed
        self._lock = threading.Lock()
        self._cache: OrderedDict[bytes, str] = OrderedDict()
        self._groups = {}
        for auto, suffix in ((False, " "), (True, " auto-task")):
            texts = [item + suffix for examples in EXAMPLES.values() for item in examples]
            vectors = embed(texts)
            if len(vectors) != len(texts):
                raise ValueError("原型向量数量异常")
            it = iter(vectors)
            self._groups[auto] = {
                name: [unit(next(it)) for _ in examples] for name, examples in EXAMPLES.items()
            }

    def match(self, packed: bytes, auto: bool) -> str:
        """综合每类最接近的两条样例，得分和相对优势都足够时才采纳。"""
        query = unit(packed)
        scores = {}
        for name, examples in self._groups[auto].items():
            top, second = sorted((sumprod(query, v) for v in examples), reverse=True)[:2]
            scores[name] = 0.75 * top + 0.25 * second
        # 新类不能挤掉原有的私有或决策判断。先独立检查原类别，再让里程碑参与比较。
        milestone = scores.pop("milestone")
        ranked = sorted(((score, name) for name, score in scores.items()), reverse=True)
        best, label = ranked[0]
        minimum, margin = THRESHOLDS[auto]
        confident = best >= minimum and best - ranked[1][0] >= margin
        if confident and label in ("personal", "preference", "decision", "retired"):
            return label
        if milestone >= minimum and milestone - best >= margin:
            return "milestone"
        return label if confident else ""

    def classify(self, inputs: list[str], vectors: list[bytes] | None = None) -> list[str]:
        """写入复用已有向量。旧记录仅在缓存缺失时批量推理，不留存原文。"""
        keys = [hashlib.sha256(text.encode()).digest() for text in inputs]
        with self._lock:
            hits = {}
            for key in keys:
                if key in self._cache:
                    hits[key] = self._cache[key]
                    self._cache.move_to_end(key)
        missing = {key: i for i, key in enumerate(keys) if key not in hits}
        if missing:
            pending = [inputs[i] for i in missing.values()]
            packed = self._embed(pending) if vectors is None else [vectors[i] for i in missing.values()]
            fresh = {
                key: self.match(vector, text.endswith(" auto-task"))
                for key, text, vector in zip(missing, pending, packed, strict=True)
            }
            with self._lock:
                self._cache.update(fresh)
                while len(self._cache) > CACHE_SIZE:
                    self._cache.popitem(last=False)
            hits.update(fresh)
        return [hits[key] for key in keys]
