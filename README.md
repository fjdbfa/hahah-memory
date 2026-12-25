# Hahah Shared Memory V5.2

多 Agent 长期记忆服务，提供 REST、MCP 和 Web 管理页。SQLite 保存正文和历史，FTS5 与 sqlite-vec 进行混合检索，长文本额外使用重叠分块。

## 管理端设计与验收

项目根目录的 [DESIGN.md](DESIGN.md) 说明设计变量、24 栏布局、间距和断点。管理页仍由服务端直接返回 admin.html，无需前端构建。项目 Skill 位于 [.agents/skills/hahah-admin-design](.agents/skills/hahah-admin-design/SKILL.md)，可调用 `$hahah-admin-design` 检查设计与交互。

已安装 V5.2 的环境可先备份 admin.html，直接替换页面文件，再刷新浏览器。保留已有数据库、角色和密钥，无需执行初始化脚本。视觉回归仅使用合成数据，开发测试所需的 Playwright 不属于服务端依赖。

## V5.2 自动钩子

服务端统一处理项目权限、格式校验、分类、事务去重、站内通知和交接。管理页「自动整理 → 自动钩子」可查看会话、成果、变更和投递重试。旧客户端仍可用原工具，传 project 的 list、context、search、related、write、handoff 会附带最近 5 条变更。没有客户端会话事件时，服务端无法主动感知对话的开始或结束，也不会从聊天记录猜测成果。

| 宿主事件 | MCP 工具 | 自动处理 |
| --- | --- | --- |
| SessionStart | memory_session_start | 加载指定项目的有效共享记忆和摘要 |
| UserPromptSubmit | memory_session_poll | 每次最多取 5 条变更，有变化时刷新上下文，不上传提问 |
| Stop | memory_task_complete | 提取至多 4 行、640 字的结果或待办，按会话和轮次去重 |
| SessionEnd | memory_session_end | 汇总最近 6 个版本未变的有效成果，生成共享交接 |
| 按游标读取 | memory_changes | 传 project、cursor，最多 50 条，more 为真时用响应游标继续 |

- 新增的 4 个生命周期工具只供接入宿主调用。作者身份由服务端凭据决定，必须传 project 和真实 session_id。完成事件还要传 turn_id 和 summary。会话开始和轮询均可登记真实会话。不要让模型猜测标识。REST 前四项用 POST /memory/ 加去掉 memory_ 的工具名，变化查询使用 GET /memory/changes。旧只读凭据可按授权拉取变更。
- 只保存标识摘要和任务引用。每次完成后将合规成果作为项目记忆保存，标签为 auto-task。会话结束或空闲约 30 分钟后生成带 auto-session 与 handoff 标签的独立记忆。只有新增有效任务才会生成交接。删除源记录不会追溯删除已经独立生成的交接。关闭超过 30 天的会话元数据和已投递的旧通知自动清理。中断很久的客户端可重新加载项目上下文。
- 通知与原写入一起提交，含序号、项目、记录编号、类型和时间。覆盖新建、更新、置顶、删除、恢复、替代和移出。私有层、会话层和公共层不发布到项目。站内通知在下次调用时读取。权限变动以当前 roles.json 为准。
- 摘要使用本地规则筛选，跳过代码块、常见敏感字段和有风险的行。规则无法识别所有秘密，也可能漏掉有效成果。只映射明确允许全项目成员查看成果的目录。客户端不读取对话文件，断网时跳过本次事件，不在磁盘缓存原始对话。已成功保存的任务可由服务端空闲收尾。
- V5.1 升级前备份完整源码和 SQLite 快照，保留身份、模型和项目配置。替换 memory_service.py、admin.html，加入 memory_hooks.py、hook_summary.py，使用原环境重启。保留 memory_jobs.py 和 memory_policy.py。首次启动只为后续的变更建立事件流。完成后核对健康状态、记录和索引。勿重跑 stage.py。
- 运行 `.venv/bin/python -m unittest -v test_jobs test_client` 和 `.venv/bin/python test_v5.py` 验证钩子与回归。后者在隔离的合成环境中串测适配器、HTTP、MCP、权限、回滚、空闲交接及签名重试，模拟投递不会连接外部接收方。

### 客户端接入

把 memory_client.py 与 hook_summary.py 放在同一受信的用户目录。仅在该目录建立 client.local.json，填写固定 HTTPS 服务地址、作者密钥所在环境变量名和明确授权的绝对路径。按目录边界匹配子目录，最具体的配置优先。不要把真实密钥写入配置。

```json
{
  "endpoint": "https://memory.example.org/memory",
  "key_env": "SHARED_MEMORY_WRITER_KEY",
  "projects": {"/home/example/demo": "demo"}
}
```

将下列事件合并到本机用户的 hooks.json，替换为实际的绝对路径，不覆盖其他钩子。Windows 下可在命令中用带引号的正斜杠路径。按 [Codex 钩子文档](https://developers.openai.com/codex/hooks/) 审阅并信任新定义，再开启新会话。其他宿主也可传入同名 JSON 事件或直接接入 REST。没有原生事件的客户端需在宿主集成，服务端不会自行读取其会话。

```json
{
  "hooks": {
    "SessionStart": [{"hooks":[{"type":"command","command":"python3 -I /opt/shared-memory/memory_client.py","timeout":7}]}],
    "UserPromptSubmit": [{"hooks":[{"type":"command","command":"python3 -I /opt/shared-memory/memory_client.py","timeout":7}]}],
    "Stop": [{"hooks":[{"type":"command","command":"python3 -I /opt/shared-memory/memory_client.py","timeout":7}]}],
    "SessionEnd": [{"hooks":[{"type":"command","command":"python3 -I /opt/shared-memory/memory_client.py","timeout":3}]}]
  }
}
```

### 可选 Webhook

默认不向外发送。只有服务器属主可在服务目录创建权限 0600 的 webhooks.json，内容为 JSON 数组。每项指定一个规范项目名 project、受信任的 HTTPS 接收地址 url 和独立随机 secret（至少 32 个字符）。不使用查询串、跳转或 URL 身份信息。配置变更后重启。每个新订阅从当前序号开始，不回放历史。只发项目变更元数据。

接收端应检查 X-Memory-Time 时间戳的新鲜度，使用共享密钥对时间戳、英文句点及原始请求体的拼接字节计算 HMAC-SHA256，常量时间比对 X-Memory-Signature 中 sha256= 后的十六进制值。以 events 数组中的 seq 幂等处理，成功后回复 2xx。失败按 15 秒至 1 小时退避，成功才推进持久游标。长期故障会积压事件，请监控磁盘空间。

## V5.1 自动整理

管理页的「自动整理」提供运行日志、策略配置、项目摘要和最近一轮撤回。调度器随服务启动，按北京时间工作，不需要外部大模型密钥。请使用单个服务进程运行调度器。

| 时段 | 任务 |
| --- | --- |
| 每小时 | 刷新分类、检索标签、分数和归档状态 |
| 每日 02:00、02:10、03:00 | 快照、相似与冲突分析、评分 |
| 周日 04:00、每月 1 日 05:00 | 项目摘要与全库深度整理 |

- `memory_policy.py` 负责规则和向量分析。`memory_jobs.py` 负责任务调度、批次、快照及回滚。摘要来自同一项目内用户有权读取的有效共享片段，调用 `memory_context` 并指定 project 可获取 project_summary。
- 归并只在同作者、同项目、同层和同会话内执行。向量接近仅用于提示；等价内容才会折叠。不同值冲突默认保留并降权，双方都标注 `single-value` 时可自动取代。不会改写原文或扩大共享范围。
- 默认连续 90 天低于 20 分才冷归档。公共、置顶、重要度至少 85% 或标注 `keep` 的记忆受保护，显式到期仍生效。撤回最近批次会暂停自动整理，重新启用后再计算。
- 管理员可用 GET /memory/organization 查看状态，POST /memory/organization-run 立即整理，POST /memory/organization-config 保存策略，POST /memory/organization-undo 撤回指定的当前批次。
- V5.0 升级前请先备份数据库和本地配置，保留现有 keys、roles.json、project-aliases.json、models 与 memory.db。更新上述两个模块以及 memory_service.py、admin.html 后重启，首次启动自动建整理表。已有安装不要重跑 stage.py。整理前快照保留最近 4 份，位于 organization-backups/。还原调度策略和整理记录需使用 SQLite 快照。

## 全新安装

在 Linux 上使用 Python 3.12，SQLite 需支持 FTS5、trigram 和加载扩展。在项目根目录执行以下命令。首次准备模型需要联网，服务启动时只读取本地模型。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python stage.py
.venv/bin/python -c 'from fastembed import TextEmbedding; TextEmbedding(model_name="BAAI/bge-small-zh-v1.5", cache_dir="models")'
.venv/bin/python memory_service.py
```

- 初次运行 `stage.py` 会创建 `roles.json` 和 `keys/`，已存在时会拒绝覆盖。管理员使用 `keys/admin`。两个示例作者 writer-a 和 writer-b 共享 demo 项目，legacy 只有读取权限。部署前按需删除示例身份或调整项目列表。不要把管理员凭据交给 Agent。
- 默认绑定 `127.0.0.1:8765`，端口可用 `MEMORY_PORT` 设置。服务端凭据通过 `Authorization: Bearer <key>` 传递。远程部署请使用 HTTPS。管理页包含自动钩子状态。
- 可选的 `project-aliases.json` 为别名映射，例如 `{"示例项目":"demo"}`。未指定项目时，分类建议不会自动共享私有记忆。`V5_DISTANCE` 默认为 0.39，是向量召回的最大余弦距离，可用自己的样本校准。

## 接口和范围

| 路径 | 用途 |
| --- | --- |
| GET /memory/health | 确认版本、模型和就绪状态 |
| GET /memory/admin | 管理记忆、导入导出、恢复版本 |
| POST /memory/mcp | MCP JSON-RPC 入口 |
| GET /memory/stats | 当前身份和授权范围内的统计 |
| GET /memory/search | 传入 q，可选 project、session_id、limit 和 max_chars |
| GET /memory/context | 分开返回公共规则与近期记忆 |
| POST /memory/update | 传入 id、expected_revision 和更新字段 |

普通作者可使用 17 个 MCP 工具，其中 5 个用于会话钩子和变更通知。用 `memory_projects` 与 `memory_stats` 查看范围；`memory_context`、`memory_list`、`memory_search` 和 `memory_related` 用于读取。`memory_write` 默认写入作者私有层，指定 project 时默认向授权项目共享，session 层必须带 session_id，有效期最多 24 小时。公共规则仅管理员可发布。项目交接用 `memory_handoff`。管理自己的记录可用 `memory_update`、`memory_history`、`memory_supersede` 和 `memory_delete`。软删除、替代或过期不会物理清除数据。

## 迁移与验证

旧版本升级前先停止写入，使用 SQLite 备份接口保存完整快照。用独立副本验证迁移，不要直接覆盖生产库。V5 使用源码目录下的 `memory.db`、`roles.json`、`keys/` 和 `models/`，不再使用单个 api-key.txt 或旧的 MEMORY_DB、MEMORY_KEY_FILE 配置。请为每个客户端单独配置身份。

首次启动会创建空库或迁移兼容的旧表。已有项目的普通记忆转为项目共享，未归类的普通记忆归原作者；没有作者凭据映射的旧记录仍可由管理员查看。切换前请复核授权、记忆总数和回收站。每日 SQLite 备份位于 `backups/`，保留最近 14 份 V5 快照。完整 JSON 导出包含历史和回收站，请妥善保管。

运行 `.venv/bin/python -m unittest -v test_jobs` 验证自动整理策略、隔离、调度和故障回滚。准备好模型后运行 `.venv/bin/python test_v5.py`。测试使用临时目录、合成数据和随机凭据，覆盖迁移、权限、交接、并发去重、分块和完整 JSON 往返，不要求生产数据库。测试应使用默认 V5_DISTANCE，勿以 -O 禁用断言。
