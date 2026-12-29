"""V5.4 离线对照实验。每个候选启动独立进程，只读本地模型和合成样本，不打开记忆库。"""

import argparse
import json
import math
import os
import resource
import statistics
import struct
import time
from pathlib import Path
from unittest.mock import patch

import memory_policy
import memory_semantics
from evaluate_semantics import CASES, VALIDATION
from hook_summary import summarize
from memory_client import route_summary
from memory_server import encoder, project_routing
from memory_server.assessment import assess
from test_milestones import CONTRASTS, DELIVERED, NOT_DELIVERED, PARAPHRASES

MODELS = {"bge": (encoder.MODEL_NAME, 512), "qwen": ("Qwen/Qwen3-Embedding-0.6B-Q", 1024)}

ROUTING = {
    "codex-local-kb95598": [
        "已验证 9598 知识库分页接口，筛选条件与结果一致。",
        "PortalAssistant 已读取 Nacos 测试配置。",
        "405 私有云小助手通过 FileUrl 向 ADP 传递附件地址。",
        "知识库小助手已支持按业务编号引用上传后的附件。",
        "已更新知识库 portal-assistant-ins 的测试环境配置。",
        "小助手联调结论：新版通过 fileIds 关联上传后的附件。",
        "已检查私有云聊天请求，先上传原件，再按业务文件编号发送消息。",
        "知识库网关新增渠道与地域参数，检索已按来源过滤。",
        "已验证本机启动助手后通过 Nacos 定位知识检索实例。",
        "采编质效统计的接口已经支持按分支和渠道查询。",
    ],
    "shared-memory": [
        "Hahah 管理页已实现自动显示新记忆。",
        "记忆管理器已完成文件分块和向量检索。",
        "记忆工作台已验证作者私有记录不向其他 Agent 开放。",
        "整理共享记忆系统的合并建议，已确认回收站恢复成功。",
        "自动记忆后台已修复断线重连流程，会重新核对最新版本。",
        "Hahah 已调整文件解析超时，扫描件识别正常。",
        "已检查归类置信度较低时，自动记忆保存到个人空间并保持私有。",
        "笔记管理端的长轮询恢复后会核对项目计数与回收站记录。",
        "已验证钩子提取对话成果，按作者、项目及摘要内容去重。",
        "已优化多 Agent 的交接摘要，管理页可以按会话回顾自动记忆。",
    ],
    "codex-local-personal": [
        "已安排周末陪家人散步，傍晚去附近公园。",
        "对比了 9598 知识库和 Hahah 两个项目的通知机制，结论仍需验证。",
        "今天决定整理个人阅读清单，先集中读到一半的书。",
        "已记录一项未命名工作的测试思路，等确认归属再处理。",
        "买菜清单已整理，周末个人安排是先采购再做饭。",
        "已在周末个人安排里留出时间浏览 Hahah 的演示页面。",
        "已确定下周学习计划，先整理阅读笔记，再做两次练习。",
        "我曾用 Hahah，今天主要整理个人预算和旅行清单。",
        "已整理摄影练习安排，顺便看了一眼 9598 知识库的旧截图。",
        "我参考过 Hahah 界面，今天的主要任务是给摄影社排值班。",
        "已测试普通文档工具的图片缩放功能，暂时没有对应项目。",
        "代码编辑器调大了字号，便于读书时同时查阅自己的笔记。",
    ],
    "filtered": [
        "已更新密码=fixture-only-128901，请在部署后核对。",
        "配置指向地址 10.12.21.33，请在测试环境验证。",
        "启动参数已写到 D:/private/notes，请检查文件。",
        "已更新 Authorization: fake-credential-value 用于验证。",
        "是否需要新增配置以后继续联调这个接口？",
        "收到。",
        "已确认联系人邮箱 test@example.invalid，用于同步配置。",
    ],
}

# 每个问题只有一个标注答案。相邻条目特意复用主题词，避免只靠文件名就能命中。
RETRIEVAL = [
    ("服务重启后回调地址总在变怎么办", "将临时隧道替换为平台提供的固定域名。"),
    ("服务重启后程序没起来", "恢复脚本需要加入后端进程和转发服务的启动命令。"),
    ("怎么让网页自动出现新记录", "管理端长轮询收到变更事件后重新获取列表。"),
    ("界面删除一条后怎么保留当前位置", "局部移除行并延续原来的选中位置与分页。"),
    ("图片里的字存在哪", "截图的 OCR 识别结果放入文件正文。"),
    ("能给别的项目成员看截图吗", "共享文件可单独开启原图授权，默认作者和管理员可读。"),
    ("如何找回文档上周的内容", "文件被覆盖后可在版本记录中选择旧版阅读。"),
    ("删错笔记怎么办", "进入回收站，选择需要恢复的记忆。"),
    ("整理时不要动重要规则", "置顶和高重要度记录受到保护，禁止自动归档。"),
    ("为什么今天没有写入聊天摘要", "检查钩子注册状态、投递队列和网络连通性。"),
    ("离线时保存的对话如何补上", "网络恢复后由加密队列重试并按摘要标识去重。"),
    ("不确定属于哪个工程的聊天存在哪", "无法明确归类的内容进入作者私有的个人记忆。"),
    ("怎么禁止机器人修改某个项目", "在项目授权中将指定 Agent 的角色改为只读。"),
    ("怎样使泄露的令牌立即失效", "管理员轮换密钥后旧凭据失效。"),
    ("谁查看了访问密钥", "授权审计记录操作者、时间和目标账号。"),
    ("知识库的聊天消息如何带文档", "先上传附件，再向小助手发送带 fileIds 的 JSON。"),
    ("附件上传成功为何工作流还报错", "私有云需要为 ADP 提供有下载授权的 FileUrl。"),
    ("本机怎样查到测试服务但不注册自己", "Nacos 保留发现能力并关闭实例的自动注册。"),
    ("IDE 启动配置里怎么选测试环境", "在运行参数中指定 Spring Boot 的 active profile。"),
    ("历史索引能直接换维度吗", "更换向量模型需要单独重建文档和记忆索引。"),
    ("如何降低重复交接占用的上下文", "会话按需引用最新任务，避免复制多份相同摘要。"),
    ("能恢复以前隐藏的项目吗", "打开空间管理，选择已归档的项目并点击恢复。"),
    ("哪些内容可以公开给所有人", "公共层只存放适合跨项目共享的通用规范。"),
    ("没有网络还能搜索吗", "本地推理无需远程 API，向量不可用时用全文关键词查询。"),
]


def measure_semantics(model):
    """分别统计 85% 重要、私有和 70% 里程碑，额外报告漏判私有的次数。"""
    examples = [(s, key) for group in (CASES, VALIDATION) for key, items in group.items() for s in items]
    milestones = [(s, 0.7) for s in DELIVERED + PARAPHRASES] + [(s, 0.5) for s in NOT_DELIVERED + CONTRASTS]
    texts = [s for s, _ in examples + milestones]
    assert len(set(texts)) == len(texts)
    inputs = [encoder.primary_text(s, "auto-task") for s in texts]
    start = time.perf_counter()
    vectors = model.embed(inputs)
    elapsed = time.perf_counter() - start
    assert len(vectors) == len(inputs)
    labels = model.classify(inputs, vectors)
    assert any(labels)
    rows = [assess(s, ["auto-task"], "project", label) for s, label in zip(texts, labels, strict=True)]
    results = {"batch_per_s": round(len(texts) / elapsed, 2)}
    for i, metric in enumerate(("important", "private")):
        pairs = [(key[i], (row["importance"] >= memory_policy.HIGH_IMPORTANCE, row["layer"] == "agent")[i])
                 for (_, key), row in zip(examples, rows[:len(examples)], strict=True)]
        results[metric] = [sum(a == b for a, b in pairs), len(pairs)]
        results[metric + "_miss"] = sum(int(a and not b) for a, b in pairs)
    hits = sum((row["importance"], row["layer"]) == (expected, "project")
               for (_, expected), row in zip(milestones, rows[len(examples):], strict=True))
    return dict(results, milestone=[hits, len(milestones)])


def measure_routes(model):
    """复用实际摘要过滤和项目路由。被过滤的合成样本单独计分。"""
    projects = {"D:/9598知识库": "codex-local-kb95598", "D:/mcp-agent": "shared-memory"}
    aliases = dict(project_routing.ALIASES)
    aliases["codex-local-kb95598"] += ("405 私有云小助手", "私有云小助手")
    personal = project_routing.PERSONAL
    lines, expected = [], []
    filtered = 0
    for project, cases in ROUTING.items():
        for text in cases:
            safe = summarize(text, include_general=True)
            if project == "filtered":
                filtered += int(not safe)
                continue
            expected.append(project)
            proposed = next(iter(route_summary(safe, projects, aliases, personal)), personal)
            lines.append((safe, proposed))
    actual = project_routing.route_lines(model, lines, set(projects.values()))
    assert model.semantic_ready
    pairs = list(zip(expected, actual, strict=True))
    return {"routing": [sum(a == b for a, b in pairs), len(pairs)],
            "personal_to_project": sum(a == personal and b != personal for a, b in pairs),
            "filtered": [filtered, len(ROUTING["filtered"])]}


def measure_search(model):
    """使用相同无前缀的线上检索输入，测试余弦召回和热机单条编码耗时。"""
    queries, passages = zip(*RETRIEVAL, strict=True)
    corpus = [memory_semantics.unit(v) for v in model.embed(list(passages))]
    assert len(corpus) == len(queries)
    times, ranks = [], []
    for index, query in enumerate(queries):
        start = time.perf_counter()
        vector, = model.embed([query])
        times.append(1000 * (time.perf_counter() - start))
        point = memory_semantics.unit(vector)
        scores = [math.sumprod(point, doc) for doc in corpus]
        ranks.append(sorted(range(len(scores)), key=scores.__getitem__, reverse=True).index(index) + 1)
    return {"top1": [ranks.count(1), len(ranks)], "top3": [sum(r <= 3 for r in ranks), len(ranks)],
            "p50_ms": round(statistics.median(times), 2), "p95_ms": round(sorted(times)[math.ceil(.95 * len(times)) - 1], 2)}


def benchmark(choice, base):
    """维度调整仅限基准进程，严禁在运行中的服务混写不同向量空间。"""
    name, dimensions = MODELS[choice]
    packed = struct.Struct(f"<{dimensions}f")
    start, cpu = time.perf_counter(), time.process_time()
    with (patch.object(encoder, "MODEL_NAME", name), patch.object(memory_policy, "VECTOR", packed),
          patch.object(memory_semantics, "VECTOR", packed),
          patch("socket.socket.connect", side_effect=AssertionError("仅允许本地模型"))):
        model = encoder.LocalEncoder()
        if not model.load(base) or not model.semantic_ready:
            raise RuntimeError("请检查本机离线模型缓存")
        report = {"model": name, "dim": dimensions, "load_s": round(time.perf_counter() - start, 2)}
        report.update(measure_semantics(model))
        report.update(measure_routes(model))
        report.update(measure_search(model))
        report.update(cpu_s=round(time.process_time() - cpu, 2), elapsed_s=round(time.perf_counter() - start, 2),
                      peak_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1))
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Linux 离线评测，模型缓存在 BASE/models 下")
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("base", type=Path)
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    print(json.dumps(benchmark(args.model, args.base)))
