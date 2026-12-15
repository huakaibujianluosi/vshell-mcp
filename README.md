# vshell-mcp

vshell 4.9.3 的外挂 MCP 服务，用 Python 3.11 + 官方 `mcp`（FastMCP）实现。不修改 vshell 二进制，只通过 vshell 自己的 HTTP API、终端 WebSocket 和 SQLite 快照，把它的管理面暴露成 66 个 MCP 工具。

> 仅用于获得授权的安全测试环境。工具包含命令执行、文件读写、载荷生成与删除类操作，误用会造成实际影响。

## 特性

- **61 个 vshell HTTP / API 映射工具**：session / client / listener / tunnel / file / terminal / screen / screenshot / setting / download / runner / install 全覆盖，命名与接口一一对应。
- **`vshell_exec_cmd`**：通过 `/api/terminal/ws` 在指定主机上执行单条命令，兼容 POSIX shell 与 Windows cmd，自动去除 ANSI 控制符。
- **4 个 SQLite 只读工具**：`vshell_db_clients`、`vshell_db_listeners`、`vshell_db_tunnels`、`vshell_db_hosts`，同时暴露同名 resource `vshell://db/<table>`。
- **敏感字段掩码**：SQLite 工具与 `vshell_setting_get` 返回前，把 `VerifyKey` / `Vkey` / `EncryptSalt` / `Password` 等字段替换为 `******`。
- **只读模式**：`VSHELL_MCP_READONLY=1` 时跳过 45 个写操作工具，只注册 16 个只读 API 工具（已知问题见[只读模式](#只读模式)）。
- **HTTP 访问鉴权**：`streamable-http` 支持共享令牌（`Authorization: Bearer` / `X-MCP-Token` / `?token=`），绑定非回环地址时强制要求令牌。
- **自动登录与重试**：进程内缓存 token，包壳 `code=401` 时自动重登并重试一次。
- **两种传输**：`stdio`（本地客户端）与 `streamable-http`（多客户端）。

## 工作方式

| 通道 | 用途 | 说明 |
|---|---|---|
| HTTP `/api/*` | 读写业务数据的主通道 | 与 vshell 前端调用同源；写操作全部走这里，保证内存态与落盘一致 |
| SQLite `db/data.db` | 只读查询、对账 | `mode=ro` + `PRAGMA query_only=ON`，只用白名单表 |
| `conf/setting.conf` | 自举配置 | 启动时读取一次；密码不打印、不落日志 |

冲突时以 HTTP API 返回为准，SQLite 只作为落盘快照。

## 环境要求

- Python 3.11+
- 可访问的 vshell 4.9.3 Web 端（默认 `127.0.0.1:8082`）
- 依赖：`mcp>=1.29.0,<2`、`httpx>=0.28.0`、`websockets>=12.0`

## 安装

```bash
git clone https://github.com/huakaibujianluosi/vshell-mcp.git
cd vshell-mcp
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -e .
```

安装后可用 `vshell-mcp` 命令，等价于 `python -m vshell_mcp`。

## 配置

配置来源优先级：**命令行/环境变量 > `setting.conf` > 内置默认值**。

1. `--conf /path/to/vshell/conf/setting.conf`
2. `VSHELL_CONF_PATH` 指向 `setting.conf`
3. 未指定时，从当前目录逐级向上查找 `conf/setting.conf` 或 `setting.conf`

### 环境变量

| 变量 | 说明 |
|---|---|
| `VSHELL_CONF_PATH` | `setting.conf` 路径 |
| `VSHELL_ROOT` | vshell 根目录，等价于指定 `<root>/conf/setting.conf` |
| `VSHELL_BASE_URL` | vshell API 地址，如 `http://127.0.0.1:8082/api`；默认按 `setting.conf` 拼接 |
| `VSHELL_USERNAME` / `VSHELL_PASSWORD` | 登录 vshell Web 的账号，覆盖 `setting.conf` |
| `VSHELL_BASIC_AUTH` | `1` / `true` / `yes` / `on` 时额外携带 `Authorization: Basic` 头 |
| `VSHELL_DB_PATH` | SQLite 路径，默认 `<vshell_root>/db/data.db` |
| `VSHELL_MCP_READONLY` | `1` 时进入只读模式 |
| `VSHELL_MCP_TOKEN` | `streamable-http` 共享访问令牌（绑定非回环地址时必填） |

### setting.conf 字段

从 `setting.conf` 读取：`web_port`、`web_username`、`web_password`、`web_basic_auth`、`web_open_ssl`。

- `base_url = {http|https}://127.0.0.1:{web_port}/api`，`web_open_ssl=true` 时用 HTTPS。
- `web_ip` 是 vshell 的监听地址，不参与连接；客户端始终连 `127.0.0.1`。
- `setting.conf` 含明文密码，不要提交到仓库（已列入 `.gitignore`）。

## 运行

### stdio（本地单客户端）

```bash
python -m vshell_mcp --conf /path/to/vshell/conf/setting.conf
```

### streamable-http（多客户端）

```bash
export VSHELL_MCP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"

python -m vshell_mcp \
  --transport streamable-http \
  --host 127.0.0.1 \
  --port 8000 \
  --conf /path/to/vshell/conf/setting.conf
```

命令行参数：`--transport {stdio,streamable-http}`、`--host`、`--port`、`--conf`、`--auth-token`。未提供 `--auth-token` 时读 `VSHELL_MCP_TOKEN`。

### 客户端接入

MCP 客户端配置示例见 [examples/mcp-stdio.json](examples/mcp-stdio.json)（stdio）与 [examples/mcp-http.json](examples/mcp-http.json)（streamable-http）。

## 访问鉴权

仅对 `streamable-http` 生效。客户端任选一种方式携带共享令牌：

| 方式 | 示例 |
|---|---|
| 请求头 | `Authorization: Bearer <token>` |
| 请求头 | `X-MCP-Token: <token>` |
| 查询参数 | `?token=<token>`（客户端不支持自定义请求头时使用，会留在访问日志里） |

- 依次尝试 Bearer → `X-MCP-Token` → `?token=`，用常量时间比较。
- 令牌缺失或错误：返回 `401` 与 `{"error":"unauthorized", ...}`。
- 未配置令牌时，仅允许绑定 `127.0.0.1` / `localhost` / `::1`，绑定其他地址直接拒绝启动。

## 工具总览

共 66 个：61 个 HTTP 映射 + 4 个 SQLite 只读 + 1 个终端命令执行。

| 域 | 数量 | 工具 |
|---|---:|---|
| 会话 / 平台 | 7 | `vshell_login` `vshell_logout` `vshell_user_info` `vshell_perm_code` `vshell_menu_list` `vshell_dashboard_info` `vshell_login_sso` |
| client | 6 | `vshell_client_list` `vshell_client_add` `vshell_client_editremark` `vshell_client_delfile` `vshell_client_delprocess` `vshell_client_dellist` |
| listener | 8 | `vshell_listener_list` `vshell_listener_add` `vshell_listener_edit` `vshell_listener_editremark` `vshell_listener_del` `vshell_listener_dellist` `vshell_listener_start` `vshell_listener_stop` |
| tunnel | 8 | `vshell_tunnel_list` `vshell_tunnel_add` `vshell_tunnel_edit` `vshell_tunnel_editremark` `vshell_tunnel_del` `vshell_tunnel_dellist` `vshell_tunnel_start` `vshell_tunnel_stop` |
| file | 15 | `getdisk` `ls` `mkdir` `touch` `modifytime` `mv` `rm` `rmlist` `cat` `edit` `wget` `downloadtoserver` `getdownloadper` `downloadtooss` `upload`（均带 `vshell_file_` 前缀） |
| terminal / screen / screenshot | 4 | `vshell_terminal_shell` `vshell_terminal_ws` `vshell_screen_ws` `vshell_screenshot_get` |
| setting | 2 | `vshell_setting_get` `vshell_setting_edit` |
| download | 6 | `vshell_download_stage` `vshell_download_shellcode` `vshell_download_listen` `vshell_download_stageless` `vshell_download_dll` `vshell_download_listendll` |
| runner | 3 | `vshell_runner_list` `vshell_runner_runplugin` `vshell_runner_upload` |
| install | 2 | `vshell_install_install` `vshell_install_remove` |
| SQLite 只读 | 4 | `vshell_db_clients` `vshell_db_listeners` `vshell_db_tunnels` `vshell_db_hosts` |
| 扩展 | 1 | `vshell_exec_cmd` |

### 返回值

成功时返回 `structuredContent = {"code": 0, "result": <接口 result>}`，同时把结果序列化为文本（超过 4000 字符截断）。

失败时返回 `isError=true`，文本形如：

```
vshell error: <code> <message> (METHOD /api/path)
```

### 文件接口的 payload 写法

`file_*` 的 `payload` 是对象，`path` 表示**目录**，`target` 表示**文件名**：

```json
{"id": "15", "path": "C:/", "target": "scan_80.txt"}
```

`vshell_file_upload` / `vshell_runner_upload` 的参数是 `file_path`（本地路径）、`field_name`（默认 `file`）、`payload`（额外表单字段）。

### 下载类工具

`download_*` 返回二进制文件的结构化结果：

```json
{"path": "<tmp>/vshell_mcp_downloads/xxx.bin", "filename": "xxx.bin", "size": 12345, "sha256": "...", "content_type": "..."}
```

落盘目录固定为 `<系统临时目录>/vshell_mcp_downloads/`。

### WebSocket 类工具

`vshell_terminal_ws`、`vshell_screen_ws` 不做会话代理，只返回拼好 token 的地址：

```json
{"url": "ws://127.0.0.1:8082/api/terminal/ws?id=15&token=..."}
```

该 URL 含 token，注意不要在日志或共享渠道中暴露。

### 终端命令执行

```text
vshell_exec_cmd(host_id: int, command: str, workdir: str = "", timeout_seconds: int = 60)
```

- `host_id` 取自 `vshell_client_list` 返回的 `items[].Id`。
- 只适合单条非交互命令（如 `whoami`、`ipconfig /all`），最多尝试 3 次。
- 默认超时 60 秒；`workdir` 非空时先切换目录。

### SQLite 工具

`vshell_db_<table>(reveal: bool = false, limit: int = 200, offset: int = 0)`，返回 `{table, count, returned, rows}`。

- 仅 4 张白名单表，不支持任意 SQL。
- 敏感列默认显示 `******`，`reveal=true` 才返回原文。

## 只读模式

`VSHELL_MCP_READONLY=1` 时：

- 跳过 45 个写操作工具（新增/编辑/删除/启停/上传/下发/登录等），保留 16 个只读 API 工具。
- 4 个 SQLite 工具正常注册，合计 20 个只读工具。
- 已知问题：`vshell_exec_cmd` 目前不受只读模式限制，仍会注册；需要完全只读时请勿暴露该工具。

## 排错

| 现象 | 排查方向 |
|---|---|
| 启动即报找不到配置 | 传 `--conf` 或设置 `VSHELL_CONF_PATH`；确认路径下确实有 `setting.conf` |
| `vshell 不可达` | vshell 未启动或端口不对；检查 `web_port`、`web_open_ssl`、`VSHELL_BASE_URL` |
| `HTTP 401 认证失败` | 检查 `web_username` / `web_password` / `web_basic_auth` |
| 工具调用返回「会话过期」 | token 失效且自动重登失败，确认账号密码仍有效 |
| DB 工具报「数据库不存在」 | 设置 `VSHELL_DB_PATH`，或确认 `setting.conf` 同级存在 `db/data.db` |
| 绑定非回环地址启动失败 | 必须提供 `--auth-token` 或 `VSHELL_MCP_TOKEN` |
| `vshell_exec_cmd` 报缺少 websockets | `pip install websockets` |

## 安全须知

- `setting.conf` 与 `db/data.db` 都含敏感信息，不要提交、不要外发。
- `streamable-http` 默认只监听回环地址；对外暴露时必须启用令牌并配合网络访问控制。
- WebSocket URL 与 `?token=` 形式都会携带明文 token，避免写入日志或工单。
- 建议先以 `VSHELL_MCP_READONLY=1` 接入，确认工具面后再按需放开写操作。
- 本项目的工具覆盖命令执行、文件删除、载荷生成，只能在授权范围内使用。

## 开发与验证

```bash
pip install -e .
python -c "from vshell_mcp.server import build_server; mcp = build_server(); print(mcp.name)"
```

- 设计文档：[docs/mapping_design.md](docs/mapping_design.md)，含接口映射表、错误映射、超时预算和待确认事项。
- 工具定义集中在 [vshell_mcp/specs.py](vshell_mcp/specs.py)，声明式 `Spec` 自动生成函数签名与输入模型。
- 仓库未包含自动化测试；接真实 vshell 前建议先跑一次 `vshell_dashboard_info` 做连通性检查。

## 已知限制

- POST 接口目前把参数放在 JSON body，GET 接口放在 query string；若与目标 vshell 版本预期不一致，需要按设计文档的「待确认」清单抓包核对。
- 文件类接口的部分字段名依赖 vshell 前端动态构造，未做穷举校验。
- `VSHELL_MCP_READONLY=1` 不会屏蔽 `vshell_exec_cmd`。
- 敏感字段掩码目前只覆盖 SQLite 工具与 `vshell_setting_get`；其他 HTTP 工具按 vshell 原样返回。

## License

Apache-2.0，见 [LICENSE](LICENSE)。
