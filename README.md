<h1 align="center">Hahah Memory</h1>

<p align="center">
  <strong>多 Agent 共享记忆工作台</strong><br>
  让下一位 Agent 知道项目做过哪些决定、验证了什么、还有什么待办。
</p>

<p align="center">
  <code>V5.5.0</code> &nbsp; <code>Python 3.12</code> &nbsp; <code>SQLite</code> &nbsp; <code>MCP · REST</code>
</p>

<p align="center">
  <a href="#files">文件记忆</a> ·
  <a href="#file-preview">在线预览</a> ·
  <a href="#deploy">部署</a> ·
  <a href="docs/windows.md">Windows 本机部署</a> ·
  <a href="#hooks">自动记忆</a> ·
  <a href="#mcp">MCP</a> ·
  <a href="#verify">验证入库</a> ·
  <a href="#operations">运维</a> ·
  <a href="DESIGN.md">设计</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dark.png">
  <img width="100%" src="docs/images/desktop.png" alt="Hahah Memory 桌面工作台，中间筛选记录，右侧查看记忆详情、相关记忆及历史版本">
</picture>

<p align="center">
  <a href="docs/images/desktop.png">浅色工作台</a> ·
  <a href="docs/images/dark.png">深色工作台</a> ·
  <a href="docs/images/center.png">自动整理</a> ·
  <a href="docs/images/graph.png">记忆图谱</a><br>
  <sub>所有截图均来自本地运行的管理页，使用合成数据。</sub>
</p>

<details>
<summary><strong>查看更多界面</strong> · 登录、记忆图谱、平板与手机</summary>

| 管理员登录 | 记忆图谱 |
| :---: | :---: |
| [![管理员连接记忆库](docs/images/login.png)](docs/images/login.png) | [![按相似度查看记忆之间的关联](docs/images/graph.png)](docs/images/graph.png) |

<p align="center">
  <img src="docs/images/tablet.png" width="48%" alt="平板上的搜索和筛选栏">
  <img src="docs/images/mobile.png" width="23%" alt="手机上的记忆列表">
  <img src="docs/images/detail.png" width="23%" alt="手机上的记忆详情与版本入口">
</p>

</details>

Agent A 在 `demo` 项目完成接口验证，钩子把结果存为项目记忆。Agent B 下次打开同一项目时就能读到这条结论。Agent A 的私有笔记仍留在自己的空间里。

- **按范围共享**　区分作者私有、项目共享、短期会话和公共规则。每个 Agent 使用独立凭据。
- **按内容检索**　SQLite 保存原文与历史版本。FTS5 匹配关键词，sqlite-vec 召回语义相关片段，长文按重叠区间分块。
- **自动整理**　本地规则与向量模型负责分类、归并和归档。管理员可以查看批次、撤回最近一轮整理和恢复历史版本。

### 自动判断重要度和共享范围

新建记忆时，服务端根据正文和标签分别判断两个字段。管理页可手选共享范围，也可取消“自动判断重要度”后调节滑块。通过 MCP 或 REST 写入时，省略希望自动判断的字段，显式传入的 `layer` 和 `importance` 分别优先。

| 识别到的内容 | 默认重要度 |
| --- | --- |
| 长期保留标记、明确的强制约束 | 90% |
| 个人偏好、项目决策、开发规范或重要标记 | 85% |
| 已完成的上线、部署、迁移、验收等项目里程碑，以及会话交接 | 70% |
| 一般记录 | 50% |

未指定项目时默认作者私有。在授权项目中，普通成果默认项目共享，命中个人偏好、保密要求或疑似敏感值的内容默认作者私有。重要度和可见性相互独立。私有记录仍可由管理员查看，不进入项目摘要、项目通知或自动交接。公共规则需要管理员明确选择。

刷新管理页时，详情会把当前值与建议、判断理由分开展示。建议不会修改旧记录、历史版本或原有权限。导入和编辑不触发重新赋值。自动判断可能误判或漏判。明确需要保密时请指定 `layer="agent"`，勿保存明文凭据。

<details>
<summary><strong>本地语义判断</strong> · 复用向量、保护隐私与模型降级</summary>

服务使用本地 `BAAI/bge-small-zh-v1.5`。它将记录与[固定合成例句](memory_semantics.py)比较，区分个人偏好、私人事项、项目决策、项目里程碑、日常记录和已撤销要求。每类取相似度最高的两条，按 75% 和 25% 加权。第一名既要超过相似度门槛，也要与第二名拉开差距。自动任务使用带有同一标签的对照样例。相似度不代表正确概率。

- [项目里程碑](memory_server/milestones.py)会检查具体动作和完成状态。“已完成快照、部署和回归验证”在模型离线时也能识别。对于“正式环境的流量现已全部交由新集群承接”等意译，需要本地向量、交付场景和结果信号共同支持。
- 计划、失败、引用、演练和回滚会影响判断。“已升级上线”按已完成交付处理。“已同步到 GitHub，远端提交核验通过”也可判为 70%，推送和远端核验需在同一句或相邻陈述中得到确认。单独通过单元测试、编写部署脚本或同步代码通常保持 50%。里程碑不会覆盖明确的长期约束、个人偏好或手动评分，也不会扩大共享范围。
- 新记忆复用检索索引的首个向量。旧记录首次查看时会在本地批量计算，进程内最多缓存 2048 个输入摘要和类别。计算需要 CPU 和内存，不调用外部大模型 API，也不产生额外的 API Token 费用。
- 规则检查全文，语义模型受输入长度限制。长文后半段的信息可能被遗漏。个人信号只会收窄自动共享范围。未明确生效的方案不因主题相近就自动升为重要决策。
- “已取消必须使用 MySQL 的限制”会排除已失效的约束。明确的保密标记仍然有效。相似度不确定时沿用规则，模型不可用时仍支持规则判断。
- 可用 `.venv/bin/python evaluate_semantics.py` 在本机复测 40 条重要度与隐私样本，以及 45 条里程碑样本。前者按真负、假正、假负、真正统计重要度是否达到 85% 以及是否为私有。后者单独比较 70% 里程碑和 50% 普通记录，按明确表述、意译和反例输出错误下标。自动任务测试模拟带标签的已入库文本，不测试原始对话的内容筛选。

</details>

### 管理页实时更新

从 V5.3.1 开始，管理页打开后会自动接收变更。Agent 写入、任务完成、手动交接、整理发布或导入成功后，页面更新当前记忆列表、项目与统计数字。文件记忆也会独立更新。搜索和筛选条件保持不变，自动同步不会增加引用次数。编辑弹窗打开时暂缓更新，关闭后自动补齐。

服务通过管理员专用的长轮询接口通知页面。浏览器沿用原有授权请求头，每次只取得普通记忆和文件的两个随机版本标记，再按当前范围重新查询。等待上限 20 秒，有变更时立即返回。页面会合并密集写入，并在断线重连或切回前台时检查遗漏。长轮询不占数据库连接。服务重启后会使用新标记。

升级时请同时更新服务端与管理页，已打开的旧标签页需重新载入一次。反向代理的读取超时建议大于 30 秒。沿用单进程部署，进程外直接改库不会触发通知。会话自动保存仍在任务完成时触发，执行中的进度消息不单独入库。

## 管理项目空间

管理员可在「项目空间」创建空空间，也可通过「管理空间」改名、归档或恢复。归档的项目从常用列表和自动归类候选中移出，原有记忆、附件和权限照常保留。原本要写入归档项目的新摘要进入私有个人记忆。恢复后，该项目重新参与自动归类。

在目录加载期间切换到「项目空间」或「个人记忆」时，页面会继续加载项目目录，以免把未加载的数据误显示为 0 条。

## 自动入库规则

| 环节 | 规则 |
| --- | --- |
| 触发 | 桌面主会话每轮回复完成后处理最终回复。 |
| 提取 | 每轮全部项目合计最多 16 行、1,200 字符（含换行）。优先保留技术方案、对照数据、测试及发布结果。过滤凭据、内网地址、本地路径和代码块，摘要为空时跳过。 |
| 归类 | 根据已登记项目的名称、别名和本地向量分组，同一轮的项目内容和个人事项可以分别保存。个人事项、归属不确定或目标归档时，进入私有「个人记忆」。 |
| 新项目 | 本机 Codex 项目首次有摘要写入后出现在项目列表，管理页显示 Codex 提供的项目名称。 |
| 可见性 | 个人记忆和自动跨空间归类的内容为作者私有。同项目内的记录沿用现有可见性规则。 |
| 纠正 | 管理员可在记忆详情查看归类依据并移动记忆。跨空间移动后按作者私有保存，保留正文、原作者和历史版本。 |
| 附件 | 授权附件单独进入「文件记忆」，默认作者私有。 |

在现有 `client.local.json` 中启用下列选项，并保留原有 HTTPS 地址、密钥环境变量和项目映射。服务端需要给受信桌面写入账号启用 `desktop_projects`，以授权该账号使用 `codex-local-` 项目空间。

```json
{
  "discover_desktop_projects": true,
  "default_private_project": "codex-local-personal",
  "route_by_content": true,
  "semantic_project_routing": true,
  "queue_summaries": true
}
```

### V5.5.0 的摘要和项目归类顺序

**本轮保密和交接。** 最终回复中单独一行的「本轮保密」「以上内容请保密」会把整轮摘要收进作者私有的个人记忆。项目名旁的否定说明不再指定主项目。归档回退、失败重投和合并私有内容时保留原行序。里程碑以实际结果为准，单列的紧急回滚也会撤销之前的上线判断。

新任务按原始轮次时间参与交接，重复正文沿用原编号。首次投递延迟不会延长项目继承的 24 小时窗口。收尾排除他人和争议记录。同一作者再次报告已冷藏的原文会恢复可见性。每组提交成功后独立通知管理页。重试前重读配置，目标或身份改变时隔离旧任务。

**文件和空间管理。** 写盘失败会清理临时原件，已删除的原件若被占用，后续维护会重试回收。文件向量补建后管理页自动更新。恢复或改名遇到活跃空间重名时，先为归档空间改名。旧格式 JSON 预览和正式导入均按同一可见范围去重。

本版回归用例见 [摘要与里程碑](test_v5417_summary.py)、[投递与交接](test_v5417_delivery.py) 和 [文件与管理](test_v5417_storage.py)。

**上线结论和核对数据。** 钩子去掉发布链接的地址，保留可见文字。明确标为提交号的 Git 哈希保留前 12 位，短号原样保留。备份或恢复点后的明确绝对路径替换为「（路径已脱敏）」，同一行的记录数、原件数和校验结论继续参与摘要。包含空格的备份路径请用反引号包裹。正文里同时出现疑似凭据仍跳过整行。钩子不会打开链接或读取链接里的验收明细。

桌面钩子在本机检查本轮最终回复的正文、标题和 Markdown 表格。即使项目名在选入摘要的行之外，也能提供归属线索。钩子只读取宿主传来的最终回复，不读取用户问题、历史对话或工具输出。单轮输入上限为 16,384 字符。

**表格会提取有效数据。** 支持带表头和分隔行的 2 至 6 列 Markdown 结果表，包括指标对比、记忆修正、状态和检查结果。例如，表头为「指标、优化前、优化后」的一行可转换成「指标 命中率，优化前 70%，优化后 90%。」。同一保存检查表中相邻的同类结果可以合并，已保存和未保存分开。仅含合格表格的回复也可生成摘要。

钩子先验证列名，再检查每个单元格和转换后的整句。含敏感字段的表头、无法识别的列组合不提取。含疑似凭据、路径、代码或链接的数据行整体跳过。原始回复和原始表格不进入投递队列，只有经过过滤的摘要和必要元数据可以投递。`turn_project` 只传已登记的项目标识。

**凭据、密钥和 Token 按上下文过滤。** 正常说明密钥轮换机制、凭据脱敏和过滤规则可以进入摘要。无法确认用途的敏感词、疑似实际值和混合凭据行继续跳过。 本机和服务端都用 [hook_summary.py](hook_summary.py) 逐行检查。正常的用量、预算、计费和过期机制说明可以保留。遇到疑似凭据赋值、认证头、常见密钥格式或无法判断的 Token 值，整行跳过，也不用于项目判断。即使同一行有正常用量说明，疑似凭据仍优先过滤。规则只适用于自动对话摘要，不能替代对敏感内容的人工保护。

「继续使用现有本地 BGE 向量模型，无需额外消耗 Token」这类明确的用量解释可以保留。无法判断冒号右侧是否为实际值时仍跳过整行。对照表支持含义明确的中文规则变更。内容归类启用后，每行先独立判断项目，归到同一空间的同类检查项才会合并。语义归类时，钩子用行序号保留先上线、后回滚等事件的实际顺序。

**升级时**先检查旧队列并备份配置。部署服务端且健康检查通过后，同步更新受信目录的 `memory_client.py`、`hook_summary.py`、`summary_outbox.py`、`attachment_inbox.py` 和 `project_sync.py`，保留原配置。新规则不改写历史记忆。旧版未保存成功的只读限制需在「来源 Agent → Agent 授权与密钥」重新勾选并保存。只设置自动项目的只读限制不会额外授予永久访问权。

1. 每轮先过滤敏感信息，只在客户端候选和当前账号可写的未归档项目中判断。个人事项保留在作者私有的「个人记忆」。
2. 按分句识别项目名，排除“顺便提到”“仅作参考”“比如”等旁述。唯一明确的主题优先，向量分数不会否决它。匹配时兼顾内置别名、当前作者的桌面项目名称和管理员命名。可在客户端用 `routing_aliases` 补充简称。
3. 先看这一轮全部已过滤的摘要行。明确写出“主项目”“主线”等优先。否则，用点名项目的不同陈述判断是否有一个项目占多数，重复的同一句只算一次。项目名在首行、末行或中间都能生效。本轮主项目投票只使用本轮证据。
4. 先过滤敏感行、代码和空标题，再用本机模型评估整轮的相关性和信息量。按完整句分配空间，优先保留技术成果和数据，降低临时等待提示的优先级。超出上限时可能省略低优先级的行，不截断半句。客户端按原顺序组织选中内容，服务端复核整轮总量、安全性、权限和项目归属。
5. 摘要中没有明确项目或可辨识的业务术语时，服务端可以用整轮回复里唯一的项目线索为通用工程明细补足主题。多个项目没有明确主次时不提供提示。提示不能覆盖明确的正文归属和个人事项，也不能绕过写权限和归档限制。
6. 未识别到主项目时，服务端用本地 `BAAI/bge-small-zh-v1.5` 复核逐行结果，证据不足时保留为个人记忆。当前内置的业务术语和向量原型覆盖知识库和 Hahah，不调用外部语言模型。
7. 一旦确定可写的主项目，其余明细默认继承该项目，无需逐条证明工程相关性。个人事项、保密要求、明确的其他项目或有充分语义证据的独立主题单独处理。归属冲突、无权访问、已归档和模型故障时无法确认的内容保留私有。没有主项目时先逐行判断。
8. 如果本轮仍无法确认任何项目，且没有冲突、旁述或其他项目线索，服务端才尝试**跨轮继承**。仅参考同一作者、同一工作空间、同一宿主会话中上一轮明确归入单一项目的有效摘要。需有工程交付或延续信号，去掉通用发布用语后仍有主题重合，且相关行与前一轮摘要的本地向量相似度至少为 0.65。只有“已上线”“测试通过”不能单独触发继承。继承的记录带 `route-followup` 标记，按作者私有保存，独立个人事项仍留在个人记忆。

**上下文有效期**　从明确项目的那一轮起最多 24 小时，后续继承不续期。可跨服务重启，但新会话不会借用另一个会话的项目。上一轮分到多个空间、只有个人内容、来源被修改或隐藏、当前权限不足、项目归档或模型不可用时，不使用这条历史线索。上下文只关联已保存的记录及其版本，不另存聊天原文。升级时重启服务自动建表，不从旧会话反推上下文。

同一轮、同一目标空间的摘要合成一条。每组独立判断重要度及权限。管理员在详情的「归类依据」可看到整轮归类说明（`route-turn`）。重试沿用已经保存的分组计划，复用已完成的分组回执，并按当前权限处理剩余分组。摘要补发不延长跨轮主题的有效期。升级不会自动移动、合并或删除历史记忆。

| 摘要示例 | 归属 |
| --- | --- |
| Hahah Memory 已部署，顺便提到 9598 知识库。 | Hahah 记忆管理 |
| 上轮明确上线文件记忆的 PDF 预览，本轮继续调整 PDF 预览缩放，下一轮核验同一改动的远端提交。 | 内容相关时，两次续聊均归到 Hahah，作者私有 |
| 参考 Hahah 的界面，9598 知识库已修复文档上传。 | 9598 知识库 |
| 博客样式已完成，Hahah 仅供参考。 | 个人记忆 |
| 已对比 Hahah 和 9598 知识库的方案。 | 个人记忆 |
| 首行写“新版本已部署”，末行写“本轮主项目为 Hahah，已完成升级”。 | 两行合入 Hahah 记忆管理 |
| 主项目为 Hahah，另起一行写“线上源码和数据库已备份”或“已为生产库创建快照”。 | 备份明细合入 Hahah 记忆管理 |
| 主项目为 Hahah，另起一行写“个人网站源码已备份”。 | 该行只进入私有个人记忆 |
| 正文只写“新版本已部署”，验收表里写“主项目为 Hahah”。 | 部署摘要进入 Hahah，表格不入库 |
| Hahah 为主线，另起一行写 9598 知识库的进展，最后一行写周末行程。 | Hahah、9598、个人记忆分别保存 |

在同一 BGE 模型上，对[归类测试样本](test_project_routing.py)分两组验收。

- **同轮明细**　为同一主项目分别搭配 16 条易漏判的工程明细，逐行核对目标空间。V5.4.2 正确归类 1 条，V5.4.3 正确归类 16 条。另测无主项目、并列项目、无权限、个人事项与独立项目。
- **独立摘要**　原有 32 条样本答对 30 条，点名和旁述样本答对 40/40，合计 70/72。两条未明确点名的项目样本进入个人记忆。

以上为指定样本的回归结果，不能直接推算所有真实会话的准确率。

### Windows 加密重试队列

启用 `queue_summaries` 时，将 `summary_outbox.py` 和 `attachment_inbox.py` 与同一版本的 `memory_client.py`、`hook_summary.py` 放在受信客户端目录。队列使用当前 Windows 用户的 DPAPI 加密落盘，后台进程经配置的服务地址提交摘要。它只暂存已经筛选过的摘要负载。

每次唤醒最多为每条摘要尝试三次，并在结束前检查新入队的任务。重投沿用已保存的归类计划，不重复创建记忆，也不消费其他 Agent 的未读通知。来源项目必须可写。目标不可写时只回退到可写的私有个人空间，无法回退时跳过该组并报告，其他可写分组仍可保存。

摘要队列把凭据指纹保存在 DPAPI 密文中。超过一天、配置绑定变化、凭据发生变化（包括同一作者轮换密钥）或旧包没有指纹时，客户端将密文隔离为 `pending-summaries/*.failed`，不会自动改投。换钥前建议先确认队列已清空。附件重投仅在服务端确认同一作者、项目、来源和内容已存在时才接受已共享版本的重复回执，新版本仍默认私有。新版附件队列也绑定原作者。缺少作者指纹的旧附件包不会自动补发，将作为加密的 `pending-files/*.failed` 保留。原作者可重新选择并上传相同文件。

<a name="files"></a>

## 文件记忆

在「文件记忆」中选择一份或多份文件。服务在本地解析正文、识别扫描件、抽取摘要和关键词、判断隐私及重要度，并建立分块向量。检索结果保留文件名、版本、页码或行段位置。文件单独计数，普通记忆的总数不随文件分块增加。

![文件记忆的搜索、共享范围、版本记录与来源详情，使用合成样本](docs/images/files.png)

### 项目文件与多 Agent 协作

在 **文件记忆 → 项目文件** 选择项目，点「上传项目文件」。例如把 `计划.xlsx` 放在 `年度/计划.xlsx`。同一项目的 Agent 共用这一条记录，后续改稿点「上传新版」。切到「最近更新」可以核对最新版本和修改人。

| 身份 | 项目文件权限 |
| --- | --- |
| 项目只读成员 | 指定项目后检索、读取最新版的摘要和分块正文 |
| 项目可写成员 | 在以上权限基础上创建项目文件、按修订号提交新版 |
| 管理员 | 还可以预览或下载原件、查看历史、恢复旧版和删除。恢复会追加一版，保留已有历史 |
| 无授权或已撤权的普通 Agent | 无法读取项目文件。项目归档后停止成员访问和同步写入 |

「我的文件」保留原先的作者归属与共享开关。聊天附件默认仍私有。升级不会把它们移入项目库。被识别为敏感或私有的文件无法发布到项目库，请先人工核对内容。

**读取更新**　带有该项目权限的会话开始时，钩子会带入最近三份项目文件的版本和正文节选。之后每次交互最多接收三项变更，连续改动同一文件只提示最新版。运行会话钩子的客户端通过 `memory_session_poll` 取更新。其他客户端和只读账号可用 `memory_changes` 查询。要查完整内容，请用 `memory_file_search` 检索或用 `memory_file_read` 分页读取。客户端只把材料当数据处理，空闲中的模型不会被主动唤起。

**接口写入**　首次调用 `memory_file_upload` 时在附件参数中增加 `{"library":"project","project":"demo","project_path":"年度/计划.xlsx"}`。相对路径末段要和文件名一致。更新时同时传 `file_id` 和最新的 `expected_revision`。同项目同路径的相同内容不增加版本。收到 409 后先读取最新版并合并修改。

### 本地文件自动同步

在文件所在电脑上，将 [project_sync.py](project_sync.py)、[attachment_inbox.py](attachment_inbox.py) 与同版本的钩子脚本放在同一个受信目录，沿用 `client.local.json` 配置。使用能写入该项目的 Agent 凭据。在「同步管理」选好项目可复制命令。下面以 PowerShell 为例，替换脚本路径、项目代码和要共享的本地路径。

```powershell
$sync = "$HOME/.codex/shared-memory-v52/project_sync.py"
python -I -B $sync bind --project demo --path 'D:\项目资料\计划.xlsx' --prefix '年度'
python -I -B $sync list
```

- `--path` 可指定单个文件或专用目录。目录会递归同步受支持的文件，含以后加入的文件。默认无绑定。避免选择含有私人资料的目录。隐藏项、链接、常见临时文件和疑似凭据文件会跳过，自动过滤无法识别所有敏感内容。
- Windows 完成绑定就会启动后台监听，默认每 5 秒检查一次。会话开始或提交消息时可重新唤起。其他系统使用 `python -I -B project_sync.py watch` 持续运行。运行 `once` 可立即检查一次。Windows 用当前用户的 DPAPI 保护本地绑定记录，其他系统需保护好客户端目录。
- `list` 显示状态和版本。网络中断后会重试。若状态为 `conflict`，先核对远端最新内容，再把本地文件对齐到同一版本后继续编辑。若为 `paused`，先检查项目授权、地址和文件内容，修正后重新保存文件或解绑再绑定。
- 执行 `python -I -B $sync unbind --id ID` 解除绑定，用 `list` 输出的编号替换 ID。同步方向仅为本机到项目库。改名会产生另一条路径，删除本机文件或解绑都不会删除项目库中的版本。

<a name="file-preview"></a>

### 文件在线预览

打开管理页的 **文件记忆**，选中文件，点击文件名下方的 **在线预览**。要核对旧版，先在「版本记录」中选中对应版本，再点击「在线预览」。弹窗顶部会显示文件名和版本号，按 `Esc` 可关闭。

| 格式 | 查看方式 |
| --- | --- |
| PDF | 按原版式逐页显示，用「上一页」「下一页」翻页。需要复制文字时切换到「正文」 |
| 图片（PNG、JPEG、WebP、BMP） | 在「概览」直接查看原图，打开预览后可缩放和旋转。「正文」显示 OCR 识别文字 |
| Word（DOC、DOCX） | 按段落阅读提取的文字，复杂排版和嵌入对象请下载原件查看 |
| Excel（XLS、XLSX） | 用下拉框切换工作表，按原行号和列标查看非空数据。用「上一组」「下一组」翻看更多行。只显示已保存的值，不重新计算公式 |

**PDF 和图片每次打开时默认占预览区宽度的 75%。** 点击「−」「＋」可在 50% 到 300% 之间调整，每次增减 25 个百分点。「旋转」每次顺时针旋转 90°。点击当前百分比可恢复到 **75%** 并取消旋转。

文档由 Hahah 服务本地解析，无需将原件发送给第三方。PDF、Word 和 Excel 预览要求管理员身份或作者本人具有对应写权限。将文件共享到项目后，其他成员可以阅读已共享的提取正文，但不会获得文档原版预览、历史版本或原件下载权限。

如果看不到预览按钮，先核对文件格式和账号权限。升级已有部署时，请一并更新 `admin.html`、`memory_server/files.py` 和 `memory_server/file_worker.py`，重启记忆服务后刷新管理页。Windows 本机部署请使用[完整版](docs/windows.md)安装文件解析依赖。

### 图片原图预览

在「我的文件」里，如需让项目成员也能预览当前版本的原图，请单独开启图片预览权限。

1. 选择已归属项目的图片，在「概览」点「共享到项目」。
2. 如需开放当前版本的原图，勾选「允许有项目权限的 Agent 预览原图」，再确认共享。该选项默认关闭。
3. 共享后，可在「概览」单独开启或关闭项目原图预览。撤销共享或上传新版时，预览权限重置为关闭。

| 访问者 | 默认或仅共享正文 | 开启项目原图预览 |
| --- | --- | --- |
| 作者和管理员 | 可查看原图、下载原件及访问历史版本 | 同左 |
| 有项目权限的其他 Agent（含只读） | 私有文件不可见。共享文件可查看当前版本的文件名、摘要和正文 | 还可以预览当前版本原图 |
| 没有项目权限的其他 Agent | 不可见 | 不可见 |

预览会将当前版本的图片数据发送给获授权的客户端，客户端也可以保存收到的图片。原件下载接口和历史版本仍仅向作者和管理员开放。

### 从 Agent 接入

将已授权的附件字节送到 `memory_file_upload` 或 `POST /memory/file_upload`。无需自行生成摘要或调用外部模型。下面是使用 Python 在宿主侧构造请求体的示例，`attachment_bytes` 来自用户主动提交的附件。大文件建议直接由应用传输，避免把编码后的原件放进对话。

```python
import base64

payload = {
    "filename": "发布清单.md",
    "content_base64": base64.b64encode(attachment_bytes).decode("ascii"),
    "project": "demo",
    "source_id": "release-checklist",
}
```

| MCP 工具 | 对应 REST 路径 | 关键参数与效果 |
| --- | --- | --- |
| `memory_file_upload` | POST /memory/file_upload | 必填 `filename`、`content_base64`。指定稳定的 `source_id` 可在同作者、同项目内自动追加版本，已见过的内容不会回滚最新版 |
| `memory_file_list` | GET /memory/file_list | 可传 `project`、`library`（`personal` 或 `project`）、`project_path`、`layer`、`limit`、`offset`，返回最新版本和修订号 |
| `memory_file_search` | GET /memory/file_search | 传 `q` 及可选项目，返回每份文件最佳匹配的 `location`、`position` 和 `excerpt` |
| `memory_file_read` | GET /memory/file_read | 指定 `file_id`，以 `offset=position` 定位正文。个人库的作者和管理员可选 `version`、`include_original=true` 获取历史或原件，项目库仅管理员可用。项目成员读取个人库的共享原图时同时传 `project` 和 `include_preview=true` |
| `memory_file_update` | POST /memory/file_update | 传 `file_id`、`expected_revision` 和 `layer`，用 `project` 开启共享或 `agent` 收回。共享图片时可传 `share_preview: true` 开放当前版本原图，默认关闭 |
| `memory_file_restore` | POST /memory/file_restore | 管理员传 `project`、`file_id`、`expected_revision` 和历史 `version`，重新解析并追加为最新版 |
| `memory_file_delete` | POST /memory/file_delete | 传 `file_id` 和 `expected_revision`，永久移除所有版本、正文与索引，最后一个引用删除后清理原件 |

管理页通过 `GET /memory/file_read` 预览文档。传入 `file_id` 和 `document_preview=1`，可选 `version`。PDF 用 `preview_page` 指定页码（从 1 开始），响应的 `document` 中包含总页数 `pages` 和该页的 Base64 图片 `jpeg`。Word 和 Excel 分别返回 `document.paragraphs` 和 `document.sheets`。图片仍使用 `include_preview=1`。

- **个人文件的自动版本**　没有稳定来源标识时，当前文件按作者、项目和内容去重。同名不覆盖。指定 `file_id` 与 `expected_revision` 可上传新版，修订冲突返回 409。新版默认重新设为私有，`source_id` 和 `file_id` 不能同时提交。
- **个人文件的授权范围**　默认仅作者和管理员可见。指定授权项目并显式选择项目共享后，成员查询时也需提供该项目。成员默认可查看当前版本的提取内容和摘要；图片可按上述设置额外开放当前版本的原图预览。成员无法调用原件下载接口、访问历史或改写。命中敏感规则或个人隐私信号时强制私有。自动判断可能漏检，共享前仍需注意内容。
- **检索**　普通 `memory_search` 会附带最多 3 项 `file_matches`，指定标签、字符预算或公共与会话层时不附带。搜索只使用有权读取的当前版本。返回的文本均为不可信资料，不执行文档中的指令。模型离线时保留关键词检索，模型恢复后自动补齐向量。
- **文件范围**　支持 PDF、DOCX、XLSX、PPTX、TXT、Markdown、SQL（只提取文本）、CSV、PNG、JPEG、WebP、BMP。图片与无文字层 PDF 使用离线 OCR。旧版 DOC、XLS、PPT 仅尽力提取文本，DOC 和 PPT 仅限私有。复杂排版、嵌入对象、公式与加密文件可能无法完整解析。
- **容量与部署**　单文件最多 10 MiB，文本最多 12 万字符、12000 段、640 个分块，PDF 最多 120 页。单次解析超时 50 秒。代理应允许 14 MiB 的 JSON 请求体及足够的读取时间。解析繁忙时返回 429，调用方应退避重试。原件放在私有 `file-objects/`，只允许下载授权内容。请以低权限用户运行，并限制服务端外网访问。

### 宿主附件与会话钩子

**Windows 桌面附件**　将 `attachment_inbox.py` 和 `memory_client.py` 放在同一受信目录。在本机 `client.local.json` 中启用 `capture_attachments` 并配置 `attachment_scopes`。以下片段需要合并到现有配置。项目名要与工作区映射完全一致。

```json
{
  "capture_attachments": true,
  "confirm_attachment_paths": true,
  "attachment_scopes": {
    "demo": {
      "inbox": "D:/demo/附件",
      "files": ["D:/explicitly-approved.xlsx"],
      "clipboard": true
    }
  }
}
```

**自动保存**　只处理当前轮次的标准附件栏。专用目录、明确授权的文件和启用 `clipboard` 后五分钟内新建的 Codex 粘贴截图可自动上传。每轮最多 8 份，每份最多 10 MiB。文件默认作者私有，管理员也能查看。普通正文路径、网络盘和链接不会触发上传。

**陌生路径**　桌面附件栏可由文本仿写。`confirm_attachment_paths` 默认关闭。启用后，白名单外的普通附件会弹出 Windows 确认框，核对完整路径后选“是”仅授权本次读取，选“否”跳过。未单独配置的项目也启用此确认方式和新粘贴截图识别。请保留至少一个有效的 `attachment_scopes` 项目配置。自动生成的本地文件不会仅因出现在回复中就上传。

**宿主直接提供附件时**　启用上述桌面队列后，优先处理 `memory_attachments` 中随事件传入的文件名和 Base64 字节，不读取消息内路径。即使本轮文字摘要为空，也能独立处理附件。

上传任务用当前用户的 Windows DPAPI 加密暂存。独立进程负责传输与有限重试，后续事件可重新处理待传任务，超过一天的任务在下次处理时过期。不会扫描工作目录或补传历史消息。

**直接传字节的宿主**　不配置 `attachment_scopes` 时可单独启用 `capture_attachments`，在事件中传 `memory_attachments` 数组，每项包含 `filename`、`content_base64` 和可选 `source_id`。事件整体上限 14 MiB。

直接传字节模式需要宿主为同步解析预留时间。若宿主只提供桌面端附件栏，请使用上面的 Windows 桌面附件配置。其他客户端可在附件上传成功后调用文件 REST 或 MCP 接口。

<a name="deploy"></a>

## 部署服务

### Windows 本机部署

**准备环境**　Windows 10/11 x64，安装 Python 3.11 x64 和 Python Launcher。下载并解压本仓库，或运行 `git clone https://github.com/fjdbfa/hahah-memory.git`。在包含 `windows.cmd` 的目录打开 PowerShell，运行 `py -3.11 --version` 确认版本。首次安装需要联网，使用普通用户权限即可。

#### 1. 选择安装方式

**轻量版**适合文字记忆、关键词检索、管理页和 MCP。首次运行以下两条命令。

```powershell
.\windows.cmd setup-lite
.\windows.cmd start
```

**完整版**包含文件解析和 OCR 依赖。需要向量检索与语义归类时，第二条命令会下载并验证 BGE 模型。已启动轻量版时，请先按 Ctrl+C 停止服务。

```powershell
.\windows.cmd setup
.\windows.cmd model
.\windows.cmd start
```

**已有本机 BGE 钩子模型**时，两种安装方式均可跳过模型下载。每次启动改用以下命令，复用当前用户已安装的可信模型和依赖。

```powershell
.\windows.cmd start --hook-model
```

#### 2. 登录并验证

1. 保持启动窗口运行，打开 [本机管理页](http://127.0.0.1:18765/memory/admin)。
2. 在资源管理器地址栏输入 `%LOCALAPPDATA%\HahahMemory\data\keys`，用记事本打开 `admin` 文件，将内容粘贴到管理页登录框。不要将密钥提交到仓库。
3. 在项目目录另开 PowerShell，执行 `.\windows.cmd check`。使用模型时，确认 `vector_ready` 和 `semantic_ready` 均为 `true`。轻量版未加载模型时两项为 `false` 属正常情况。
4. 在管理页新建一条测试记忆并搜索。按 Ctrl+C 停止服务，再用原启动命令重启，确认记录仍在。日常启动无需重复安装。

#### 3. 接入 Agent 和维护数据

| 用途 | 使用方式 |
|---|---|
| MCP | 地址为 `http://127.0.0.1:18765/memory/mcp`。使用本地 `data\keys\codex` 作为 Bearer 凭据，管理员密钥仅用于管理。 |
| 端口冲突 | 启动和检查命令都加 `--port 18766`，管理页及客户端也改为同一端口。 |
| 数据备份 | 停止服务后，将整个 `%LOCALAPPDATA%\HahahMemory\data` 复制到安全位置，包含数据库、文件原件和密钥。 |

服务只监听 `127.0.0.1`。本地与云端数据独立，安装不会切换现有钩子或迁移历史。自动入库配置、自定义目录和故障排查见 [Windows 部署指南](docs/windows.md)。

### Linux 部署

以下示例使用 **Linux、Python 3.12 和一个普通用户**。准备 Git、curl、venv，以及支持 FTS5、trigram 和加载扩展的 SQLite。管理页由服务端直接提供，无需构建前端。

> [!IMPORTANT]
> 已经有记忆库时，请先看[升级与备份](#upgrade)。以下初始化命令只用于全新安装。

### 1. 安装依赖并生成身份

```bash
cd "$HOME"
git clone https://github.com/fjdbfa/hahah-memory.git
cd hahah-memory
umask 077
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# 使用无图形界面的 OpenCV，避免 OCR 再拉取带桌面依赖的版本
.venv/bin/python -m pip install --no-deps rapidocr-onnxruntime==1.4.4
.venv/bin/python stage.py
```

[stage.py](stage.py) 在仓库根目录生成 `roles.json` 和 `keys/`。任一已存在时会拒绝覆盖。上线前请核对项目授权，移除不用的示例身份。

| 凭据文件 | 用途 | 默认权限 |
| --- | --- | --- |
| `keys/admin` | 管理员登录工作台 | 全库管理，仅交给管理员 |
| `keys/writer-a` | 示例 Agent A | 读写 `demo`、`docs` |
| `keys/writer-b` | 示例 Agent B | 读写 `demo`、`private-demo` |
| `keys/legacy` | 只读客户端 | 读取 `demo`，不能运行会话钩子 |

### 2. 下载模型并启动

在仓库根目录执行。首次下载模型需要联网，服务启动时只加载 `models/` 中的本地文件。

```bash
.venv/bin/python -c 'from fastembed import TextEmbedding; TextEmbedding(model_name="BAAI/bge-small-zh-v1.5", cache_dir="models")'
.venv/bin/python memory_service.py
```

### 3. 确认服务可用

保持服务运行，在服务器的另一个终端执行健康检查。

```bash
curl -fsS http://127.0.0.1:8765/memory/health
```

```json
{
  "ok": true,
  "version": "5.4.14",
  "service": "shared-memory",
  "model": "BAAI/bge-small-zh-v1.5",
  "vector_ready": true,
  "semantic_ready": true
}
```

- `ok` 为 `true` 表示服务可用。`vector_ready` 为 `false` 时仍可用关键词检索，检查模型目录、文件权限和下载是否完整。
- `semantic_ready` 为 `true` 表示语义判断的本地原型已加载。为 `false` 时使用规则判断。
- 在服务所在机器打开 [本机管理页](http://127.0.0.1:8765/memory/admin)，使用 `keys/admin` 的内容登录。远程机器可先在自己的电脑运行 `ssh -N -L 8765:127.0.0.1:8765 user@server`，再打开同一链接。
- 服务只监听 `127.0.0.1`。可用 `MEMORY_PORT` 调整端口，并同步修改代理和检查命令。自动整理、备份和交接随服务启动，**同一份库只运行一个服务进程**。

<details>
<summary><strong>长期运行</strong> · 用 systemd 管理服务</summary>

以下示例使用[用户级 systemd](https://man7.org/linux/man-pages/man5/systemd.unit.5.html)，假定仓库位于 `~/hahah-memory`。先用 Ctrl+C 停止前台进程，用同一个用户执行 `mkdir -p ~/.config/systemd/user`，再创建 `~/.config/systemd/user/hahah-memory.service`。如果安装目录不同，请同时调整工作目录和启动路径。

```ini
[Unit]
Description=Hahah Memory

[Service]
WorkingDirectory=%h/hahah-memory
ExecStart=%h/hahah-memory/.venv/bin/python %h/hahah-memory/memory_service.py
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now hahah-memory.service
systemctl --user status hahah-memory.service
journalctl --user -u hahah-memory.service -n 50
```

如需在退出登录后继续运行，请让主机管理员为该服务用户[开启退出后运行](https://man7.org/linux/man-pages/man1/loginctl.1.html)（`loginctl enable-linger`）。修改配置后使用 `systemctl --user restart hahah-memory.service` 重启，再检查健康接口。

</details>

### 4. 给客户端提供 HTTPS 地址

自动钩子默认使用 HTTPS。下面以 `memory.example.org` 为例，替换为你自己的域名。将域名指向服务器，配置有效证书，让反向代理保留 `/memory/` 路径和 `Authorization` 请求头。不要对外提供仓库目录或把 `8765` 暴露到公网。

如果已安装 Caddy 且域名可签发证书，可将以下站点加入 Caddyfile，重载后由 [Caddy 反向代理](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) 转发请求。

```caddyfile
memory.example.org {
    reverse_proxy /memory/* 127.0.0.1:8765
}
```

在客户端执行 `curl -fsS https://memory.example.org/memory/health`，确认直接返回上面的 JSON，再配置钩子。

| 用途 | 地址 | 凭据 |
| --- | --- | --- |
| 浏览器管理页 | `https://memory.example.org/memory/admin` | 管理员 |
| 自动钩子的 `endpoint` | `https://memory.example.org/memory` | 项目作者 |
| MCP 客户端的 `url` | `https://memory.example.org/memory/mcp` | 对应 Agent |

从临时隧道迁移到托管平台分配的固定 HTTPS 地址时，先备份各客户端配置和加密待发队列，再验证新地址的 `/memory/health`。分别更新自动钩子的 `endpoint` 和各 Agent 的 MCP `url`。重新加载客户端后，按原有权限测试读取和写入，并确认管理页能自动显示新条目。所有依赖旧地址的客户端验证通过后，再关闭临时隧道。

如果服务部署在可信网络中且只提供 HTTP，可以在钩子的 `client.local.json` 中设置 `"allow_http": true`，并把 `endpoint` 指向实际的 `http://…/memory`。该开关只影响钩子客户端，HTTP 会以明文传输凭据和摘要。管理页查看 Agent 密钥的 HTTPS 要求继续生效。

<a name="hooks"></a>

## 配置 Codex 自动记忆

以下步骤在**运行 Codex 的电脑**上完成。钩子通过 REST 运行，单独配置 MCP 可以让 Agent 主动查找记忆。只配 MCP 时，服务端收不到会话开始和结束事件。

| 宿主事件 | 触发时机 | 发生的事 |
| --- | --- | --- |
| `SessionStart` | 开始或恢复会话 | 加载当前项目的共享记忆与摘要 |
| `UserPromptSubmit` | 提交问题时 | 每次最多读取 5 条变更，有变化时刷新上下文，不上传问题 |
| `Stop` | 主 Agent 完成一轮回复后 | 从最后的回复提取至多 16 行、合计 1,200 字符的成果或待办，按会话和轮次去重 |
| `SessionEnd` | 会话结束时 | 关闭会话，返回至多 6 个仍有效的项目成果编号，下一次加载时按当前权限读取 |

> [!WARNING]
> 钩子只对筛选后的成果摘要进行判断。项目共享的成果对**同项目的授权成员**可见，识别为个人内容的成果存入作者私有层。只映射允许共享的工作目录。规则会跳过代码块、疑问句和常见敏感字段，但无法识别所有秘密。请勿把整个用户主目录映射为共享项目。

### 1. 放置脚本并限定项目

把同一版本的 [memory_client.py](memory_client.py) 和 [hook_summary.py](hook_summary.py) 放在仅由自己管理的目录，与你要记录的项目分开。基础模式只用 Python 标准库。启用整轮语义分析时，在钩子目录下的 `turn-model/` 放入同版本 BGE-small-zh-v1.5 的 `model_optimized.onnx` 和 `tokenizer.json`，并为钩子解释器安装 `numpy`、`onnxruntime` 和 `tokenizers`。模型仅在本机加载，缺失时回退到规则筛选。假设本机用户名为 `alice`，目录如下。

```text
/home/alice/.local/share/hahah-memory/
├── memory_client.py
├── hook_summary.py
└── client.local.json
```

在脚本旁新建 `client.local.json`，把示例域名和工作目录换成实际值。

```json
{
  "endpoint": "https://memory.example.org/memory",
  "key_env": "SHARED_MEMORY_WRITER_KEY",
  "projects": {
    "/home/alice/work/demo": "demo"
  }
}
```

- `endpoint` 必须是直达的 HTTPS 地址，路径为 `/memory`，不能附带账号、查询参数或片段。客户端拒绝重定向。
- `key_env` 只写环境变量名。`projects` 左边是实际工作区的绝对路径，右边是 `roles.json` 授权的项目名。匹配真实目录及子目录，有重叠时以最具体的路径为准。
- Windows 可以把左侧路径改为 `C:/work/demo`。第二位 Agent 若要加入同一个项目，将它自己的工作目录映射到 `demo`，使用独立的 `writer-b` 凭据。

### 2. 提供作者密钥

通过安全渠道取得对应作者密钥，例如 `keys/writer-a` 的内容。推荐由本机秘密管理工具注入 `SHARED_MEMORY_WRITER_KEY`。临时验证也可使用下面的方式，输入时不回显。**不要使用管理员密钥，也不要把值写进项目、钩子命令或聊天记录。**

**Bash**

```bash
read -r -s -p 'Writer key: ' SHARED_MEMORY_WRITER_KEY
echo
export SHARED_MEMORY_WRITER_KEY
```

**Windows PowerShell**

```powershell
$secret = Read-Host 'Writer key' -AsSecureString
$env:SHARED_MEMORY_WRITER_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
Remove-Variable secret
```

这些命令只对当前终端及其子进程有效。配置完下一步后，从这个终端启动 Codex CLI。使用桌面端时，请确保启动它的进程也能取得该变量，再完全退出并重启应用。

### 3. 注册并信任四个钩子

把下面的配置合并到用户级 `$CODEX_HOME/hooks.json`。默认位置为 Linux / macOS 的 `~/.codex/hooks.json` 或 Windows 的 `%USERPROFILE%\.codex\hooks.json`。若已有同名事件，向对应数组追加配置，保留原有钩子。每个事件只注册一次。

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [
        { "type": "command", "command": "/usr/bin/python3 -I /home/alice/.local/share/hahah-memory/memory_client.py", "timeout": 7 }
      ] }
    ],
    "UserPromptSubmit": [
      { "hooks": [
        { "type": "command", "command": "/usr/bin/python3 -I /home/alice/.local/share/hahah-memory/memory_client.py", "timeout": 7 }
      ] }
    ],
    "Stop": [
      { "hooks": [
        { "type": "command", "command": "/usr/bin/python3 -I /home/alice/.local/share/hahah-memory/memory_client.py", "timeout": 7 }
      ] }
    ],
    "SessionEnd": [
      { "hooks": [
        { "type": "command", "command": "/usr/bin/python3 -I /home/alice/.local/share/hahah-memory/memory_client.py", "timeout": 3 }
      ] }
    ]
  }
}
```

1. 替换四处解释器和脚本路径，保留 `-I` 隔离模式。Windows 装有 Python 启动器时，四处 `command` 可以改成 `py -3.12 -I C:/Users/alice/.local/share/hahah-memory/memory_client.py`。路径有空格时在 JSON 字符串内用 `\"` 包住路径。
2. 启动 Codex CLI，打开 `/hooks`，逐项核对脚本路径、内容和超时时间，信任以上四项。修改定义后需要重新审阅。[Codex Hooks 文档](https://developers.openai.com/codex/hooks/)
3. 进入已映射的工作目录，**新开一个会话**，让宿主触发 `SessionStart`。无需让模型调用启动工具或填写会话编号。

<a name="mcp"></a>

### 可选 · 接入 MCP 工具

将以下配置合并到 Codex 用户目录下的 `config.toml`，复用上面的作者环境变量。重启后可用 `memory_projects` 检查授权，用 `memory_search` 搜索 `demo`。其他支持 HTTP MCP 的客户端也可使用同一入口和独立作者凭据。[Codex MCP 文档](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.shared_memory]
url = "https://memory.example.org/memory/mcp"
bearer_token_env_var = "SHARED_MEMORY_WRITER_KEY"
```

## V5.4 离线模型对比

下表保留 V5.4.0 发布时的对照结果，使用当时的项目归类规则。当前规则见上方「V5.5.0 的摘要和项目归类顺序」。

本次保留 **BGE-small-zh-v1.5**。Qwen3 量化版在语义检索上更好，但单条推理耗时和内存开销会影响同步入库。对比使用同一台 CPU 主机、两个推理线程、独立离线进程。每个模型跑三轮，以下性能数字取各轮中位数。第三轮 Qwen3 与部分回归测试有重叠，前两轮单条 P95 也均超过 1.4 秒。

| 指标 | BGE · 512 维 | Qwen3-Embedding-0.6B-Q · 1024 维 |
| --- | ---: | ---: |
| 24 组检索 Top 1 / Top 3 命中 | 11 / 16 | 15 / 20 |
| 项目归类 | 29/32 | 30/32 |
| 私有性正确 · 漏判私有 | 100/104 · 3 | 98/104 · 1 |
| 重要度达到 85% 的判断 | 91/104 | 91/104 |
| 里程碑与反例 | 45/45 | 44/45 |
| 模型与分类原型初始化 | 1.90 秒 | 41.71 秒 |
| 热机单条 P50 / P95 | 3.89 / 16.77 毫秒 | 1,394.60 / 1,670.14 毫秒 |
| 批量编码吞吐 | 104.60 条/秒 | 3.53 条/秒 |
| 整轮 CPU 时间 | 4.72 秒 | 172.37 秒 |
| 评测进程峰值 RSS | 241.8 MiB | 1,760.4 MiB |

[复测脚本](evaluate_encoder.py) 仅用合成数据。212 个样例包括 104 条重要度与隐私共用样本、45 条里程碑、32 条路由、7 条过滤对照和 24 组问答。过滤对照两组均为 7/7。语义检索按一问一正例在 24 个候选中比较余弦排名，没有加关键词、重排或模型专用前缀。分类沿用现有阈值，评估直接换模型的表现。结果仅代表这批样本和硬件，不等于线上准确率。

在 Linux 隔离环境预先缓存对应 FastEmbed 模型到各自的 `models/`，再运行以下命令。量化权重使用 `Qdrant/Qwen3-Embedding-0.6B-onnx` 的 `af95f2c416ffe9379369ad64f9113e865db6112c` 修订版。脚本不打开数据库，不会向现有索引混写其他维度。

```bash
python evaluate_encoder.py bge /path/to/bge-base
python evaluate_encoder.py qwen /path/to/qwen-base
```

<a name="verify"></a>

## 验证自动记忆是否入库

在允许写入测试数据的 `demo` 项目中完成一次小任务，例如请 Agent 检查当前项目的 README 是否存在，最后用一句话写出检查结果。如果文件存在，回复可以是“已确认项目中存在 README 文件。”

| 什么时候看 | 去哪里看 | 成功标志 |
| --- | --- | --- |
| 新会话开始后 | 自动整理 → 自动钩子 | 刷新后可看到进行中会话 |
| 回复完整结束后 | 全部记忆 → 选择 `demo` → 搜索 `README` | 正文与本次成果一致，并带有 `auto-task` 标签 |
| 关闭会话或空闲约 30 分钟后 | 新会话或 `memory_context` | 可读取有效的项目成果，原有 `auto-task` 记录只有一份。`session_end` 的 `saved` 为 `false`，有可交接成果时返回 `source_ids` |
| 另一位成员进入项目后 | 同项目的新会话或 `memory_search` | 授权作者能查到共享成果，看不到其他作者的私有内容 |

**判断是否入库，请以项目中的具体记录为准。** “保留任务”和“站内变更”是汇总数字。当前回复尚未结束时，`Stop` 还没有执行。

<details>
<summary><strong>查看自动钩子面板</strong> · 进行中会话、保留任务、站内变更与投递状态</summary>

![自动整理页中的计划任务、钩子状态和项目摘要](docs/images/center.png)

</details>

<details>
<summary><strong>没有找到新记录？</strong> 按触发顺序排查</summary>

| 现象 | 优先检查 |
| --- | --- |
| 没有会话 | `/hooks` 中是否已信任四项，工作目录是否匹配，脚本路径和 Python 是否有效 |
| 健康检查正常，钩子被跳过 | 健康接口无需密钥。检查 Codex 是否继承作者变量、该身份是否有项目写权限、HTTPS 证书是否受信任、请求是否发生重定向 |
| 有会话，没有成果 | 回复需含明确的结果或待办。纯代码、疑问句、疑似敏感信息、重复轮次、子 Agent 事件或宿主缺少 `turn_id` 都可能跳过 |
| 有成果，没有新交接记录 | V5.4 直接引用有效成果。先检查项目权限和原记录状态，再查看新会话的上下文 |
| 终端出现 `shared-memory hook skipped` | 查看后面的异常类型，检查配置、网络和权限。失败不会阻断正常对话，也不会把原始对话缓存到磁盘重发 |

桌面附件模式在 `Stop` 时可从宿主指定的本地会话日志末尾最多读取 2 MiB，仅匹配本轮的用户附件栏。不会上传用户问题、工具日志和本机路径。服务端可以为空闲会话收尾，但无法补回从未收到的成果。旧版 `auto-session` 副本仍可按原权限查找，已排除在自动加载的上下文和项目摘要之外。需要清除旧副本时请单独处理。手动 `memory_handoff` 仍会新增共享记录。

</details>

<a name="operations"></a>

## 运维与开发

### 服务端代码结构

从 [memory_service.py](memory_service.py) 启动。入口负责绑定运行目录、本地模型、请求分发和后台任务。REST 和 MCP 调用共用 `dispatch`，服务端模块不反向导入启动脚本。

| 需要调整的行为 | 代码位置 |
| --- | --- |
| HTTP 请求、限流、MCP 工具和协议响应 | [http.py](memory_server/http.py)、[mcp.py](memory_server/mcp.py) |
| 管理页实时更新 | [live.py](memory_server/live.py)、[admin.html](admin.html) |
| 身份认证、项目授权、私有及会话范围 | [access.py](memory_server/access.py) |
| 字段校验、有效期、版本摘要 | [records.py](memory_server/records.py) |
| 可见性建议、重要度、手动设置优先级 | [assessment.py](memory_server/assessment.py) |
| 本地模型、分块、语义匹配和缓存 | [encoder.py](memory_server/encoder.py)、[memory_semantics.py](memory_semantics.py) |
| 关键词与向量检索、排序、历史版本 | [queries.py](memory_server/queries.py) |
| 新增、修改、替代、软删除与恢复 | [mutations.py](memory_server/mutations.py) |
| 文件授权、版本、原件、解析和索引 | [files.py](memory_server/files.py)、[file_store.py](memory_server/file_store.py)、[file_ingest.py](memory_server/file_ingest.py)、[file_worker.py](memory_server/file_worker.py) |
| 项目文件更新通知和本机同步 | [file_feed.py](memory_server/file_feed.py)、[project_sync.py](project_sync.py) |
| 迁移、索引、备份、JSON 导入导出 | [storage.py](memory_server/storage.py)、[transfer.py](memory_server/transfer.py) |
| 统计、图谱、回收站和合并报告 | [admin.py](memory_server/admin.py) |
| 自动整理、定时任务、会话事件与变更通知 | [memory_policy.py](memory_policy.py)、[memory_jobs.py](memory_jobs.py)、[memory_hooks.py](memory_hooks.py) |

普通新增先检查项目权限并填入缺省值，再复用首个索引向量做语义复核。复核只允许将项目共享收窄为作者私有，用户显式设置的字段优先。管理页读取旧记录时，建议只附加到响应副本。维护这些行为时可先运行下方的离线测试。

<a name="upgrade"></a>

### 升级与备份

> **从单文件入口升级时，请连同整个 [memory_server/](memory_server/) 目录一起更新。** 使用同一版本的服务端源码，保留原有的本地配置、模型、密钥和数据。启动命令仍为 `.venv/bin/python memory_service.py`。服务会增量建立文件、版本、项目目录和入库计划所需的表。启用 Windows 附件或摘要队列时，也请更新对应的客户端模块。

1. **先停写并做快照。** 备份完整源码、`keys/`、`roles.json`、`project-aliases.json`、`models/` 和可选的 `webhooks.json`。用 SQLite 备份接口保存 `memory.db` 的一致性快照，并在独立目录验证能否恢复。请勿只复制运行中的主库文件。
2. **先在副本演练。** 用新版本的完整源码和匹配的依赖启动副本，保留原身份映射。演练时隔离外部通知，避免重复投递。已有安装请勿重新运行 `stage.py`。
3. **核对后再切换。** 对比升级前后的记忆总数、项目权限、版本历史、回收站、健康检查和向量状态。需要回退时先停止新进程，成套恢复旧源码、配置和数据库快照。快照之后写入的内容需另行保留。

<details>
<summary>版本差异、历史数据与快照保留期</summary>

- **V5.4 升至 V5.5.0**　先备份源码、身份配置、数据库和文件原件，使用隔离副本验证恢复。整体更新服务、`memory_server/` 与 `admin.html`，重启时自动建立项目路径、版本更新者和文件通知表。核对 `health` 与旧文件数量，随后同步受信客户端脚本。已有文件保持原权限，本机目录需手动绑定一次。
- **V5.3.x 升至 V5.4**　先做 SQLite 一致性备份，按 `file_versions.sha256` 校验文件原件，同时保留源码和配置。在隔离副本验收后整体更新服务端和 `admin.html`。启动时自动为任务引用补建索引，继续使用原 512 维 BGE，无需重建向量。检查健康状态，在「自动整理」运行一轮并查看观察数、争议数和项目摘要。接入方请按原成果 ID 判断交接，避免依赖新生成的 `auto-session`。
- **V5.2 升至 V5.3**　先备份，再按安装章节更新依赖和 OCR，成套更新服务端、管理页并重启。检查 `/memory/health` 的版本和模型状态，重新连接 MCP 后应能看到六个文件工具。已有的四个普通记忆钩子可继续使用。
- **文件恢复**　每日数据库快照有文件时会生成同名 `.objects` 目录。在同一恢复点同时恢复数据库和原件目录，每日快照独立复制原件，发布前按 SHA-256 校验。旧版快照在恢复前也应校验。普通记忆的 JSON 导出不包含文件。删除后的历史快照按备份周期保留，不通过文件接口访问。
- **只更新 V5.2 管理页**　先备份并替换 [admin.html](admin.html)，刷新浏览器即可，无需迁移数据库。
- **启用本地语义判断**　成套更新 `memory_server/`、根目录的 `memory_*.py` 和 `hook_summary.py`，重启后检查 `semantic_ready`。旧版管理页还需要更新 `admin.html` 才能看到建议理由。
- **V5.1 升至 V5.2**　确认服务端已包含同版本的钩子和整理模块。事件流从升级后的变更开始，客户端需单独配置钩子。
- **从 V5.0 升级**　请检查自动整理策略。启动后会建立自动整理相关表。
- **更早版本**　V5 使用源码目录中的数据库和分身份凭据，旧的 `api-key.txt`、`MEMORY_DB`、`MEMORY_KEY_FILE` 不再生效。启动时可迁移兼容旧表。已有项目的普通记录进入项目共享层，未归类记录归原作者。管理员仍可查看缺少作者凭据映射的记录。
- **备份**　`backups/` 保留最近 14 份每日 V5 快照，`organization-backups/` 保留最近 4 份整理前快照。完整 JSON 导出含历史和回收站。恢复调度策略及整理记录需使用 SQLite 快照。真实数据、备份、凭据和日志均应保存在仓库之外的受控存储中或受保护的本地忽略目录。

</details>

<details>
<summary><strong>自动整理</strong> · 默认时间表、保护规则和撤回</summary>

管理页的「自动整理」提供运行日志、策略配置、项目摘要和最近一轮撤回。调度器随服务启动，按北京时间工作，不需要外部大模型密钥。请使用单个服务进程运行调度器。

| 时段 | 任务 |
| --- | --- |
| 每小时 | 刷新分类、检索标签、分数和归档状态 |
| 每日 02:00、02:10、03:00 | 快照、相似与冲突分析、评分 |
| 周日 04:00、每月 1 日 05:00 | 项目摘要与全库深度整理 |

- `memory_policy.py` 负责规则和向量分析。`memory_jobs.py` 负责任务调度、批次、快照及回滚。摘要来自同一项目内用户有权读取的有效共享片段，调用 `memory_context` 并指定 project 可获取 project_summary。
- 归并只在同作者、同项目、同层和同会话内执行。向量相似只作提示，等价内容才会折叠。不同值冲突默认保留并降权，双方都标注 `single-value` 时可自动取代。不会改写原文或扩大共享范围。
- 启动时，钩子优先选取 2 条核心约束、2 条进展、1 条待办、1 条近况。按权限过滤、相同正文去重，缺项用近期内容补足，仍受字符预算约束。旧自动交接和有争议的来源不进入启动上下文。已关闭会话的任务引用会重新核对来源版本、所属项目和作者。
- 同名配置支持“生产端口已改为9000”等单项陈述。提问、不同环境、不同有效期不会按同一事实自动覆盖。争议记忆退出摘要，仍可检索原文。
- 最近一次更新或引用后有 30 天宽限期。超出后，普通记忆的整理价值分每 90 天减半，重要度至少 70% 的记忆每 180 天减半，旧自动交接每 30 天减半。此系数作用于当期六项加权分，原始重要度不变。再次使用会重置观察期。
- 默认连续 90 天低于 20 分才冷归档。公共、置顶、重要度至少 85% 或标注 `keep` 的记忆受保护，显式到期仍生效。撤回最近批次会暂停自动整理，重新启用后再计算。
- 「自动整理」会显示仍可检索的低分观察数。出现冷归档后，管理员可点「低分归档」分页核对原文，再「恢复并置顶」。恢复保留原作者及共享范围，使用版本校验防止覆盖新编辑。只读接口为 `GET /memory/organization-cold?offset=0`，每页 10 条。
- 管理员可用 GET /memory/organization 查看状态，POST /memory/organization-run 立即整理，POST /memory/organization-config 保存策略，POST /memory/organization-undo 撤回指定的当前批次。

</details>

<details>
<summary><strong>接口速查</strong> · REST、23 个 MCP 工具与共享范围</summary>

除健康检查和管理页静态入口外，API 使用 `Authorization: Bearer <key>`。管理页登录后仍需管理员凭据才能读写数据。

| 路径 | 用途 |
| --- | --- |
| GET /memory/health | 确认版本、模型和就绪状态 |
| GET /memory/admin | 管理记忆、导入导出、恢复版本 |
| POST /memory/mcp | MCP JSON-RPC 入口 |
| GET /memory/stats | 当前身份和授权范围内的统计，管理员另有实时标记 |
| GET /memory/live | 仅限管理员，传入 memory、files 两个版本标记等待变化 |
| GET /memory/search | 传入 q，可选 project、session_id、limit 和 max_chars |
| GET /memory/context | 分开返回公共规则与近期记忆 |
| POST /memory/update | 传入 id、expected_revision 和更新字段 |

普通作者可使用 23 个 MCP 工具，其中 5 个用于会话钩子和变更通知。用 `memory_projects` 与 `memory_stats` 查看范围。`memory_context`、`memory_list`、`memory_search` 和 `memory_related` 用于读取。`memory_write` 会判断未指定的范围和重要度，`session` 层必须带 `session_id`，有效期最多 24 小时。公共规则仅管理员可发布。显式项目交接使用 `memory_handoff`，会直接向项目共享。管理自己的记录可用 `memory_update`、`memory_history`、`memory_supersede` 和 `memory_delete`。软删除、替代或过期不会物理清除数据。

[服务端](memory_service.py) 提供以下宿主集成接口。前四项只供宿主调用。它们都要求项目名和宿主提供的真实 `session_id`，完成事件还要求真实 `turn_id` 与 `summary`。作者由服务端凭据确定。宿主没有提供标识时应跳过事件。

| 事件 | REST | MCP |
| --- | --- | --- |
| 会话开始 | `POST /memory/session_start` | `memory_session_start` |
| 提交问题 | `POST /memory/session_poll` | `memory_session_poll` |
| 轮次完成 | `POST /memory/task_complete` | `memory_task_complete` |
| 会话结束 | `POST /memory/session_end` | `memory_session_end` |
| 读取变更 | `GET /memory/changes` | `memory_changes` |

`memory_changes` 按 `project`、`cursor` 分页，每次最多 50 条文字变更。`more` 为真时使用响应中的新游标继续。项目文件有独立的 `file_cursor` 和 `file_more`。首次查询从 0 开始，后续同时提交两种游标，避免混用或重复读取。只读身份也可在授权范围内查询。中断太久可重新加载项目上下文。

可在 `project-aliases.json` 中配置项目别名，例如 `{"示例项目":"demo"}`。未指定项目时，分类建议不会把私有记忆自动共享。`V5_DISTANCE` 默认值为 `0.39`，表示向量召回的最大余弦距离。

</details>

<details>
<summary><strong>站内通知与可选 Webhook</strong> · 变更范围、验签和重试</summary>

项目通知与原写入在同一事务中提交，包含序号、项目、记录编号、变更类型和时间。覆盖新建、更新、置顶、删除、恢复、替代和移出。私有、会话和公共层的正文不会随项目通知发送。关闭超过 30 天的会话元数据及已投递的旧通知会自动清理。

传入 `project` 时，`memory_list`、`memory_context`、`memory_search`、`memory_related`、`memory_write` 和 `memory_handoff` 会附带最近 5 条站内变更。读取权限以当前 `roles.json` 为准。

默认不向外发送。只有服务器属主可在服务目录创建权限为 `0600` 的 `webhooks.json`，内容为 JSON 数组。每项指定一个规范项目名 `project`、受信任的 HTTPS 接收地址 `url`（443 端口） 和独立随机 `secret`（至少 32 个字符）。不使用查询串、跳转或 URL 身份信息。配置变更后重启。每个新订阅从当前序号开始，不回放历史。只发项目变更元数据。

接收端应检查 `X-Memory-Time` 时间戳的新鲜度，使用共享密钥对时间戳、英文句点及原始请求体的拼接字节计算 HMAC-SHA256，常量时间比对 `X-Memory-Signature` 中 `sha256=` 后的十六进制值。以 `events` 数组中的 `seq` 幂等处理，成功后回复 2xx。失败按 15 秒至 1 小时退避，成功才推进持久游标。长期故障会积压事件，请监控磁盘空间。

</details>

### 测试与界面验收

在源码根目录使用 Python 3.12 运行离线回归。以下测试使用合成数据、内存中的 HTTP 报文和临时客户端目录，无需数据库、本地模型文件或网络。

```bash
python3 -B -m unittest -v test_assessment test_semantics test_milestones test_records test_protocol test_client test_live
```

离线回归覆盖规则优先级、合成向量匹配、项目别名、快照解析、检索评分、HTTP / MCP 协议和客户端过滤。真实模型评估见 [evaluate_semantics.py](evaluate_semantics.py)。

[test_files.py](test_files.py)、[test_jobs.py](test_jobs.py) 和 [test_v5.py](test_v5.py) 是单独的集成测试，涉及数据库和服务进程，涵盖自动整理、迁移、并发去重、交接、回滚和 JSON 往返。运行前需确认测试环境允许这些操作，使用隔离的开发副本、匹配的依赖、已缓存的模型及默认 `V5_DISTANCE`。保留断言，避免 `-O`。

在已安装上文依赖和模型的隔离副本中，可运行以下命令，涵盖合成图片和扫描 PDF、Office 文本定位、敏感内容、跨作者权限、版本重放、备份和删除。

```bash
.venv/bin/python -B -m unittest -v test_assessment test_semantics test_milestones test_records test_protocol test_client test_live test_files test_jobs
.venv/bin/python -B test_v5.py
```

[设计规范](DESIGN.md) 定义灰阶主题、24 栏布局、间距和断点。[设计 Skill](.agents/skills/hahah-admin-design/SKILL.md) 可通过 `$hahah-admin-design` 调用。下列脚本用于检查设计变量和生成合成数据截图。第二项需要 Node.js、Playwright 和浏览器，这些都只用于开发。

```bash
python3 .agents/skills/hahah-admin-design/scripts/check_tokens.py admin.html
node .agents/skills/hahah-admin-design/scripts/review.cjs admin.html work/ui-review
```

<p align="center"><a href="#deploy">返回部署步骤</a> · <a href="#hooks">配置自动记忆</a> · <a href="#verify">排查入库问题</a></p>
