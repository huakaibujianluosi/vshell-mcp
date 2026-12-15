# vshell-mcp

vshell 4.9.3 的外挂 MCP 服务（Python 3.11 + 官方 `mcp` FastMCP）。不修改 vshell 二进制，通过 vshell 自己的 HTTP API 与终端 WebSocket 把操作暴露成 66 个 MCP 工具。

## 特性

- **61 个 HTTP /api 映射工具**：一一对应 vshell 前端用到的接口（session / client / listener / tunnel / file / terminal / screenshot / setting / download / runner / install 全量覆盖）
- **`vshell_exec_cmd`**：通过 `/api/terminal/ws` 交互式终端在主机上执行单条命令（POSIX shell 与 Windows cmd 都适配）
- **4 个 SQLite 只读工具**：`vshell_db_clients`、`vshell_db_listeners`、`vshell_db_tunnels`、`vshell_db_hosts`，并暴露同名 MCP resource `vshell://db/<table>`
- **敏感信息掩码**：`VerifyKey` / `Vkey` / `EncryptSalt` / `Password` 默认返回 `******`，传 `reveal=True` 才显示原文
- **只读模式**：`VSHELL_MCP_READONLY=1` 时只注册 20 个只读工具
- **HTTP 访问鉴权**：`streamable-http` 支持共享令牌（`Authorization: Bearer` / `X-MCP-Token` / `?token=`），绑定非回环地址时强制要求
- 自动登录、token 缓存、包壳 `code=401` 自动重登重试
- 两种传输：`stdio` 与 `streamable-http`

## 目录结构

```
vshell-mcp/
├── vshell_mcp/
│   ├── __init__.py
│   ├── __main__.py      # 入口：--transport / --host / --port / --conf / --auth-token
│   ├── auth.py          # streamable-http 共享令牌鉴权中间件
│   ├── client.py        # HTTP 客户端：登录/token/重试/上传下载/终端 WebSocket
│   ├── config.py        # 配置：setting.conf 自动发现 + 环境变量覆盖
│   ├── db.py            # SQLite 只读查询 + 敏感列掩码
│   ├── server.py        # FastMCP 组装与工具注册
│   └── specs.py         # 61 个 /api 的声明式映射表
├── docs/
│   └── mapping_design.md  # API 映射设计文档
├── examples/
│   ├── mcp-http.json      # streamable-http 方式接入 MCP 客户端
│   └── mcp-stdio.json     # stdio 方式接入 MCP 客户端
├── pyproject.toml
├── LICENSE
└── .gitignore
```

## 安装

```bash
git clone <repo-url> vshell-mcp
cd vshell-mcp
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -e .
```

## 配置

三选一（优先级：环境变量 > `--conf` > 自动发现）：

1. `--conf /path/to/vshell/conf/setting.conf`
2. 环境变量
3. 自动从 cwd（及父目录）找 `conf/setting.conf`

| 环境变量 | 说明 |
|---|---|
| `VSHELL_CONF_PATH` | `setting.conf` 的路径 |
| `VSHELL_BASE_URL` | vshell API 地址，如 `http://127.0.0.1:8082/api` |
| `VSHELL_USERNAME` / `VSHELL_PASSWORD` | 登录 vshell 的 web 账号 |
| `VSHELL_BASIC_AUTH` | `1`/`true` 时额外带 `Authorization: Basic` 头 |
| `VSHELL_DB_PATH` | SQLite 数据库路径，默认 `<vshell_root>/db/data.db` |
| `VSHELL_MCP_READONLY` | `1` 时只注册只读工具 |
| `VSHELL_MCP_TOKEN` | `streamable-http` 的共享访问令牌（非回环地址必填） |

`setting.conf` 里读取的字段：`web_port`、`web_username`、`web_password`、`web_basic_auth`、`web_open_ssl`。

## 运行

```bash
# stdio（给本地 MCP 客户端）
python -m vshell_mcp --conf /path/to/vshell/conf/setting.conf

# streamable-http（非本机访问必须带令牌）
export VSHELL_MCP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m vshell_mcp --transport streamable-http --host 0.0.0.0 --port 8000 \
  --conf /path/to/vshell/conf/setting.conf
```

对应的 MCP 客户端配置见 [examples/mcp-http.json](examples/mcp-http.json) 与 [examples/mcp-stdio.json](examples/mcp-stdio.json)。

## 访问鉴权

`streamable-http` 用共享令牌保护，客户端任选一种方式携带：

- 请求头 `Authorization: Bearer <token>`
- 请求头 `X-MCP-Token: <token>`
- URL 查询参数 `?token=<token>`（客户端不支持自定义请求头时用，注意会留在访问日志里）

令牌来自 `--auth-token` 或 `VSHELL_MCP_TOKEN`。未提供令牌时：绑定 `127.0.0.1` / `localhost` / `::1` 允许启动，绑定其他地址直接拒绝启动。未带令牌或令牌错误的请求一律返回 `401`。

## 工具一览（66）

- **session (7)**：`vshell_login` `vshell_logout` `vshell_user_info` `vshell_perm_code` `vshell_menu_list` `vshell_dashboard_info` `vshell_login_sso`
- **client (6)**：`vshell_client_list` `vshell_client_add` `vshell_client_editremark` `vshell_client_delfile` `vshell_client_delprocess` `vshell_client_dellist`
- **listener (8)**：`vshell_listener_list` `vshell_listener_add` `vshell_listener_edit` `vshell_listener_editremark` `vshell_listener_del` `vshell_listener_dellist` `vshell_listener_start` `vshell_listener_stop`
- **tunnel (8)**：`vshell_tunnel_list` `vshell_tunnel_add` `vshell_tunnel_edit` `vshell_tunnel_editremark` `vshell_tunnel_del` `vshell_tunnel_dellist` `vshell_tunnel_start` `vshell_tunnel_stop`
- **file (15)**：`vshell_file_getdisk` `vshell_file_ls` `vshell_file_mkdir` `vshell_file_touch` `vshell_file_modifytime` `vshell_file_mv` `vshell_file_rm` `vshell_file_rmlist` `vshell_file_cat` `vshell_file_edit` `vshell_file_wget` `vshell_file_downloadtoserver` `vshell_file_getdownloadper` `vshell_file_downloadtooss` `vshell_file_upload`
- **terminal / screenshot (4)**：`vshell_terminal_shell` `vshell_terminal_ws` `vshell_screen_ws` `vshell_screenshot_get`
- **setting (2)**：`vshell_setting_get` `vshell_setting_edit`
- **download (6)**：`vshell_download_stage` `vshell_download_shellcode` `vshell_download_listen` `vshell_download_stageless` `vshell_download_dll` `vshell_download_listendll`
- **runner (3)**：`vshell_runner_list` `vshell_runner_runplugin` `vshell_runner_upload`
- **install (2)**：`vshell_install_install` `vshell_install_remove`
- **SQLite 只读 (4)**：`vshell_db_clients` `vshell_db_listeners` `vshell_db_tunnels` `vshell_db_hosts`
- **扩展 (1)**：`vshell_exec_cmd(host_id, command, workdir?, timeout_seconds=60)`

### 文件接口的 payload 写法

`file_*` 的 `payload` 里，`path` 是**目录**，`target` 是**文件名**，例如：

```json
{"id": "15", "path": "C:/", "target": "scan_80.txt"}
```

## 说明

- 所有工具失败时返回 `isError=true` 的文本 `vshell error: <code> <message> (METHOD /path)`。
- 终端命令执行：`vshell_exec_cmd` 走 `/api/terminal/ws`（`terminal_shell` 实测返回空串）；只适合单条非交互命令。
- 仅用于授权的安全测试环境。
