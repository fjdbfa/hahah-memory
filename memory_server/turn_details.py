"""识别同轮工程明细。只判断是否能跟随主项目，不指定项目、权限或重要度。"""

import re

# 只在已确认主项目的同轮摘要中使用。示例描述工程活动，不绑定具体项目名。
DELIVERY_EXAMPLES = (
    "处理短文本时结合语义特征和本地模型做判断。",
    "调整摘要行数的上限，字符数量限制保持不变。",
    "补齐了遗漏的记忆内容，原项目共享权限和重要度不变。",
    "继续执行隐私隔离策略，对敏感信息做过滤处理。",
    "访问权限保持隔离，输出日志时自动隐藏敏感字段。",
    "缓存恢复可用，队列将在异常时重新投递。",
    "本轮改进了处理逻辑，让相关的技术细节跟随主要任务。",
    "留下有用的简短结论，忽略没有实际信息的章节标题。",
    "历史样本评估的正确率达到百分之九十，少量结果被分到了其他类别。",
    "在隔离副本里重现这次请求，用只读方式复核生产数据，没有修改线上记录。",
    "验证时只读取已有数据，回放原来的操作步骤，未新增实际业务数据。",
    "拿历史样本在独立环境下重跑并核对结果，没有向正式库写入测试数据。",
    "发布后检查线上接口、索引和服务状态，复测确认没有重复写入。",
    "本次更新了处理流程，将提取的线索用于判断内容归属，原文不上传。",
    "新版本在本机完成分析，保留过滤后的摘要，没有产生额外的模型调用费用。",
)
_ENGINEERING = re.compile(
    r"生产(?:库|数据|环境)|正式(?:库|环境)|副本|隔离环境|独立环境|历史(?:样本|输入|请求)|"
    r"只读|只读取|线上(?:数据|现有|记录|接口|环境|服务)|测试数据|测试记忆|真实数据|"
    r"回归|复测|索引|入库|摘要|钩子|归类|项目线索|处理流程"
)
_OFF_TOPIC = re.compile(r"演示|举例|假定|未确认|归属不清|培训|赛事|相册|购物|账单|日记|阅读笔记")

# 词序和行首不作为依据。分句内的两个信号必须相关，不能用上句的“数据库”拼下句的“已备份”。
_BOUNDARY = re.compile(r"[。！？!?；;，,\n]|\.(?=\s|$)")
_NON_RESULT = re.compile(
    r"假如|如果|假设|打算|计划|预计|下一步|准备|拟于|待定|待确认|是否|能否|如何|怎么|"
    r"讨论|建议|设想|教程|示例|文案|培训|说明书|备份方案|部署方案|发布说明"
)
_ARTIFACT = re.compile(r"源代码|源码|代码库|生产库|数据库|数据文件|原件|配置")
_PRESERVATION = re.compile(r"备份|快照|打包留存|存档|还原|恢复|校验|完整性检查")
_RELEASE = re.compile(r"部署|上线|发布|回滚|升级|重启|验收|切流")
_RESULT = re.compile(r"已|完成|完毕|成功|失败|通过|生效|就绪|恢复正常|报错")
_VERSION = re.compile(r"(?<![a-z0-9.])v?\d+(?:\.\d+){1,3}(?![a-z0-9.])|新版本|正式版")
_CHECK = re.compile(r"测试|回归|回放|验收|评测|用例|健康检查|完整性检查|校验和")
_CHECK_RESULT = re.compile(r"通过|成功|失败|异常|正常|一致|跑完|结果|达标|完成|全绿|无误|符合预期")
_SERVICE = re.compile(r"服务(?:端|器)?|进程|健康检查|向量索引|管理界面")
_STATE = re.compile(r"运行正常|正常运行|恢复(?:正常|访问|运行|服务)|就绪|可用|已启动|返回\s*200|无异常")
_MODULE = re.compile(
    r"自动整理|向量索引|管理界面|自动入库|项目归类|归类规则|匹配逻辑|判定逻辑|识别(?:规则|逻辑|机制|策略)|"
    r"(?:明细|主题|项目|摘要|内容|语义|意图|归属)识别"
)
_CHANGE = re.compile(r"升级|优化|修复|验证|测试|重建|更新|改为|改用|调整为")
_REPOSITORY = re.compile(r"github|远端仓库|远程仓库|代码仓库|代码变更|提交记录|分支")
_PUBLISH = re.compile(r"推送|同步|已提交|已合并|一致")
_SAMPLES = re.compile(r"测试样本|合成样本|评测样本|回归样本|测试用例")
_MEASURE = re.compile(r"\d+\s*(?:项|条|个|组|次|份|/)\s*\d*|结果|通过率")
_CHOICE = re.compile(r"最终|继续|决定")
_LOCAL_MODEL = re.compile(r"向量模型|本地模型|离线模型|本地向量|嵌入模型")
_MODEL_USE = re.compile(r"使用|复用|采用|调用|沿用|推理|接入|切换")
_FILTER_OBJECT = re.compile(r"敏感词|敏感信息|凭据|密钥|令牌|口令|密码|token")
_FILTER_ACTION = re.compile(r"过滤|脱敏|拦截|屏蔽|误判|误收")
_COMPONENT = re.compile(r"(?:保留|采用|使用).{0,40}(?:模型|检索|索引|服务端|架构|推理)")

# 一条明细可以有多种表达方式，例如“已为源码创建快照”和“线上源码已备份”。
_PAIRS = (
    (_LOCAL_MODEL, _MODEL_USE),
    (_FILTER_OBJECT, _FILTER_ACTION),
    (_ARTIFACT, _PRESERVATION),
    (_RELEASE, _RESULT),
    (_RELEASE, _VERSION),
    (_CHECK, _CHECK_RESULT),
    (_SERVICE, _STATE),
    (_MODULE, _CHANGE),
    (_REPOSITORY, _PUBLISH),
    (_SAMPLES, _MEASURE),
    (_CHOICE, _COMPONENT),
)


def independent_context(text: str) -> bool:
    """独立事项和假设不借用同轮的语义证据。"""
    return bool(_OFF_TOPIC.search(text) or _NON_RESULT.search(text))


def semantic_candidate(text: str) -> bool:
    """仅复核有工程语境的陈述，避免普通日程或假设仅凭相似度进入项目。"""
    return bool(_ENGINEERING.search(text) and not _NON_RESULT.search(text) and not _OFF_TOPIC.search(text))


def is_delivery_detail(text: str) -> bool:
    """在规范化的摘要行中找相邻的工程信号，避免孤立动词或假设借用项目归属。"""
    # “讨论某术语不再误过滤”描述已生效的行为，仅消除该处歧义，保留其他否决条件。
    if _OFF_TOPIC.search(text):
        return False
    if _FILTER_OBJECT.search(text) and _FILTER_ACTION.search(text):
        text = re.sub(r"讨论(?=[^。；，,]{1,32}(?:不再|不会再|仍会|继续|已能|已可)(?:被)?(?:误)?(?:过滤|脱敏|拦截|屏蔽|判为))", "", text)
    if _NON_RESULT.search(text):
        return False
    for clause in _BOUNDARY.split(text):
        for subject, action in _PAIRS:
            for match in subject.finditer(clause):
                # 保留短枚举和修饰语的空间，长段落两端的信号不互相佐证。
                if action.search(clause, max(0, match.start() - 32), match.end() + 32):
                    return True
        # 归纳一组发布事项时可能只列出步骤，没有“已完成”一类的结果词。
        if len(clause) <= 48 and _RELEASE.search(clause) and _CHECK.search(clause) and _PRESERVATION.search(clause):
            return True
    return False
