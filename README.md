# Hahah Shared Memory V5

多 Agent 长期记忆服务，提供 REST、MCP 和 Web 管理页。SQLite 保存正文和历史，FTS5 与 sqlite-vec 进行混合检索，长文本额外使用重叠分块。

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

准备好模型后运行 `.venv/bin/python test_v5.py`。测试使用临时目录、合成数据和随机凭据，覆盖迁移、权限、交接、并发去重、分块和完整 JSON 往返，不要求生产数据库。测试应使用默认 V5_DISTANCE，勿以 -O 禁用断言。
