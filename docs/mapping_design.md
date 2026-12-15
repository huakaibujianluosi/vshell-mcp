# vshell 4.9.3 外挂 MCP 服务 —— 接口映射设计

> 版本 v1.0 · 2026-12-15
> 对象：vshell 4.9.3 授权版 `v_linux_amd64`
> 前提约束：**外挂独立进程，不修改 vshell 二进制**
> 依据：内嵌前端 JS 的 API 契约（`vshell_js_api_usage.txt`）、`db/data.db` schema（`sqlite_schema_dump.txt`）、`conf/setting.conf`、路由注册函数 `sub_1883DE0` 静态分析（`decomp_1883DE0.txt`）

---

## 0. 摘要

外挂 MCP 服务（下称 `vshell-mcp`）不触碰二进制，只做三件事：

1. 把 vshell 自带的前端 HTTP API（`/api/*`）按 1:1 封装为 MCP tool；
2. 只读查询直接读 SQLite `db/data.db`（只读连接）；
3. 从 `conf/setting.conf` 读取地址与凭据完成自举。

所有写操作仍交给 vshell 自己的 HTTP 接口，保证其内存态与落盘数据库一致。

---

## 1. 目标与非目标

### 1.1 目标

- 给 MCP Client（Trae / Claude 等）一套覆盖 vshell 全量管理面的工具集：会话、客户端、监听器、隧道、文件管理、终端/屏幕、设置、下载载荷、插件。
- 工具命名稳定、参数显式、错误可读。
- 不依赖内部 Go 函数：只依赖前端已暴露的 HTTP API 契约。

### 1.2 非目标

- 不修改 / 不 patch vshell 二进制。
- 不实现新的 C2 协议，不重写服务端。
- 不处理 License 校验（另案）。

### 1.3 三条数据通道

| 通道 | 用途 | 权限 | 说明 |
|---|---|---|---|
| HTTP `/api/*` | 主通道：读写全部业务 | 需 token | 与前端调用完全同源 |
| SQLite `db/data.db` | 只读查询 / 对账 / 兜底 | 本地文件（无鉴权） | `mode=ro` + `PRAGMA query_only=1`，`busy_timeout` |
| `conf/setting.conf` | 自举（端口 / 账号 / 开关） | 本地文件 | 启动读一次；密码不打印 |

> 读走 SQLite 只做「现场查询 / 列表枚举」这类纯只读用途；
> 所有会改变状态的（新增 / 编辑 / 删除 / 启停 / 上传 / 下发）一律走 HTTP API，避免绕过 vshell 内存状态导致不一致。
> 结果冲突时以 HTTP API 为准（内存为准），SQLite 只是落盘快照。

---

## 2. 拓扑

```
┌─────────────┐   stdio / JSON-RPC   ┌──────────────────────────────┐
│ MCP Client  │◄────────────────────►│  vshell-mcp (Python / FastMCP)
└─────────────┘                      └──┬───────────┬───────────┬───┘
                                        │           │           │
                          HTTP /api/*   │   sqlite3 │  configparser
                                        ▼           ▼           ▼
                          vshell web (127.0.0.1:8082)  db/data.db  conf/setting.conf
```

- 本进程只在本机；HTTP 客户端只指向 loopback。
- MCP 传输：优先 `stdio`（本地）；需要多客户端时再开 `streamable-http` 并限制 127.0.0.1。

---

## 3. 配置发现（自举）

读 `<vshell_root>/conf/setting.conf`：

| 键 | 当前值 | 用途 |
|---|---|---|
| `web_ip` | `0.0.0.0` | 监听地址 → 客户端一律改写为 `127.0.0.1` |
| `web_port` | `8082` | `base_url` 端口 |
| `web_username` | `admin` | 登录用户名 |
| `web_password` | 见 setting.conf（不抄录） | 登录密码（**不落日志**） |
| `web_basic_auth` | `true` | 需要一层 HTTP Basic |
| `web_open_ssl` | `false` | false=http / true=https（证书 server.pem / server.key） |

- `base_url = "{scheme}://127.0.0.1:{web_port}/api"`，`scheme = https if web_open_ssl else http`
- 环境变量可覆盖（优先级最高）：`VSHELL_BASE_URL`、`VSHELL_USERNAME`、`VSHELL_PASSWORD`、`VSHELL_CONF_PATH`、`VSHELL_DB_PATH`、`VSHELL_MCP_READONLY`
- `web_ip=0.0.0.0` 只是监听地址，不能当连接地址用，一律用 `127.0.0.1`。
- `license=` 不参与本服务，也不解析。

---

## 4. 请求 / 认证约定（从前端 JS 还原，必须逐条照做）

1. **登录**：`POST /api/login`，参数 `username`、`password` → 从响应 `result` 取 token。
   - `result` 的实际形状（string 还是 `{token: ...}`）需动态确认；封装层要容错读取。
2. **普通请求**：Header `Token: <token>`（前端 requestInterceptors 原话 `e.headers.Token = ...`，`withToken!==false` 时才加）。
3. **HTTP Basic**：`web_basic_auth=true` 时所有请求再加 `Authorization: Basic base64(web_username:web_password)`。
4. **响应包壳**：`{code, result, message}`
   - `code = 0` → 成功，取 `result`
   - `code = -1` → 业务错误
   - `code = 401` → TOKEN 超时，前端会被强制退回登录态
5. **WebSocket / 下载**：token 走 query 参数 `token=`（不是 Header）
   - `ws(s)://host/api/terminal/ws?id=<clientId>&token=<token>`
   - `ws(s)://host/api/screen/ws?id=<clientId>&quality=<q>&token=<token>`（`binaryType=arraybuffer`）
   - `/api/download/...?...&token=<token>`
6. **请求方法**：几乎全 POST，`params` 走 query string（axios config 的 `params`）；`/download/*`、`/screenshot/get`、`/setting/get`、`/getUserInfo`、`/getPermCode`、`/getMenuList`、`/dashboard/info`、`/logout` 为 GET。
7. **前缀**：前端 `VITE_GLOB_API_URL=/api` → 所有路径前面加 `/api`。

---

## 5. 命名规范

- 统一前缀 `vshell_`，形如 `vshell_<domain>_<action>`，全小写 + 下划线（MCP tool name 允许 `[a-z0-9_]`）。
- 域：`auth` / `client` / `listener` / `tunnel` / `file` / `terminal` / `screen` / `screenshot` / `setting` / `download` / `runner` / `install`。
- 与 vshell API 严格 1:1，不做隐式合并。
- 可另加少量 composite（高层）工具，名字带后缀 `_find`，其实现必须由下方原子工具组成。
- description 模板：`<中文动作说明>；对应 vshell: METHOD /api/path；<参数 / 超时 / 副作用>`。

---

## 6. 接口映射总表

约定：**P** = 参数（POST 的 `params` → query string）；**R** = `result` 内容。出参统一为响应包壳的 `result`。

### 6.1 会话 / 平台（7）

| MCP tool | METHOD | 路径 | P | 说明 |
|---|---|---|---|---|
| `vshell_login` | POST | `/api/login` | username, password | 登录并缓存 token（进程内会话唯一） |
| `vshell_logout` | GET | `/api/logout` | — | 清空 token |
| `vshell_user_info` | GET | `/api/getUserInfo` | — | 当前用户信息 |
| `vshell_perm_code` | GET | `/api/getPermCode` | — | 权限码列表 |
| `vshell_menu_list` | GET | `/api/getMenuList` | — | 菜单树 |
| `vshell_dashboard_info` | GET | `/api/dashboard/info` | — | 面板统计 |
| `vshell_login_sso` | GET | `/api/loginSSO/:token` | `token`（path） | SSO 登录 |

### 6.2 client（6）

| MCP tool | METHOD | 路径 | P | 说明 |
|---|---|---|---|---|
| `vshell_client_list` | POST | `/api/client/list` | page, pageSize, status | 分页列表；常用 `{page:1,pageSize:9999,status:true}` |
| `vshell_client_add` | POST | `/api/client/add` | 客户端对象 | 新增客户端条目 |
| `vshell_client_editremark` | POST | `/api/client/editremark` | id, remark | 改备注 |
| `vshell_client_delfile` | POST | `/api/client/delfile` | id | 删除客户端文件 |
| `vshell_client_delprocess` | POST | `/api/client/delprocess` | id | 删除客户端进程 |
| `vshell_client_dellist` | POST | `/api/client/dellist` | id | 从列表删除（批量） |

### 6.3 listener（8）

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_listener_list` | POST | `/api/listener/list` | page, pageSize, status, mode |
| `vshell_listener_add` | POST | `/api/listener/add` | listener 对象 |
| `vshell_listener_edit` | POST | `/api/listener/edit` | listener 对象（带 id） |
| `vshell_listener_editremark` | POST | `/api/listener/editremark` | id, remark |
| `vshell_listener_del` | POST | `/api/listener/del` | id |
| `vshell_listener_dellist` | POST | `/api/listener/dellist` | id |
| `vshell_listener_start` | POST | `/api/listener/start` | id |
| `vshell_listener_stop` | POST | `/api/listener/stop` | id |

### 6.4 tunnel（8）

与 listener 同构（路径前缀 `/api/tunnel/`，参数一致）：

`vshell_tunnel_list`、`vshell_tunnel_add`、`vshell_tunnel_edit`、`vshell_tunnel_editremark`、`vshell_tunnel_del`、`vshell_tunnel_dellist`、`vshell_tunnel_start`、`vshell_tunnel_stop`

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_tunnel_list` | POST | `/api/tunnel/list` | page, pageSize, status |
| `vshell_tunnel_add` | POST | `/api/tunnel/add` | tunnel 对象 |
| `vshell_tunnel_edit` | POST | `/api/tunnel/edit` | tunnel 对象（带 id） |
| `vshell_tunnel_editremark` | POST | `/api/tunnel/editremark` | id, remark |
| `vshell_tunnel_del` | POST | `/api/tunnel/del` | id |
| `vshell_tunnel_dellist` | POST | `/api/tunnel/dellist` | id |
| `vshell_tunnel_start` | POST | `/api/tunnel/start` | id |
| `vshell_tunnel_stop` | POST | `/api/tunnel/stop` | id |

### 6.5 file（15）

> 前端这些调用统一是 `x => post({url:"/file/xxx", params:x})`，payload 由页面动态构造，
> 字段名没有写死在 JS 字面量里 → 实现时必须抓包确认（见 §13）；建议按 `{id, path}` 两类字段建模。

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
| `vshell_file_edit` | POST | `/api/file/edit` | payload；**timeout 600s** | 写文件/编辑 |
| `vshell_file_wget` | POST | `/api/file/wget` | payload | 远程下载到被控端 |
| `vshell_file_downloadtoserver` | POST | `/api/file/downloadtoserver` | payload；**timeout 24h** | 回传到服务端 |
| `vshell_file_getdownloadper` | POST | `/api/file/getdownloadper` | payload | 查询下载进度 |
| `vshell_file_downloadtooss` | POST | `/api/file/downloadtooss` | payload | 上传到 OSS |
| `vshell_file_upload` | POST | `/api/file/upload` | multipart；**timeout 24h** | 上传文件 |

### 6.6 terminal / screen / screenshot（4）

| MCP tool | METHOD | 路径 | P / 超时 | 说明 |
|---|---|---|---|---|
| `vshell_terminal_shell` | POST | `/api/terminal/shell` | payload | 打开终端 shell 会话 |
| `vshell_terminal_ws` | WS | `/api/terminal/ws?id=&token=` | id；token 走 query | 返回带 token 的 WS 地址（xterm.js） |
| `vshell_screen_ws` | WS | `/api/screen/ws?id=&quality=&token=` | id, quality | 返回带 token 的 WS 地址；`binaryType=arraybuffer` |
| `vshell_screenshot_get` | GET | `/api/screenshot/get` | id, quality；**timeout 120s** | 单张截屏 |

> WS 类不是请求-响应模型：v1 的 MCP tool 只返回拼好 token 的 URL（token 只回给调用方，不打印日志）；
> v2 可做「会话型」工具（打开 WS → 读写 → 关流）——需要另外验证消息帧格式。

### 6.7 setting（2）

| MCP tool | METHOD | 路径 | P | 说明 |
|---|---|---|---|---|
| `vshell_setting_get` | GET | `/api/setting/get` | — | 读设置；返回前对密码/密钥做掩码 |
| `vshell_setting_edit` | POST | `/api/setting/edit` | 设置对象 | 写设置 |

### 6.8 download（6）— GET，token 走 query

| MCP tool | 路径 | Query 参数 |
|---|---|---|
| `vshell_download_stage` | `/api/download/stage` | `arch`, `id` |
| `vshell_download_shellcode` | `/api/download/shellcode` | `arch`, `format`, `id` |
| `vshell_download_listen` | `/api/download/listen` | `arch`, `tp`, `host`, `port`, `upx`, `vkey`, `salt`, `listen`, `ebpf`（前端默认 host=0.0.0.0, port=49319, listen=true, ebpf=true） |
| `vshell_download_stageless` | `/api/download/stageless` | `id`, `arch`, `upx`, `proxy` |
| `vshell_download_dll` | `/api/download/dll` | `id`, `arch`, `upx`, `proxy` |
| `vshell_download_listendll` | `/api/download/listendll` | `arch`, `tp`, `host`, `port`, `vkey`, `salt`, `upx` |

> 返回是二进制附件；MCP tool 落盘到 `<tmp>/vshell_mcp_downloads/<name>` 并返回绝对路径 + 字节数 + sha256。

### 6.9 runner（3）

| MCP tool | METHOD | 路径 | P / 超时 |
|---|---|---|---|
| `vshell_runner_list` | GET | `/api/runner/list` | — |
| `vshell_runner_runplugin` | POST | `/api/runner/runplugin` | payload |
| `vshell_runner_upload` | POST | `/api/runner/upload` | multipart；timeout 24h |

### 6.10 install（2）

| MCP tool | METHOD | 路径 | P |
|---|---|---|---|
| `vshell_install_install` | POST | `/api/install/install` | payload |
| `vshell_install_remove` | POST | `/api/install/remove` | payload |

### 6.11 其他 / 不映射

- `/wsFz`（WebSocket）：用途未确认 → 不放映射表，列入 §13 待确认。
- 前端页面路由（`/clientManager/index`、`/filemanager/index`、`/terminal/index`、`/screen/index`、`/screenshot/index`、`/listener/index`、`/tunnel/index`）：页面路由，不映射。
- `/loginSSO/:token` 已在 §6.1 映射。

### 6.12 计数汇总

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
| **合计** | **61** |

---

## 7. SQLite 只读资源映射

不提供任意 SQL 工具；只提供白名单只读 resource/tool，防注入。

| MCP resource / tool | 表 | 说明 |
|---|---|---|
| `vshell://db/clients` / `vshell_db_clients` | `clients` | 客户端/被控端快照 |
| `vshell://db/listeners` / `vshell_db_listeners` | `listeners` | 监听器快照 |
| `vshell://db/tunnels` / `vshell_db_tunnels` | `tunnels` | 隧道快照 |
| `vshell://db/hosts` / `vshell_db_hosts` | `hosts` | 域名反连快照 |

列（与 `sqlite_schema_dump.txt` 一致）：

- **clients**: Id, IsConnect, VerifyKey, Tp, Addr, Remark, Status, LocalIP, UserName, HostName, Location, OsName, ProcessName, PingCheckTime, RateLimit, InletFlow, ExportFlow, FlowLimit, NoStore, NoDisplay, MaxConn, NowConn
- **listeners**: Id, Status, ListenAddr, ConnectAddr, Remark, Mode, Vkey, EncryptSalt, DisconnectTimeout, PingInterval, DNSDomain, PublicDNS, MaxDNSsize, OssUrl, NoStore
- **tunnels**: Id, Port, ServerIp, Mode, Status, RunStatus, ClientId, Ports, InletFlow, ExportFlow, FlowLimit, Username, Password, Remark, TargetAddr, NoStore, LocalPath, StripPre, HealthCheckTimeout, HealthMaxFail, HealthCheckInterval, HealthNextTime, HttpHealthUrl, HealthCheckType, HealthCheckTarget
- **hosts**: Id, Host, HeaderChange, HostChange, Location, Remark, Scheme, CertFilePath, KeyFilePath, NoStore, IsClose, InletFlow, ExportFlow, FlowLimit, ClientId, TargetStr, HealthCheckTimeout, HealthMaxFail, HealthCheckInterval, HealthNextTime, HttpHealthUrl, HealthCheckType, HealthCheckTarget

实现约定：

- `sqlite3.connect("file:<db>?mode=ro", uri=True)`；`PRAGMA query_only=ON`；`PRAGMA busy_timeout=2000`。
- 禁止任何写语句；不建临时表。
- 敏感列：`clients.VerifyKey`、`listeners.Vkey`、`listeners.EncryptSalt`、`tunnels.Password` → 默认掩码（`******`），仅显式 `reveal=True` 才返回。
- 默认 `db_path = <vshell_root>/db/data.db`；当前四表行数 clients=1, listeners=1, tunnels=0, hosts=0。

---

## 8. 错误码 / 异常的 MCP 映射

| 场景 | 判定 | MCP 返回 |
|---|---|---|
| HTTP 连接失败（vshell 未起） | ConnectError | `isError=true`，文本 `vshell 不可达: ...` |
| `code == 0` | 成功 | 正常结果：`structuredContent = {code:0, result: ...}` + 文本摘要 |
| `code == -1` | 业务错误 | `isError=true`，文本 `message` |
| `code == 401` | token 过期 | 自动 `login` 一次并重试 1 次；仍失败 → `isError`「会话过期，请重新登录」 |
| HTTP 401 | Basic 认证失败 | 提示检查 `web_username` / `web_password` / `web_basic_auth` |
| HTTP 403 | 权限不足 | 原样 message |
| HTTP 5xx | 服务器错误 | 原样 |
| 客户端超时 | TimeoutException | 「超时 (Xs)：可重试或缩小范围」 |

统一错误体：`content[0].text = "vshell error: <code> <message> (METHOD /api/path)"`，`isError: true`。

---

## 9. 超时预算

| 接口 | 前端 timeout | MCP 建议 |
|---|---:|---:|
| 普通 GET / POST | 默认 | 30s |
| `/file/edit` | 600s | 600s |
| `/file/downloadtoserver` | 24h | 86400s |
| `/file/upload` | 24h | 86400s |
| `/runner/upload` | 24h | 86400s |
| `/screenshot/get` | 120s | 120s |
| WS `/screen/ws` | 无 | connect 10s，读 60s |
| WS `/terminal/ws` | 无 | connect 10s，读 60s |

---

## 10. 安全与权限分级

MCP tool annotations：`readOnlyHint` / `destructiveHint` / `idempotentHint` / `openWorldHint`。

| 等级 | 例子 | 标注 |
|---|---|---|
| 0 只读 | `*_list` / `*_get` / `dashboard_info` | `readOnlyHint=true` |
| 1 变更 | `*_add` / `*_edit` / `*_start` / `*_stop` / upload | `destructiveHint=false` |
| 2 破坏 | `*_del` / `*_dellist` / `*_delprocess` / `*_delfile` / `file_rm` / `file_rmlist` / `install_remove` | `destructiveHint=true` |
| 3 载荷生成 | `download_*` | 非只读，敏感输出 |

- 设置 `VSHELL_MCP_READONLY=1` 时只注册等级 0 的 tool。
- 密码 / token 不写日志；tool 结果对 `VerifyKey`、`Vkey`、`Password`、`EncryptSalt` 及设置里的密码做掩码。
- 下载文件只写 `<tmp>/vshell_mcp_downloads/` 白名单目录。
- 全局一把 asyncio lock 保护 login/刷新 token。

---

## 11. FastMCP 骨架（声明式，实现阶段落地）

```python
from dataclasses import dataclass
from mcp.server.fastmcp import FastMCP

@dataclass(frozen=True)
class Spec:
    name: str
    method: str
    path: str
    params: tuple[str, ...] = ()
    timeout: float = 30.0
    mutate: bool = False
    destructive: bool = False

SPECS = [
    Spec("vshell_login", "POST", "/api/login", ("username", "password")),
    Spec("vshell_client_list", "POST", "/api/client/list", ("page", "pageSize", "status")),
    Spec("vshell_client_dellist", "POST", "/api/client/dellist", ("id",), mutate=True, destructive=True),
    Spec("vshell_file_edit", "POST", "/api/file/edit", ("id", "path"), timeout=600, mutate=True),
    # ... 其余 57 个同上（见 §6）
]

class VshellClient:
    async def call(self, spec: Spec, **kw):
        # 1) Basic header（web_basic_auth=true 时）
        # 2) Token: <token> header（/download/* 例外走 query token）
        # 3) POST 的 params 走 query string
        data = await self.request(spec.method, spec.path, kw, spec.timeout)
        if data["code"] == 401:
            await self.login()
            data = await self.request(...)          # 重试 1 次
        if data["code"] != 0:
            raise ToolError(data["message"])
        return data["result"]

def register(mcp: FastMCP, client: VshellClient):
    for s in SPECS:
        if READONLY and s.mutate:
            continue
        # 由 s.params 生成 pydantic 输入模型 + 绑定 s 的闭包
        mcp.tool(name=s.name, annotations={"readOnlyHint": not s.mutate,
                                            "destructiveHint": s.destructive})(make_tool(s, client))
```

- 每个 tool 的参数模型由 `Spec.params` 生成（必填 / 可选），description 拼上「对应 vshell: METHOD path」。
- 一个通用 `VshellClient.call` 统一处理认证、响应包壳、401 重登、超时。

---

## 12. 验证计划

**静态断言**

- `SPECS` 里每条 `path` 都能在 `vshell_js_api_usage.txt` 的 50 个 URL 字面量 + `vshell_strings_region.txt` 里查得到（除 `file/upload`、`runner/upload`、WS 路径这些额外来源）。
- tool 总数 = 61；无重复 name。
- `mcp.list_tools()` 的 name / 描述 / annotations 与 §6/§10 一致。

**动态验证（待做）**

1. 起 `v_linux_amd64` → `POST /api/login` 用 setting.conf 的 admin 凭据 → 记录 result 的真实形状。
2. `client/list {page:1,pageSize:9999,status:true}` 的条数 与 `sqlite3 db/data.db "select count(*) from clients"` = 1 对账。
3. `tools/list` 返回 61，`vshell_dashboard_info` 调用成功。
4. 抓一次请求确认 POST 的 `params` 在 query string 而不是 JSON body（若不是，回退 form）。
5. 验证 code=401 的自动重登链路。

---

## 13. 待确认（动态验证清单）

1. `/api/login` 的 `result` 是 string 还是 `{token: ...}`；`code=401` 是否真的触发登出。
2. POST 的 `params`：前端 axios wrapper 的 `params` 应为 query string（axios config.params）→ 抓包确认。
3. `/file/*` 的 payload 字段名（`id` / `path` 等具体字段）。
4. `/file/upload`、`/runner/upload` multipart 的表单字段名。
5. `/terminal/shell` 的 payload 字段；`/terminal/ws` 的 query 参数（现结论来自路由扫描：`id`、`token`）。
6. `/wsFz` 的用途。
7. `/screenshot/get` 的返回形态（base64 还是 url）。
8. `/setting/edit` 提交的字段名，以及返回里哪些字段需掩码。

---

### 附：依据文件

- `vshell_analysis_report.md` §4–§6（认证约定 / API 清单 / 数据模型）
- `vshell_js_api_usage.txt`（前端 JS 的 `url:"..."` 上下文）
- `sqlite_schema_dump.txt`（四表 CREATE TABLE + 行数）
- `vshell_strings_region.txt`、`decomp_1883DE0.txt`（路由 / 字符串依据）
