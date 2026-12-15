# Hahah Shared Memory

轻量共享记忆服务，提供 REST、MCP 和 Web 管理页。SQLite 存储正文和历史版本，FTS5 和 sqlite-vec 用于混合检索。

## 本地运行

使用支持 FTS5、trigram 和 SQLite 扩展加载的 Python。以下命令适用于 Linux 或 macOS。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
(umask 077 && .venv/bin/python -c 'import secrets; print(secrets.token_hex(32))' > api-key.txt)
.venv/bin/python memory_service.py
```

服务默认监听 `127.0.0.1:8765`。向量模型首次运行时会下载，模型就绪状态可通过健康接口查看。已有部署应沿用其 API Key 文件。

| 路径 | 用途 |
| --- | --- |
| `/memory/health` | 健康检查和向量状态 |
| `/memory/admin` | 浏览、搜索、编辑和恢复历史版本 |
| `/memory/mcp` | MCP Streamable HTTP |
| `/memory/search` | 混合检索，可通过 `max_chars` 限定正文字符数 |
| `/memory/history?id=…` | 查询指定记忆的历史版本 |

业务 API 支持 `Authorization: Bearer <key>`。编辑时可传 `expected_revision` 以检测并发更新。部署使用共享密钥模型，持有共享密钥的客户端可访问同一数据库。

可通过 `MEMORY_PORT`、`MEMORY_DB` 和 `MEMORY_KEY_FILE` 指定端口、数据库和密钥文件。服务定期在应用目录的 `backups/` 保存经完整性检查的 SQLite 快照。恢复时先停止对应实例，再以备份快照启动并验证健康状态和数据。
