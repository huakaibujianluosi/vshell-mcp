# vshell 4.9.3 外挂 MCP 服务 —— 接口映射设计

> 版本 v1.1 · 2026-12-15
> 对应实现：`vshell-mcp` v0.1.0（Python 3.11 + FastMCP）
> 对象：vshell 4.9.3 授权版（`v_linux_amd64`）
> 前提约束：**外挂独立进程，不修改 vshell 二进制**
> 依据：内嵌前端 JS 的 API 契约（`vshell_js_api_usage.txt`）、`db/data.db` schema（`sqlite_schema_dump.txt`）、`conf/setting.conf`、路由注册函数 `sub_1883DE0` 静态分析（`decomp_1883DE0.txt`）。这些分析材料不随仓库分发。

---

## 0. 摘要

`vshell-mcp` 不触碰 vshell 二进制，只做三件事：

1. 把 vshell 前端使用的 HTTP API（`/api/*`）按 1:1 封装为 MCP tool，共 61 个；
2. 用只读连接查询 SQLite `db/data.db`，提供 4 个工具与 4 个 resource；
3. 从 `conf/setting.conf` 读取地址与凭据完成自举。

在此基础上额外提供 1 个扩展工具 `vshell_exec_cmd`，通过 `/api/terminal/ws` 执行单条命令。工具总数 **66 = 61 + 4 + 1**。

所有写操作都交给 vshell 自己的 HTTP 接口，保证其内存态与落盘数据库一致。

---

## 1. 目标与非目标

### 1.1 目标

- 给 MCP Client（Trae / Claude 等）一套覆盖 vshell 全量管理面的工具集：会话、客户端、监听器、隧道、文件、终端/屏幕、设置、下载载荷、插件。
- 工具命名稳定、参数显式、错误可读。
- 只依赖前端已暴露的 HTTP API 契约，不依赖内部 Go 函数。

### 1.2 非目标

- 不修改 / 不 patch vshell 二进制。
- 不实现新的 C2 协议，不重写服务端。
- 不处理 License 校验。

### 1.3 三条数据通道

| 通道 | 用途 | 权限 | 实现要点 |
|---|---|---|---|
| HTTP `/api/*` | 主通道：读写全部业务 | 需 token | 与前端调用同源；`Token` 头 + 可选 Basic 头 |
| SQLite `db/data.db` | 只读查询 / 对账 / 兜底 | 本地文件（无鉴权） | `mode=ro` + `PRAGMA query_only=ON` + `busy_timeout=2000` |
| `conf/setting.conf` | 自举（端口 / 账号 / 开关） | 本地文件 | 启动读一次；密码不打印、不落日志 |

> 读走 SQLite 只用于「现场查询 / 列表枚举」这类纯只读用途；
> 所有会改变状态的操作（新增 / 编辑 / 删除 / 启停 / 上传 / 下发）一律走 HTTP API，避免绕过 vshell 内存状态导致不一致。
> 结果冲突时以 HTTP API 为准（内存为准），SQLite 只是落盘快照。

---

## 2. 拓扑

```
┌─────────────┐   stdio / streamable-http   ┌──────────────────────────────┐
│ MCP Client  │◄───────────────────────────►│  vshell-mcp (Python / FastMCP)
└─────────────┘                             └──┬───────────┬───────────┬───┘
                                               │           │           │
                                 HTTP /api/*   │   sqlite3 │  configparser
                                               ▼           ▼           ▼
                              vshell web (127.0.0.1:8082)  db/data.db  conf/setting.conf
```

- HTTP 客户端只指向 loopback；`web_ip=0.0.0.0` 只是 vshell 的监听地址。
- MCP 传输：默认 `stdio`；需要多客户端时用 `streamable-http`，并限制 `127.0.0.1` + 共享令牌。

---

## 3. 配置发现（自举）

实现位置：[`vshell_mcp/config.py`](../vshell_mcp/config.py)。

优先级：**环境变量 > `setting.conf` > 内置默认值**。查找顺序：

1. `VSHELL_CONF_PATH`
2. `VSHELL_ROOT/conf/setting.conf`
3. 当前目录及各级父目录下的 `conf/setting.conf`、`setting.conf`

读取的键：

| 键 | 用途 |
|---|---|
| `web_port` | `base_url` 端口，默认 `8082` |
| `web_username` | 登录用户名 |
| `web_password` | 登录密码（**不打印、不落日志**） |
| `web_basic_auth` | `true` 时所有请求额外带 HTTP Basic 头 |
| `web_open_ssl` | `false`=http / `true`=https |

- `base_url = "{scheme}://127.0.0.1:{web_port}/api"`，`scheme = https if web_open_ssl else http`。
- 环境变量覆盖：`VSHELL_BASE_URL`、`VSHELL_USERNAME`、`VSHELL_PASSWORD`、`VSHELL_BASIC_AUTH`、`VSHELL_CONF_PATH`、`VSHELL_ROOT`、`VSHELL_DB_PATH`、`VSHELL_MCP_READONLY`。
- SQLite 默认路径：`<vshell_root>/db/data.db`（由 `setting.conf` 位置推导）。
- `license=` 不参与本服务，也不解析。

---

## 4. 请求与认证约定

实现位置：[`vshell_mcp/client.py`](../vshell_mcp/client.py)。

1. **登录**：`POST /api/login`，JSON body `{username, password}` → 从响应 `result` 取 token。
   - `result` 允许是字符串，或包含 `token` / `Token` / `access_token` / `accessToken` / `jwt` / `authorization` 字段的对象。
   - 登录响应里找不到 token 时报 `登录响应里找不到 token（result 形状未知）`。
2. **普通请求**：Header `Token: <token>`。
3. **HTTP Basic**：`web_basic_auth=true` 时所有请求再加 `Authorization: Basic base64(username:password)`。
4. **响应包壳**：`{code, result, message}`。
   - `code = 0` → 成功，取 `result`；
   - `code = -1` → 业务错误，取 `message`；
   - `code = 401` → token 过期，自动重登后重试 1 次，仍失败则报错。
5. **WebSocket / 下载**：token 走 query 参数（不是 Header）：
   - `ws(s)://host/api/terminal/ws?id=<clientId>&token=<token>`
   - `ws(s)://host/api/screen/ws?id=<clientId>&quality=<q>&token=<token>`（`binaryType=arraybuffer`）
   - `/api/download/...?<args>&token=<token>`
6. **请求方法与参数位置**（以当前实现为准）：

   | 类型 | 方法 | 参数位置 |
   |---|---|---|
   | 普通接口 | POST | JSON body |
   | 普通接口 | GET | query string |
   | `download_*` | GET | query string（含 token） |
   | `terminal_ws` / `screen_ws` | WS | query string（含 token） |
   | `file_upload` / `runner_upload` | POST | multipart（`file` 字段 + 额外表单字段） |

   > 前端 axios 封装用的是 `config.params`（query string），与当前实现的 POST JSON body 存在差异，属于待动态确认项（见 §13）。
7. **路径前缀**：前端 `VITE_GLOB_API_URL=/api`，所有路径都带 `/api`。`vshell_login_sso` 的 token 走路径参数 `/api/loginSSO/{token}`。

---

## 5. 命名规范

- 统一前缀 `vshell_`，形如 `vshell_<domain>_<action>`，全小写 + 下划线。
- 域：`session` / `client` / `listener` / `tunnel` / `file` / `terminal` / `screen` / `screenshot` / `setting` / `download` / `runner` / `install`。
- 与 vshell API 严格 1:1，不做隐式合并。
- 扩展工具使用 `vshell_exec_cmd`，命名不与 API 域冲突。
- description 模板：`<中文动作说明>；对应 vshell: METHOD /api/path；<参数 / 超时 / 副作用>`。

---

## 6. 接口映射总表

约定：**P** = 参数（POST 走 JSON body，GET 走 query）；**R** = `result` 内容；出参统一为包壳里的 `result`。
工具定义集中在 [`vshell_mcp/specs.py`](../vshell_mcp/specs.py)。

### 6.1 会话 / 平台（7）

| MCP tool | METHOD | 路径 | P | 说明 |
|---|---|---|---|---|
| `vshell_login` | POST | `/api/login` | username, password | 登录并缓存 token（进程内会话唯一） |
| `vshell_logout` | GET | `/api/logout` | — | 清空 token |
| `vshell_user_info` | GET | `/api/getUserInfo` | — | 当前用户信息 |
| `vshell_perm_code` | GET | `/api/getPermCode` | — | 权限码列表 |
| `vshell_menu_list` | GET | `/api/getMenuList` | — | 菜单树 |
| `vshell_dashboard_info` | GET | `/api/dashboard/info` | — | 面板统计 |
| `vshell_login_sso` | GET | `/api/loginSSO/{token}` | token（path） | SSO 登录 |

### 6.2 client（6）

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_client_list` | POST | `/api/client/list` | page, pageSize, status（默认 `1 / 9999 / 不过滤`） |
| `vshell_client_add` | POST | `/api/client/add` | payload |
| `vshell_client_editremark` | POST | `/api/client/editremark` | id, remark |
| `vshell_client_delfile` | POST | `/api/client/delfile` | id |
| `vshell_client_delprocess` | POST | `/api/client/delprocess` | id |
| `vshell_client_dellist` | POST | `/api/client/dellist` | id |

### 6.3 listener（8）

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_listener_list` | POST | `/api/listener/list` | page, pageSize, status, mode |
| `vshell_listener_add` | POST | `/api/listener/add` | payload |
| `vshell_listener_edit` | POST | `/api/listener/edit` | payload（带 id） |
| `vshell_listener_editremark` | POST | `/api/listener/editremark` | id, remark |
| `vshell_listener_del` | POST | `/api/listener/del` | id |
| `vshell_listener_dellist` | POST | `/api/listener/dellist` | id |
| `vshell_listener_start` | POST | `/api/listener/start` | id |
| `vshell_listener_stop` | POST | `/api/listener/stop` | id |

### 6.4 tunnel（8）

与 listener 同构，路径前缀 `/api/tunnel/`：

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_tunnel_list` | POST | `/api/tunnel/list` | page, pageSize, status |
| `vshell_tunnel_add` | POST | `/api/tunnel/add` | payload |
| `vshell_tunnel_edit` | POST | `/api/tunnel/edit` | payload（带 id） |
| `vshell_tunnel_editremark` | POST | `/api/tunnel/editremark` | id, remark |
| `vshell_tunnel_del` | POST | `/api/tunnel/del` | id |
| `vshell_tunnel_dellist` | POST | `/api/tunnel/dellist` | id |
| `vshell_tunnel_start` | POST | `/api/tunnel/start` | id |
| `vshell_tunnel_stop` | POST | `/api/tunnel/stop` | id |

### 6.5 file（15）

> 前端统一是 `x => post({url:"/file/xxx", params:x})`，payload 由页面动态构造，字段名未写死在 JS 字面量里。
> 实现按 `{id, path, target}` 建模；`path` 是目录，`target` 是文件名。字段名仍需抓包确认（见 §13）。

| MCP tool | METHOD | 路径 | P / 超时 | 说明 |
|---|---|---|---|---|
| `vshell_file_getdisk` | POST | `/api/file/getdisk` | payload | 磁盘/根列表 |
| `vshell_file_ls` | POST | `/api/file/ls` | payload | 目录列表 |
| `vshell_file_mkdir` | POST | `/api/file/mkdir` | payload | 新建目录 |
| `vshell_file_touch` | POST | `/api/file/touch` | payload | 新建文件 |
| `vshell_file_modifytime` | POST | `/api/file/modifytime` | payload | 改时间 |
| `vshell_file_mv` | POST | `/api/file/mv` | payload | 移动/重命名 |
| `vshell_file_rm` | POST | `/api/file/rm` | payload | 删除 |
| `vshell_file_rmlist` | POST | `/api/file/rmlist` | payload | 批量删除 |
| `vshell_file_cat` | POST | `/api/file/cat` | payload | 读文件 |
| `vshell_file_edit` | POST | `/api/file/edit` | payload；**600s** | 写文件/编辑 |
| `vshell_file_wget` | POST | `/api/file/wget` | payload | 远程下载到被控端 |
| `vshell_file_downloadtoserver` | POST | `/api/file/downloadtoserver` | payload；**86400s** | 回传到服务端 |
| `vshell_file_getdownloadper` | POST | `/api/file/getdownloadper` | payload | 查询下载进度 |
| `vshell_file_downloadtooss` | POST | `/api/file/downloadtooss` | payload | 上传到 OSS |
| `vshell_file_upload` | POST | `/api/file/upload` | multipart；**86400s** | 上传文件（`file_path` / `field_name` / `payload`） |

### 6.6 terminal / screen / screenshot（4）

| MCP tool | METHOD | 路径 | P / 超时 | 说明 |
|---|---|---|---|---|
| `vshell_terminal_shell` | POST | `/api/terminal/shell` | payload | 打开终端 shell 会话 |
| `vshell_terminal_ws` | WS | `/api/terminal/ws?id=&token=` | id | 返回带 token 的 WS 地址 |
| `vshell_screen_ws` | WS | `/api/screen/ws?id=&quality=&token=` | id, quality | 返回带 token 的 WS 地址；`binaryType=arraybuffer` |
| `vshell_screenshot_get` | GET | `/api/screenshot/get` | id, quality；**120s** | 单张截屏 |

> WS 类不是请求-响应模型：工具只返回拼好 token 的 URL，token 只回给调用方，不打印日志。
> 会话型封装（打开 WS → 读写 → 关流）留待后续验证消息帧格式后再做。

### 6.7 setting（2）

| MCP tool | METHOD | 路径 | P | 说明 |
|---|---|---|---|---|
| `vshell_setting_get` | GET | `/api/setting/get` | — | 读设置；返回前对密码/密钥做掩码 |
| `vshell_setting_edit` | POST | `/api/setting/edit` | payload | 写设置 |

### 6.8 download（6）— GET，token 走 query

| MCP tool | 路径 | Query 参数 |
|---|---|---|
| `vshell_download_stage` | `/api/download/stage` | `arch`, `id` |
| `vshell_download_shellcode` | `/api/download/shellcode` | `arch`, `format`, `id` |
| `vshell_download_listen` | `/api/download/listen` | `arch`, `tp`, `host`, `port`, `upx`, `vkey`, `salt`, `listen`, `ebpf`（默认 host=0.0.0.0, port=49319, listen=true, ebpf=true） |
| `vshell_download_stageless` | `/api/download/stageless` | `id`, `arch`, `upx`, `proxy` |
| `vshell_download_dll` | `/api/download/dll` | `id`, `arch`, `upx`, `proxy` |
| `vshell_download_listendll` | `/api/download/listendll` | `arch`, `tp`, `host`, `port`, `vkey`, `salt`, `upx` |

返回是二进制附件：落盘到 `<tmp>/vshell_mcp_downloads/<name>`，返回 `path` / `filename` / `size` / `sha256` / `content_type`。
文件名优先取 `Content-Disposition`，否则用 `<tool>_<arch>_<id>_<ns>.bin`，并做路径穿越过滤。

### 6.9 runner（3）

| MCP tool | METHOD | 路径 | P / 超时 |
|---|---|---|---|
| `vshell_runner_list` | GET | `/api/runner/list` | — |
| `vshell_runner_runplugin` | POST | `/api/runner/runplugin` | payload |
| `vshell_runner_upload` | POST | `/api/runner/upload` | multipart；**86400s** |

### 6.10 install（2）

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_install_install` | POST | `/api/install/install` | payload |
| `vshell_install_remove` | POST | `/api/install/remove` | payload |

### 6.11 扩展工具（1）

| MCP tool | 通道 | 参数 | 说明 |
|---|---|---|---|
| `vshell_exec_cmd` | WS `/api/terminal/ws` | `host_id`, `command`, `workdir=""`, `timeout_seconds=60` | 单条非交互命令；最多尝试 3 次 |

实现要点：连接后等待 shell prompt → `stty -echo` + 固定 `PS1='> '`（Windows cmd 保持 `C:\...>`）→ 用随机 `MCPB_<hex>` / `MCPD_<hex>` 包裹命令并截取输出 → 去除 ANSI 转义。

### 6.12 其他 / 不映射

- `/wsFz`（WebSocket）：用途未确认，不映射。
- 前端页面路由（`/clientManager/index`、`/filemanager/index`、`/terminal/index`、`/screen/index`、`/screenshot/index`、`/listener/index`、`/tunnel/index`）：不映射。
- `/loginSSO/:token` 已在 §6.1 映射。

### 6.13 计数汇总

| 域 | 工具数 |
|---|---:|
| 会话 / 平台 | 7 |
| client | 6 |
| listener | 8 |
| tunnel | 8 |
| file | 15 |
| terminal / screen / screenshot | 4 |
| setting | 2 |
| download | 6 |
| runner | 3 |
| install | 2 |
| **HTTP 映射合计** | **61** |
| SQLite 只读 | 4 |
| 扩展 | 1 |
| **总计** | **66** |

按实现类型：普通 API 51 + 下载 6 + 上传 2 + WS 2 = 61。其中 `mutate=True` 45 个，`destructive=True` 10 个。

---

## 7. SQLite 只读资源映射

不提供任意 SQL 工具，只提供白名单只读工具/resource，避免注入。

| MCP resource / tool | 表 | 说明 |
|---|---|---|
| `vshell://db/clients` / `vshell_db_clients` | `clients` | 客户端/被控端快照 |
| `vshell://db/listeners` / `vshell_db_listeners` | `listeners` | 监听器快照 |
| `vshell://db/tunnels` / `vshell_db_tunnels` | `tunnels` | 隧道快照 |
| `vshell://db/hosts` / `vshell_db_hosts` | `hosts` | 域名反连快照 |

工具参数：`reveal=false`、`limit=200`、`offset=0`；返回 `{table, count, returned, rows}`，`count` 为表总行数。

列定义见 [`vshell_mcp/db.py`](../vshell_mcp/db.py)：

- **clients**: Id, IsConnect, VerifyKey, Tp, Addr, Remark, Status, LocalIP, UserName, HostName, Location, OsName, ProcessName, PingCheckTime, RateLimit, InletFlow, ExportFlow, FlowLimit, NoStore, NoDisplay, MaxConn, NowConn
- **listeners**: Id, Status, ListenAddr, ConnectAddr, Remark, Mode, Vkey, EncryptSalt, DisconnectTimeout, PingInterval, DNSDomain, PublicDNS, MaxDNSsize, OssUrl, NoStore
- **tunnels**: Id, Port, ServerIp, Mode, Status, RunStatus, ClientId, Ports, InletFlow, ExportFlow, FlowLimit, Username, Password, Remark, TargetAddr, NoStore, LocalPath, StripPre, HealthCheckTimeout, HealthMaxFail, HealthCheckInterval, HealthNextTime, HttpHealthUrl, HealthCheckType, HealthCheckTarget
- **hosts**: Id, Host, HeaderChange, HostChange, Location, Remark, Scheme, CertFilePath, KeyFilePath, NoStore, IsClose, InletFlow, ExportFlow, FlowLimit, ClientId, TargetStr, HealthCheckTimeout, HealthMaxFail, HealthCheckInterval, HealthNextTime, HttpHealthUrl, HealthCheckType, HealthCheckTarget

实现约定：

- `sqlite3.connect("file:<db>?mode=ro", uri=True)`；`PRAGMA query_only=ON`；`PRAGMA busy_timeout=2000`。
- 禁止任何写语句，不建临时表。
- 敏感列：`clients.VerifyKey`、`listeners.Vkey`、`listeners.EncryptSalt`、`tunnels.Password` → 默认 `******`，仅 `reveal=true` 返回原文。
- 数据库文件不存在时报 `vshell error: db 数据库不存在: <path>`。
- 默认 `db_path = <vshell_root>/db/data.db`。

---

## 8. 错误码与 MCP 映射

| 场景 | 判定 | 返回 |
|---|---|---|
| 连接失败（vshell 未起） | `httpx.ConnectError` | `isError=true`：`vshell 不可达: ... (METHOD /path)` |
| `code == 0` | 成功 | `structuredContent={code:0, result}` + 文本摘要（超 4000 字符截断） |
| `code != 0` | 业务错误 | `isError=true`：`vshell error: <code> <message> (METHOD /path)` |
| `code == 401` | token 过期 | 自动重登并重试 1 次；仍失败则按业务错误返回 |
| HTTP 401 | Basic 认证失败 | `HTTP 401 认证失败：请检查 web_username / web_password / web_basic_auth (...)` |
| HTTP >= 400 | 服务器错误 | `HTTP <status>: <text 前 300 字符> (...)` |
| 响应非 JSON | 解析失败 | `非 JSON 响应 (HTTP <status>): <text 前 200 字符> (...)` |
| 客户端超时 | `httpx.TimeoutException` | `超时 (<Xs>)：可重试或缩小范围 (METHOD /path)` |
| 内部异常 | 兜底 | `vshell error: internal <Type>: <msg> (METHOD /path)` |

统一错误体：`content[0].text` 为上述文本，`isError: true`。

---

## 9. 超时预算

| 接口 | 实现值 |
|---|---:|
| 普通 GET / POST | 30s |
| `/api/file/edit` | 600s |
| `/api/file/downloadtoserver` | 86400s |
| `/api/file/upload` | 86400s |
| `/api/runner/upload` | 86400s |
| `/api/screenshot/get` | 120s |
| `download_*` | 30s |
| WS URL 生成 | 30s（仅拼 URL，不建连） |
| `vshell_exec_cmd` | 默认 60s（可传 `timeout_seconds`） |

---

## 10. 安全与权限分级

工具注解（`ToolAnnotations`）：

| 等级 | 例子 | 标注 |
|---|---|---|
| 0 只读 | `*_list` / `*_get` / `dashboard_info` / WS URL / `db_*` | `readOnlyHint=true` |
| 1 变更 | `*_add` / `*_edit` / `*_start` / `*_stop` / upload / login | `destructiveHint=false` |
| 2 破坏 | `*_del` / `*_dellist` / `*_delprocess` / `*_delfile` / `file_rm` / `file_rmlist` / `install_remove` | `destructiveHint=true` |
| 3 载荷生成 | `download_*` | 非只读，敏感输出 |
| 4 命令执行 | `vshell_exec_cmd` | `destructiveHint=true` |

- 普通 API 工具：`idempotentHint = not mutate`，`openWorldHint=true`。
- SQLite 工具：`readOnlyHint=true`、`idempotentHint=true`、`openWorldHint=false`。
- `VSHELL_MCP_READONLY=1` 时只跳过 `mutate=True` 的 45 个工具，保留 16 个只读 API 工具 + 4 个 SQLite 工具 = 20 个。
- **已知问题**：`vshell_exec_cmd` 不受只读模式限制，仍会被注册。需要完全只读时请勿暴露该工具。
- 敏感字段掩码覆盖：SQLite 四表敏感列、`vshell_setting_get` 返回中的 `password/passwd/secret/token/vkey/verifykey/encryptsalt/privatekey/wxkey` 等字段；其他 HTTP 工具按 vshell 原样返回。
- 密码 / token 不写日志；下载文件只写 `<tmp>/vshell_mcp_downloads/`。
- 全局一把 `asyncio.Lock` 保护 login / 刷新 token。
- `streamable-http` 共享令牌支持 `Authorization: Bearer` / `X-MCP-Token` / `?token=`，常量时间比较；未配置令牌时禁止绑定非回环地址。

---

## 11. 实现结构

```
vshell_mcp/
├── __main__.py   # CLI 参数、transport 选择、令牌校验、uvicorn 启动
├── auth.py       # 纯 ASGI 共享令牌中间件（避免干扰 SSE 流）
├── config.py     # setting.conf 发现 + 环境变量覆盖 → VshellConfig
├── client.py     # HTTP/WS 客户端：登录、Token 头、包壳、401 重登、下载、上传、终端执行
├── db.py         # 只读 SQLite：白名单表、列校验、掩码
├── server.py     # FastMCP 组装：签名生成、注解、掩码、工具/资源注册
└── specs.py      # 61 条 Spec 声明
```

核心数据结构（[`specs.py`](../vshell_mcp/specs.py)）：

```python
@dataclass(frozen=True)
class Param:
    name: str
    type: str = "any"          # str | int | bool | dict | list | any
    required: bool = False
    default: Any = None
    description: str = ""

@dataclass(frozen=True)
class Spec:
    name: str
    method: str
    path: str
    params: tuple[Param, ...] = ()
    timeout: float = 30.0
    mutate: bool = False
    destructive: bool = False
    kind: str = "api"          # api | ws | download | upload
    token_in_query: bool = False
    description: str = ""
```

调用链：

1. `server.py` 由 `Spec.params` 生成函数签名与 pydantic 输入模型，注册为 MCP tool；
2. `VshellClient.call_spec()` 按 `kind` 分派：`api` → `api_call()`、`ws` → `_ws_result()`、`download` → `_download()`、`upload` → `_upload()`；
3. `api_call()` 统一处理认证头、参数位置、包壳解包、`code=401` 重登重试；
4. `server.py` 统一把结果包装成 `CallToolResult`，异常转 `isError` 文本；
5. `vshell_login` / `vshell_logout` 走专用方法，不按普通 API 处理。

---

## 12. 验证状态

**已完成（静态）**

- `SPECS` 共 61 条，无重复 name。
- 工具总数 66（61 + 4 db + 1 exec）与 README 一致。
- 每类工具的 `mutate` / `destructive` 标注与 §10 一致：45 个 `mutate=True`，10 个 `destructive=True`。
- 只读模式下注册 16 个 API 工具 + 4 个 DB 工具（`exec_cmd` 例外，见 §10）。
- `Spec.params` 能生成合法的函数签名与输入模型，`build_server()` 可正常构建。

**待完成（动态）**

1. 启动 `v_linux_amd64`，用 `setting.conf` 凭据 `POST /api/login`，记录 `result` 的真实形状。
2. 对比 `client/list {page:1,pageSize:9999,status:true}` 条数与 `select count(*) from clients`。
3. 抓包确认 POST 参数应在 query string 还是 JSON body。
4. 验证 `code=401` 的自动重登链路。
5. 逐个确认 `file/*` 的 payload 字段名与 `upload` 表单字段名。
6. 验证 `vshell_exec_cmd` 在 POSIX / Windows cmd 主机上的输出截取。
7. 验证 `screenshot/get` 返回形态（base64 还是 URL）。

---

## 13. 待确认 / 已知问题

1. `/api/login` 的 `result` 形状：实现已做容错，但缺少真实样本。
2. POST 参数位置：前端 axios 用 `config.params`（query），当前实现放 JSON body；需以实际部署版本为准。
3. `/file/*` 的 payload 字段名（`id` / `path` / `target` 组合）。
4. `/file/upload`、`/runner/upload` 的 multipart 字段名。
5. `/terminal/shell` 的 payload 字段。
6. `/wsFz` 的用途。
7. `/screenshot/get` 返回形态。
8. `/setting/edit` 的提交字段与需掩码字段。
9. `VSHELL_MCP_READONLY=1` 下 `vshell_exec_cmd` 仍注册，需要后续补开关。

---

## 14. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-12-15 | 初版设计：通道划分、61 条映射、SQLite 资源、错误与超时约定 |
| v1.1 | 2026-12-15 | 按实现校准：POST 参数位置、错误文本、超时值、工具计数（66）、只读模式实际行为、实现结构与验证状态 |

---

### 附：依据文件

- `vshell_analysis_report.md` §4–§6（认证约定 / API 清单 / 数据模型）
- `vshell_js_api_usage.txt`（前端 JS 的 `url:"..."` 上下文）
- `sqlite_schema_dump.txt`（四表 CREATE TABLE + 行数）
- `vshell_strings_region.txt`、`decomp_1883DE0.txt`（路由 / 字符串依据）

以上为分析阶段材料，不包含在仓库中；实现以代码与本文档为准。
