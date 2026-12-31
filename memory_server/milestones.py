"""区分已交付的项目成果与计划、示例和失败记录。只影响重要度，不参与权限判断。"""

import re

# 引用旧消息、日志样例和展示状态文案不等于再次发布。
_QUOTED = re.compile(r"""“[^“”\n]*”|「[^「」\n]*」|‘[^‘’\n]*’|"[^"\n]*"|'[^'\n]*'|`[^`\n]*`""")
_SENTENCES = re.compile(
    r"[。；;！!\n]+|\.(?=\s|$)|[，,](?=重试后|随后成功|最终成功|现已成功|但|不过|后续|下一步)"
)
_UNCONFIRMED = re.compile(
    r"[?？]|是否|能否|如果|假如|假设|示例|举例|演练|模拟|引用|文案|计划|打算|预计|准备|拟于|即将|待定"
    r"|讨论|评估|可行性|提议|建议|考虑|设想|目标是|有望|希望|尚待|将会|将由|才会|待确认"
    r"|如何|怎么|请先|请在|待办|下一步|明天|明日|下周|无法|不能|不曾|没能|马上|争取"
    r"|(?:请|需|待|要|应|会|将|再|可|能|不|没|未)(?:尽快|先|成功|正式)?(?:完成|通过验收|发布|上线|部署|迁移)"
    r"|尚未|还没|没有|并未|未能|未完成|未部署|未上线|未发布|未通过|未成功|未验收|待部署|待发布|待上线|待验收|待迁移"
    r"|失败|报错|取消|中止|终止|延期|暂停|推迟|进行中|正在|测试环境|预发布环境|沙箱|本地环境"
    r"|(?:部署|发布|上线|迁移|验收)(?:前|之前|中|时再|后再|待|尚|未|还需|将于)"
    r"|\b(?:not|never|planned|pending|failed|failure|staging|sandbox|example|if|before|will|would|should|could)\b",
    re.IGNORECASE,
)
_REVERTED = re.compile(
    r"已(?:经)?(?:被)?(?:回滚|撤回|回退|撤销推送)|回滚至|回退到|(?:随后|最终|紧急|被迫|立即|随即)(?:回滚|回退)|\brolled back\b",
    re.IGNORECASE,
)
_CONDITIONAL_ROLLBACK = re.compile(
    r"(?:如果|若|假如|一旦|必要时|计划|将会|建议|预案)[^。；;！!\n]{0,40}?(?:紧急|立即|随即)(?:回滚|回退)"
)
# 完成动作与发布对象必须在同一个短句中。限制间隔，避免把前句的测试结果套到后续计划上。
_ACTION = r"(?:部署|(?:升级(?:并|后)?|更新并)?上线|发布|发版|迁移|交付)"
_RESULT = re.compile(
    rf"(?:已(?:经)?|现已|成功|正式)(?:顺利|成功|正式)?{_ACTION}"
    rf"|(?:完成了?|做完了?)[^，,。；;\n]{{0,32}}?{_ACTION}"
    rf"|{_ACTION}(?:工作|操作|任务|流程)?(?:均|全部|都)?(?:已(?:经)?)?(?:顺利)?(?:成功|完成|完毕|结束)"
    r"|(?:数据|记录|业务|流量)(?:已|已经|全部|均已|已全部|全量)(?:迁入|迁至|切到|切至)(?:新库|新集群|新版本)"
    r"|(?:生产环境|正式环境|线上)(?:现在|已|已经|目前)(?:运行在|跑在)[^，。\n]{0,12}版"
    r"|(?:通过了?(?:最终|项目|客户|用户)?验收|验收(?:已|全部|顺利)?通过)"
    r"|\b(?:deployed|released to production|migration completed|passed acceptance)\b",
    re.IGNORECASE,
)
_NON_DELIVERY = re.compile(
    r"文档|说明|公告|脚本|指南|手册|工具|按钮|页面|接口|模块|功能|方案|配置|清单|教程|报告|记录|流程|测试|检查|审批|申请|包|率"
)
# 同步操作与远端核验分别取证。单纯备份、拉取代码和通过本地测试不能说明远端已有本次改动。
_REPO = r"(?:GitHub|GitLab|远端仓库|远程仓库|代码仓库|origin(?:/[\w.-]+)?)"
_PUSHED = re.compile(
    rf"(?:已(?:经)?|成功|完成)(?:将[^，,。；;\n]{{1,20}})?(?:成功)?(?:同步|推送|提交)(?:了)?(?:到|至)\s*{_REPO}"
    rf"|{_REPO}\s*(?:仓库)?(?:同步|推送)(?:已)?(?:成功|完成)",
    re.IGNORECASE,
)
_REMOTE_CHECK = re.compile(
    r"(?:远端|远程|GitHub|GitLab|origin)[^，,。；;\n]{0,24}?"
    r"(?:(?:核对|确认|核验|校验|验证)(?:已)?(?:通过|成功)|(?:已|已经)(?:核对|核验|验证|确认|校验)"
    r"|(?:与|和)[^，,。；;\n]{0,16}(?:相同|一致))",
    re.IGNORECASE,
)
_REPO_UNCERTAIN = re.compile(
    r"未核|未校|未验|不一致|未确认|未推送|未同步|未提交|未匹配|不匹配|有误|尚待|待核|待验|待校|待推送"
    r"|(?:权限|登录|凭据|密钥|网络|连接|签名|证书)(?:的)?(?:核验|验证|校验)"
    r"|(?:下次|准备|待|需|请|要|将|再|可|会|应|等|未|不)(?:先|再)?(?:同步|推送|提交)"
)
# 意译只靠成功信号不够。还要有交付场景和本地向量支持，避免把日常测试进展升级。
_CONTEXT = re.compile(
    r"生产|线上|正式环境|流量|新版本|新版|新库|新集群|切流|验收|客户|交付|\bproduction\b", re.IGNORECASE
)
_OUTCOME = re.compile(
    r"现由|全量切换|收官|正式启用|已启用|签收|切至|切到|切换完毕|生效|对外提供服务|承接|迁入|接管|跑在|投入使用"
    r"|\b(?:live|completed|successfully)\b",
    re.IGNORECASE,
)


def milestone_reason(content: str, semantic: str) -> str:
    """明确交付在模型不可用时也生效。后续明确回滚撤销前面的成功判断。"""
    reason = ""
    pushed = False
    verified = False
    # 表格的预期列只描述目标，里程碑使用实际结果列。
    content = re.sub(r"[，,]\s*预期(?:结果|状态)\s+[^\n]*?(?=[，,]\s*实际(?:结果|状态)\s|$)",
                     "", content, flags=re.M)
    # 只展开检查表的实际值。叙述中的引用、文案以及“是否保存”中的引文仍不参与判断。
    content = re.sub(r"^(检查结果，[^「」\n]+)「([^「」\n]+)」。$", r"\1 \2。", content, flags=re.M)
    for sentence in _SENTENCES.split(_QUOTED.sub(" ", content)):
        if not sentence.strip():
            continue
        if _REVERTED.search(_CONDITIONAL_ROLLBACK.sub(" ", sentence)):
            reason = ""
            pushed = verified = False
            continue
        if _UNCONFIRMED.search(sentence):
            pushed = False
            continue
        # 支持“已推送到 GitHub。远程提交与本地一致。”核验最多关联前一条有效陈述。
        submitted = bool(_PUSHED.search(sentence))
        if not _REPO_UNCERTAIN.search(sentence):
            if (pushed or submitted) and _REMOTE_CHECK.search(sentence):
                verified = True
            pushed = submitted
        else:
            pushed = False
        match = _RESULT.search(sentence)
        if match:
            if _NON_DELIVERY.match(sentence, match.end()):
                continue
            if "验收" in match.group() or "交付" in match.group():
                reason = "项目里程碑：交付或验收完成"
            elif "迁" in match.group() or "migration" in match.group().lower():
                reason = "项目里程碑：迁移完成"
            else:
                reason = "项目里程碑：部署或上线完成"
        elif semantic == "milestone" and _CONTEXT.search(sentence) and _OUTCOME.search(sentence):
            reason = reason or "语义判断：项目已交付或完成生产切换"
    return reason or ("项目里程碑：代码已同步且远端核验通过" if verified else "")
