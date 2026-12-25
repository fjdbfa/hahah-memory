# Hahah Shared Memory V5.1

多 Agent 长期记忆服务，提供 REST、MCP 和 Web 管理页。SQLite 保存正文和历史，FTS5 与 sqlite-vec 进行混合检索，长文本额外使用重叠分块。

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
- 默认绑定 `127.0.0.1:8765`，端口可用 `MEMORY_PORT` 设置。服务端凭据通过 `Authorization: Bearer <key>` 传递。远程部署请使用 HTTPS。管理页依赖外部 CDN。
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

普通作者可使用 12 个 MCP 工具。用 `memory_projects` 与 `memory_stats` 查看范围；`memory_context`、`memory_list`、`memory_search` 和 `memory_related` 用于读取。`memory_write` 默认写入作者私有层，指定 project 时默认向授权项目共享，session 层必须带 session_id，有效期最多 24 小时。公共规则仅管理员可发布。项目交接用 `memory_handoff`。管理自己的记录可用 `memory_update`、`memory_history`、`memory_supersede` 和 `memory_delete`。软删除、替代或过期不会物理清除数据。

## 迁移与验证

旧版本升级前先停止写入，使用 SQLite 备份接口保存完整快照。用独立副本验证迁移，不要直接覆盖生产库。V5 使用源码目录下的 `memory.db`、`roles.json`、`keys/` 和 `models/`，不再使用单个 api-key.txt 或旧的 MEMORY_DB、MEMORY_KEY_FILE 配置。请为每个客户端单独配置身份。

首次启动会创建空库或迁移兼容的旧表。已有项目的普通记忆转为项目共享，未归类的普通记忆归原作者；没有作者凭据映射的旧记录仍可由管理员查看。切换前请复核授权、记忆总数和回收站。每日 SQLite 备份位于 `backups/`，保留最近 14 份 V5 快照。完整 JSON 导出包含历史和回收站，请妥善保管。

运行 `.venv/bin/python -m unittest -v test_jobs` 验证自动整理策略、隔离、调度和故障回滚。准备好模型后运行 `.venv/bin/python test_v5.py`。测试使用临时目录、合成数据和随机凭据，覆盖迁移、权限、交接、并发去重、分块和完整 JSON 往返，不要求生产数据库。测试应使用默认 V5_DISTANCE，勿以 -O 禁用断言。
