# Windows 本机部署

支持 Windows 10/11 x64。安装带 Python Launcher 的 Python 3.11 x64，在解压后的项目目录打开 PowerShell。使用普通用户权限即可。请保留源码目录，运行时从中加载程序和管理界面。

## 快速启动

```powershell
py -3.11 --version
.\windows.cmd setup-lite
.\windows.cmd start
```

在浏览器打开 [管理页](http://127.0.0.1:18765/memory/admin)。在资源管理器地址栏输入 `%LOCALAPPDATA%\HahahMemory\data\keys`，用记事本打开无扩展名的 `admin` 文件，将内容粘贴到管理页登录框。请勿把密钥发送到聊天或提交 Git。本地 HTTP 管理页仍不支持在线查看密钥。

在另一个 PowerShell 窗口执行 `.\windows.cmd check` 检查管理页和健康状态。启动窗口按 Ctrl+C 停止服务。下次只需运行启动命令。端口已占用时，分别用 `.\windows.cmd start --port 18766` 和 `.\windows.cmd check --port 18766`，浏览器及客户端也要同步修改端口。

## 选择模型和依赖

- **已有 Codex 钩子模型**。轻量安装后改用 `.\windows.cmd start --hook-model`。仅当你信任自己安装的 `%USERPROFILE%\.codex\shared-memory-v52\turn-model` 时才使用该选项。需要 BGE-small-zh-v1.5 的 `model_optimized.onnx`、`tokenizer.json` 和 Python 3.11 兼容的依赖。优先使用虚拟环境，允许加载该目录的 `lib`。不读取钩子密钥或队列。每次启动带上此参数。
- **只有文字记忆**。直接使用轻量版，无模型时支持关键词检索、管理页和 MCP。健康检查中的 `vector_ready` 和 `semantic_ready` 此时为 false。文档解析和 OCR 需要完整依赖。
- **完整安装**。先停止本地服务，执行以下命令。安装时需联网，已装 uv 时优先使用 uv，否则用 pip。第二步会从模型仓库下载并验证 BGE。已有钩子模型时也可以跳过第二步，启动时加 `--hook-model`。

```powershell
.\windows.cmd setup
.\windows.cmd model
.\windows.cmd start
```

模型就绪后执行 `.\windows.cmd check`，确认两个 ready 字段为 true。Windows 若无法加载 ONNX DLL，请检查 Python 位数及 Microsoft Visual C++ 2015–2022 x64 运行库。程序仅监听 IPv4 回环地址，不需要设置公网端口映射。

## 数据和权限

默认程序环境在 `%LOCALAPPDATA%\HahahMemory\venv`，数据在同级的 `data`。自定义位置时，在每个窗口执行命令前设置 `$env:HAHAH_HOME = 'D:\HahahMemory'`。使用当前用户独享、源码目录以外的本地目录，避免共享盘和云同步文件夹。

首次初始化生成独立的管理员和 codex 写入账号。重装不重置已有身份。codex 可写 shared-memory 和 codex-local- 前缀的桌面项目。建议为其他 Agent 在管理页单独创建账号。备份时先停止服务，再复制整个 data 文件夹到安全位置，包含数据库、文件原件、角色和密钥。升级前保留备份，替换源码后重新安装依赖、启动并检查。请勿让两个进程同时打开同一数据目录。

## 可选接入

本地与云端数据相互独立。安装不会切换现有 Codex 配置、迁移历史或自动双写。MCP 地址为 `http://127.0.0.1:18765/memory/mcp`，使用 `data\keys\codex` 的内容作为 Bearer 凭据，禁止使用管理员密钥接入 Agent。

需要自动入库时，按 [README 的钩子配置](../README.md#hooks) 准备独立客户端目录，保留原配置备份。将本地 codex 凭据放入当前用户的独立环境变量 `HAHAH_LOCAL_WRITER_KEY`，重启客户端使环境变量生效。以下为需要合并到本地 `client.local.json` 的字段，保留项目映射等其余配置。不要将已有云端待投递队列复制到本地客户端。

```json
{
  "endpoint": "http://127.0.0.1:18765/memory",
  "allow_http": true,
  "key_env": "HAHAH_LOCAL_WRITER_KEY",
  "route_by_content": true,
  "semantic_project_routing": true,
  "default_private_project": "codex-local-personal"
}
```
