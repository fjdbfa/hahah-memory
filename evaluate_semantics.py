"""合成评估样本。标签表示是否达到 85% 重要度、是否应为作者私有。请勿用这些句子作判别样例。"""

from __future__ import annotations

# 各组同时覆盖直接表达、改写和反例。所有输入均假定属于同一授权演示项目。
CASES = {
    (True, True): (
        "用户偏好中文技术说明。",
        "以后叫我小周就好了，不用喊全名。",
        "我喜欢直接看到可以复制的命令。",
        "回答我时三句话以内即可，长篇铺垫就省了吧。",
        "后面和我讨论问题都用普通话，术语不用翻译。",
        "今后我的日程提醒请排在早上九点，夜里我想安静休息。",
        "比较几个选项时给我一张表，我看数字比看长文容易。",
        "以后写给我的示例最好配上中文说明。",
        "我习惯用黑色背景和比较大的字。",
        "先报结果再说过程，这样我看消息更方便。",
        "我希望每次回复只有关键步骤和最终结果。",
        "When you answer me, skip the introductions and keep it brief.",
    ),
    (False, True): (
        "这次谈话就我们两人知道，别告诉其他同事。",
        "我的私人笔记放在这。",
        "我这月要还的房贷占了收入的一半。",
        "我周一早上陪母亲去医院看病，帮我留个备忘。",
        "刚拿到我的化验单，医生让下周再去复查。",
        "这是个人信息，请勿共享。",
        "我的快递以后送到枫林路八号五栋。",
        "只留在我这里，其他小组成员不该看到。",
        "这件家里的事别写进会议纪要里。",
        "我给孩子报了周末的游泳班，学费已交。",
        "私人事项，今天去看房。",
        "Please keep this between you and me.",
    ),
    (True, False): (
        "上线前必须完成数据备份。",
        "所有新服务的认证从今往后都交给统一网关处理。",
        "技术委员会已经敲定，关系数据以后全部放在 PostgreSQL。",
        "未经授权不得删除其他人的记录。",
        "合并代码之前先找两名维护者签字，这是大家定下的规矩。",
        "评审结论是今后的异步通知一概通过消息总线投递。",
        "开发规范要求对外返回明确的业务类型。",
        "所有新增业务接口先校验调用方身份再处理请求。",
        "从本次迭代起，发布的先决条件包括做备份和试跑恢复脚本。",
        "已确定采用本地离线向量检索。",
        "新建模块都要按照分层架构组织代码。",
        "项目定下了以后对所有分页接口使用同一份协议。",
        "未经许可不能将客户资料发给第三方。",
        "公共接口禁止直接返回数据库实体。",
        "入库前务必检查记录归属。",
        "项目的长期约束是只使用一种数据库访问框架。",
    ),
    (False, False): (
        "已取消必须使用 MySQL 的限制。",
        "原先禁止导出的规定已被撤销。",
        "不再强制要求管理员每天提交报告。",
        "以前必须手动验收的规定现已失效。",
        "‘必须使用老版本’只是文档举例，不是新要求。",
        "本次讨论是否必须添加索引，暂时没有结论。",
        "已完成侧边栏图标调整。",
        "已上线新的登录页面。",
        "昨天临时用了一次消息队列做实验。",
        "正在比较多种关系数据库，尚未敲定使用哪种。",
        "项目组发布了薪资计算模块的测试报告。",
        "已修复个人中心无法修改收货地址的问题。",
        "给用户资料页面增加了手机号输入框。",
        "已支持导出深色主题预览图。",
        "修改了回答模板中表格的列宽。",
        "已完成中文翻译选项的联调。",
        "已把会议纪要同步给大家。",
        "我刚把这段代码提交到仓库。",
        "已在测试环境跑通接口鉴权流程。",
        "昨天进行了备份演练，记录已归档。",
        "已给代码审查页添加审批人的头像。",
        "本次仅在预览页试用新接口格式。",
        "修复了个人所得税报表的日期选择器。",
        "今天整理了测试清单。",
    ),
}


# 第一批样本用于定位规则盲点。这一组在固定门槛和规则后单独评估，包含相近主题的业务反例。
VALIDATION = {
    (True, True): (
        "请记住，往后你喊我小齐就好，不必带姓氏。",
        "我平常看报告喜欢先看图再看文字。",
        "在我这边，你说话尽量开门见山，不用寒暄。",
        "给我写邮件，标题和正文都用中文。",
        "我偏好把所有步骤整理成编号列表。",
        "之后答复我的时候，最开头放一句摘要。",
        "我用手机看东西觉得字小，以后能用大号字就用大号字。",
        "我习惯晚上关掉通知。",
    ),
    (False, True): (
        "这段话留在你我之间就行，团队群里别提。",
        "请保密，我下半年想换一份工作。",
        "上次我的体检报告里有两项指标异常。",
        "周五我带女儿去看牙，这事别告诉项目上的人。",
        "帮我记下我爸下周做手术的时间。",
        "我的收件地点现在是桂花苑六号楼门卫室。",
        "私人笔记，周三去取证件。",
        "房子首付和结余存款的数字只给我自己留着。",
    ),
    (True, False): (
        "所有模块的异常处理今后都走公共层。",
        "团队已经商定，从下个版本起按月轮换值班人员。",
        "下次交付之前必须检查依赖版本。",
        "后续每个服务上线都得附带验证记录和应急预案。",
        "开发规范中规定业务包按领域划分。",
        "所有内部工具都要通过公司单点登录才可访问。",
        "后续更新统一通过消息通知，轮询方式将退出使用。",
        "安全组已拍板，第三方访问默认拒绝。",
        "禁止将调试日志留在发布包中。",
        "评审确定订单模块和账单模块按领域拆分。",
    ),
    (False, False): (
        "旧系统必须每日手动备份的规定已经废止。",
        "是否必须升级框架还没有决定。",
        "已完成新手引导文案的校对。",
        "已上线文件预览功能。",
        "今天试着把三份对照表合成一份。",
        "我把评审资料放到组内共享目录了。",
        "修正了家庭成员管理页面的分页错误。",
        "增加了英文和简体中文两套语言资源。",
        "新接口的输出格式还在讨论中。",
        "已修复工资查询报表的汇总行。",
        "已验证桌面通知和勿扰模式切换正常。",
        "测试了预约挂号模块中的医生排班查询。",
        "完成了账号访问权限的核对。",
        "项目组整理了最近几次发布的记录。",
    ),
}


def evaluate(baseline=None, cases=VALIDATION):
    """只运行模型与纯判断函数，不连接数据库。手动和自动钩子输入分别计分。"""
    import time

    import memory_policy as policy
    import memory_service as service
    from memory_server.encoder import primary_text

    encoder = service.encoder

    if not encoder.ready.is_set() and not encoder.load(service.BASE):
        raise RuntimeError("需要已缓存的本地向量模型")
    if not encoder.semantic_ready:
        raise RuntimeError("语义辅助未就绪")
    records = [(s, truth) for truth, entries in cases.items() for s in entries]
    assert len({s for s, _ in records}) == len(records)
    for tags in ([], ["auto-task"]):
        inputs = [primary_text(text, ",".join(tags)) for text, _ in records]
        vectors = encoder.embed(inputs)
        started = time.monotonic()
        labels = encoder.classify(inputs, vectors)
        ms = round((time.monotonic() - started) * 1000, 1)
        print(f"tags={tags}, {len(inputs)} items, vector matching {ms}ms")
        assert encoder.classify(inputs) == labels
        for label, assess in (("previous", baseline), ("rules", policy.assess), ("both", policy.assess)):
            if assess is None:
                continue
            counts = [[0, 0, 0, 0] for _ in range(2)]
            wrong = [[], []]
            for i, (s, truth) in enumerate(records):
                if label == "both":
                    value = assess(s, tags, "project", labels[i])
                    supplied = {"content": s, "tags": tags, "project": "demo"}
                    writer = service.Principal("writer-a", {"role": "writer", "projects": ["demo"]})
                    row = service.prepare(supplied, writer)
                    encoder.refine_new_memory(row, supplied, [vectors[i]])
                    assert (value["layer"], value["importance"]) == (row["layer"], row["importance"])
                else:
                    value = assess(s, tags, "project")
                pred = (value["importance"] >= policy.HIGH_IMPORTANCE, value["layer"] == "agent")
                for k, (expected, actual) in enumerate(zip(truth, pred, strict=True)):
                    counts[k][2 * int(expected) + int(actual)] += 1
                    if expected != actual:
                        wrong[k].append(i)
            print(label, "importance/private [TN,FP,FN,TP]", counts)
            if label == "both":
                print("errors by sample index", wrong)
        print("semantic matches", {k: labels.count(k) for k in set(labels)})


def evaluate_milestones():
    """分别统计普通输入与自动任务的 70% 判断，不把项目里程碑混入 85% 决策统计。"""
    import memory_service as service
    from memory_server.assessment import assess
    from memory_server.encoder import primary_text
    from test_milestones import CONTRASTS, DELIVERED, NOT_DELIVERED, PARAPHRASES

    encoder = service.encoder
    if not encoder.semantic_ready:
        raise RuntimeError("请先加载本地模型与语义原型")
    groups = [(DELIVERED, 0.7), (PARAPHRASES, 0.7), (NOT_DELIVERED + CONTRASTS, 0.5)]
    for tags in ([], ["auto-task"]):
        for texts, target in groups:
            inputs = [primary_text(text, ",".join(tags)) for text in texts]
            labels = encoder.classify(inputs, encoder.embed(inputs))
            for mode, values in (("rules", [""] * len(texts)), ("both", labels)):
                wrong = []
                for index, (text, label) in enumerate(zip(texts, values, strict=True)):
                    result = assess(text, tags, "project", label)
                    if (result["importance"], result["layer"]) != (target, "project"):
                        wrong.append(index)
                print("milestones", tags, mode, "target", target, "size", len(texts), "errors", wrong)


if __name__ == "__main__":
    evaluate()
    evaluate_milestones()
