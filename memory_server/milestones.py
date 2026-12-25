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
_REVERTED = re.compile(r"已(?:经)?(?:被)?(?:回滚|撤回|回退)|回滚至|回退到|\brolled back\b", re.IGNORECASE)
# 完成动作与发布对象必须在同一个短句中。限制间隔，避免把前句的测试结果套到后续计划上。
_ACTION = r"(?:部署|上线|发布|发版|迁移|交付)"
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
# 意译只靠成功信号不够。还要有交付场景和本地向量支持，避免把日常测试进展升级。
_CONTEXT = re.compile(
    r"生产|线上|正式环境|流量|新版本|新版|新库|新集群|切流|验收|客户|交付|\bproduction\b", re.IGNORECASE
)
_OUTCOME = re.compile(
    r"现由|全量切换|收官|正式启用|签收|切至|切到|切换完毕|生效|对外提供服务|承接|迁入|接管|跑在|投入使用"
    r"|\b(?:live|completed|successfully)\b",
    re.IGNORECASE,
)


def milestone_reason(content: str, semantic: str) -> str:
    """明确交付在模型不可用时也生效。后续明确回滚撤销前面的成功判断。"""
    reason = ""
    for sentence in _SENTENCES.split(_QUOTED.sub(" ", content)):
        if _REVERTED.search(sentence):
            reason = ""
            continue
        if _UNCONFIRMED.search(sentence):
            continue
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
    return reason
