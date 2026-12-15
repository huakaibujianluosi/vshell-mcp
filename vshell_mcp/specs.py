"""vshell 4.9.3 前端 HTTP API 的声明式映射表（61 个 MCP tool）。

约定（见 vshell_mcp_mapping_design.md §4/§6）：
- 所有路径以 /api 开头；
- POST 的 params 走 JSON body；GET 的 params 走 JSON body；
- 响应包壳 {code, result, message}，出参统一为 result。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Param:
    """一个工具入参（type: str|int|bool|dict|list|any）。"""

    name: str
    type: str = "any"
    required: bool = False
    default: Any = None
    description: str = ""


@dataclass(frozen=True)
class Spec:
    """一个 vshell HTTP 接口对应的 MCP tool 定义。"""

    name: str
    method: str
    path: str
    params: tuple[Param, ...] = ()
    timeout: float = 30.0
    mutate: bool = False
    destructive: bool = False
    kind: str = "api"  # api | ws | download | upload
    token_in_query: bool = False
    description: str = ""


_P = Param


def _id(desc: str = "ID（客户端/监听器/隧道等的 Id）") -> Param:
    return Param("id", "any", True, None, desc)


def _payload(desc: str = "请求参数对象（JSON body；字段名由 vshell 页面动态构造，需抓包确认）") -> Param:
    return Param("payload", "dict", True, None, desc)


def _list_params(with_mode: bool = False) -> tuple[Param, ...]:
    items = [
        Param("page", "int", False, 1, "页码"),
        Param("pageSize", "int", False, 9999, "每页条数"),
        Param("status", "bool", False, None, "按状态过滤"),
    ]
    if with_mode:
        items.append(Param("mode", "str", False, None, "按模式过滤"))
    return tuple(items)


# --------------------------------------------------------------------------- #
# 6.1 会话 / 平台（7）
# --------------------------------------------------------------------------- #
SPECS: list[Spec] = [
    Spec(
        "vshell_login", "POST", "/api/login",
        (Param("username", "str", False, None, "用户名；不传用 setting.conf 的 web_username"),
         Param("password", "str", False, None, "密码；不传用 setting.conf 的 web_password")),
        mutate=True,
        description="登录 vshell 并缓存 token（进程内会话唯一）；对应 vshell: POST /api/login；"
                    "不传 username/password 时用 setting.conf 的 web_username/web_password。",
    ),
    Spec("vshell_logout", "GET", "/api/logout", mutate=True,
         description="注销 vshell 会话并清空缓存 token；对应 vshell: GET /api/logout。"),
    Spec("vshell_user_info", "GET", "/api/getUserInfo",
         description="读取当前登录用户信息；对应 vshell: GET /api/getUserInfo。"),
    Spec("vshell_perm_code", "GET", "/api/getPermCode",
         description="读取权限码列表；对应 vshell: GET /api/getPermCode。"),
    Spec("vshell_menu_list", "GET", "/api/getMenuList",
         description="读取菜单树；对应 vshell: GET /api/getMenuList。"),
    Spec("vshell_dashboard_info", "GET", "/api/dashboard/info",
         description="读取面板统计信息；对应 vshell: GET /api/dashboard/info。"),
    Spec("vshell_login_sso", "GET", "/api/loginSSO/{token}",
         (Param("token", "str", True, None, "SSO 登录 token（走路径，不是 query）"),),
         mutate=True,
         description="用 SSO token 登录；对应 vshell: GET /api/loginSSO/:token；token 为路径参数。"),

    # ----------------------------------------------------------------------- #
    # 6.2 client（6）
    # ----------------------------------------------------------------------- #
    Spec("vshell_client_list", "POST", "/api/client/list", _list_params(),
         description="客户端分页列表；对应 vshell: POST /api/client/list；params 走 JSON body，"
                     "常用 page=1,pageSize=9999,status=true。"),
    Spec("vshell_client_add", "POST", "/api/client/add", (_payload("客户端对象"),), mutate=True,
         description="新增客户端条目；对应 vshell: POST /api/client/add；payload 为客户端对象；副作用：写客户端列表。"),
    Spec("vshell_client_editremark", "POST", "/api/client/editremark",
         (_id(), Param("remark", "str", True, None, "备注")), mutate=True,
         description="修改客户端备注；对应 vshell: POST /api/client/editremark；参数 id、remark。"),
    Spec("vshell_client_delfile", "POST", "/api/client/delfile", (_id(),), mutate=True, destructive=True,
         description="删除客户端文件；对应 vshell: POST /api/client/delfile；参数 id；破坏性操作。"),
    Spec("vshell_client_delprocess", "POST", "/api/client/delprocess", (_id(),), mutate=True, destructive=True,
         description="删除客户端进程；对应 vshell: POST /api/client/delprocess；参数 id；破坏性操作。"),
    Spec("vshell_client_dellist", "POST", "/api/client/dellist", (_id("ID（可为数组，批量删除）"),),
         mutate=True, destructive=True,
         description="从客户端列表删除（批量）；对应 vshell: POST /api/client/dellist；参数 id；破坏性操作。"),

    # ----------------------------------------------------------------------- #
    # 6.3 listener（8）
    # ----------------------------------------------------------------------- #
    Spec("vshell_listener_list", "POST", "/api/listener/list", _list_params(with_mode=True),
         description="监听器分页列表；对应 vshell: POST /api/listener/list；params 走 JSON body"
                     "（page,pageSize,status,mode）。"),
    Spec("vshell_listener_add", "POST", "/api/listener/add", (_payload("listener 对象"),), mutate=True,
         description="新增监听器；对应 vshell: POST /api/listener/add；payload 为 listener 对象。"),
    Spec("vshell_listener_edit", "POST", "/api/listener/edit", (_payload("带 id 的 listener 对象"),), mutate=True,
         description="编辑监听器；对应 vshell: POST /api/listener/edit；payload 为带 id 的 listener 对象。"),
    Spec("vshell_listener_editremark", "POST", "/api/listener/editremark",
         (_id(), Param("remark", "str", True, None, "备注")), mutate=True,
         description="修改监听器备注；对应 vshell: POST /api/listener/editremark；参数 id、remark。"),
    Spec("vshell_listener_del", "POST", "/api/listener/del", (_id(),), mutate=True, destructive=True,
         description="删除监听器；对应 vshell: POST /api/listener/del；参数 id；破坏性操作。"),
    Spec("vshell_listener_dellist", "POST", "/api/listener/dellist", (_id("ID（可为数组，批量删除）"),),
         mutate=True, destructive=True,
         description="从监听器列表删除（批量）；对应 vshell: POST /api/listener/dellist；参数 id；破坏性操作。"),
    Spec("vshell_listener_start", "POST", "/api/listener/start", (_id(),), mutate=True,
         description="启动监听器；对应 vshell: POST /api/listener/start；参数 id。"),
    Spec("vshell_listener_stop", "POST", "/api/listener/stop", (_id(),), mutate=True,
         description="停止监听器；对应 vshell: POST /api/listener/stop；参数 id。"),

    # ----------------------------------------------------------------------- #
    # 6.4 tunnel（8）
    # ----------------------------------------------------------------------- #
    Spec("vshell_tunnel_list", "POST", "/api/tunnel/list", _list_params(),
         description="隧道分页列表；对应 vshell: POST /api/tunnel/list；params 走 JSON body"
                     "（page,pageSize,status）。"),
    Spec("vshell_tunnel_add", "POST", "/api/tunnel/add", (_payload("tunnel 对象"),), mutate=True,
         description="新增隧道；对应 vshell: POST /api/tunnel/add；payload 为 tunnel 对象。"),
    Spec("vshell_tunnel_edit", "POST", "/api/tunnel/edit", (_payload("带 id 的 tunnel 对象"),), mutate=True,
         description="编辑隧道；对应 vshell: POST /api/tunnel/edit；payload 为带 id 的 tunnel 对象。"),
    Spec("vshell_tunnel_editremark", "POST", "/api/tunnel/editremark",
         (_id(), Param("remark", "str", True, None, "备注")), mutate=True,
         description="修改隧道备注；对应 vshell: POST /api/tunnel/editremark；参数 id、remark。"),
    Spec("vshell_tunnel_del", "POST", "/api/tunnel/del", (_id(),), mutate=True, destructive=True,
         description="删除隧道；对应 vshell: POST /api/tunnel/del；参数 id；破坏性操作。"),
    Spec("vshell_tunnel_dellist", "POST", "/api/tunnel/dellist", (_id("ID（可为数组，批量删除）"),),
         mutate=True, destructive=True,
         description="从隧道列表删除（批量）；对应 vshell: POST /api/tunnel/dellist；参数 id；破坏性操作。"),
    Spec("vshell_tunnel_start", "POST", "/api/tunnel/start", (_id(),), mutate=True,
         description="启动隧道；对应 vshell: POST /api/tunnel/start；参数 id。"),
    Spec("vshell_tunnel_stop", "POST", "/api/tunnel/stop", (_id(),), mutate=True,
         description="停止隧道；对应 vshell: POST /api/tunnel/stop；参数 id。"),

    # ----------------------------------------------------------------------- #
    # 6.5 file（15）
    # ----------------------------------------------------------------------- #
    Spec("vshell_file_getdisk", "POST", "/api/file/getdisk", (_payload("file 请求参数"),),
         description="获取被控端磁盘/根列表；对应 vshell: POST /api/file/getdisk；payload 透传 JSON body。"),
    Spec("vshell_file_ls", "POST", "/api/file/ls", (_payload("file 请求参数（常见 id、path）"),),
         description="目录列表；对应 vshell: POST /api/file/ls；payload 透传 JSON body（常见 id/path）。"),
    Spec("vshell_file_mkdir", "POST", "/api/file/mkdir", (_payload("file 请求参数"),), mutate=True,
         description="新建目录；对应 vshell: POST /api/file/mkdir；副作用：在目标主机创建目录。"),
    Spec("vshell_file_touch", "POST", "/api/file/touch", (_payload("file 请求参数"),), mutate=True,
         description="新建文件；对应 vshell: POST /api/file/touch；副作用：在目标主机创建文件。"),
    Spec("vshell_file_modifytime", "POST", "/api/file/modifytime", (_payload("file 请求参数"),), mutate=True,
         description="修改文件时间；对应 vshell: POST /api/file/modifytime；payload 透传 JSON body。"),
    Spec("vshell_file_mv", "POST", "/api/file/mv", (_payload("file 请求参数"),), mutate=True,
         description="移动/重命名；对应 vshell: POST /api/file/mv；payload 透传 JSON body。"),
    Spec("vshell_file_rm", "POST", "/api/file/rm", (_payload("file 请求参数"),), mutate=True, destructive=True,
         description="删除文件；对应 vshell: POST /api/file/rm；破坏性操作。"),
    Spec("vshell_file_rmlist", "POST", "/api/file/rmlist", (_payload("file 请求参数"),), mutate=True, destructive=True,
         description="批量删除文件；对应 vshell: POST /api/file/rmlist；破坏性操作。"),
    Spec("vshell_file_cat", "POST", "/api/file/cat", (_payload("file 请求参数"),),
         description="读取文件内容；对应 vshell: POST /api/file/cat；payload 透传 JSON body。"),
    Spec("vshell_file_edit", "POST", "/api/file/edit", (_payload("file 请求参数（文件内容等）"),),
         timeout=600.0, mutate=True,
         description="写文件/编辑；对应 vshell: POST /api/file/edit；timeout 600s。"),
    Spec("vshell_file_wget", "POST", "/api/file/wget", (_payload("file 请求参数"),), mutate=True,
         description="让被控端远程下载到本机；对应 vshell: POST /api/file/wget；payload 透传 JSON body。"),
    Spec("vshell_file_downloadtoserver", "POST", "/api/file/downloadtoserver", (_payload("file 请求参数"),),
         timeout=86400.0, mutate=True,
         description="回传文件到 vshell 服务端；对应 vshell: POST /api/file/downloadtoserver；timeout 24h。"),
    Spec("vshell_file_getdownloadper", "POST", "/api/file/getdownloadper", (_payload("file 请求参数"),),
         description="查询下载进度；对应 vshell: POST /api/file/getdownloadper。"),
    Spec("vshell_file_downloadtooss", "POST", "/api/file/downloadtooss", (_payload("file 请求参数"),), mutate=True,
         description="上传文件到 OSS；对应 vshell: POST /api/file/downloadtooss。"),
    Spec("vshell_file_upload", "POST", "/api/file/upload",
         (Param("file_path", "str", True, None, "本地待上传文件的绝对路径"),
          Param("field_name", "str", False, "file", "multipart 表单文件字段名（默认 file）"),
          Param("payload", "dict", False, None, "额外表单字段（string 透传）")),
         timeout=86400.0, mutate=True, kind="upload",
         description="上传本地文件到被控端（multipart，timeout 24h）；对应 vshell: POST /api/file/upload。"),

    # ----------------------------------------------------------------------- #
    # 6.6 terminal / screen / screenshot（4）
    # ----------------------------------------------------------------------- #
    Spec("vshell_terminal_shell", "POST", "/api/terminal/shell", (_payload("terminal 请求参数"),), mutate=True,
         description="打开终端 shell 会话；对应 vshell: POST /api/terminal/shell；payload 透传 JSON body。"),
    Spec("vshell_terminal_ws", "WS", "/api/terminal/ws",
         (Param("id", "any", True, None, "客户端 Id"),),
         kind="ws",
         description="返回带 token 的终端 WebSocket 地址（xterm.js）；对应 vshell: WS /api/terminal/ws?id=&token=；"
                     "token 走 query。"),
    Spec("vshell_screen_ws", "WS", "/api/screen/ws",
         (Param("id", "any", True, None, "客户端 Id"),
          Param("quality", "int", False, None, "画质（可选）")),
         kind="ws",
         description="返回带 token 的屏幕 WebSocket 地址（binaryType=arraybuffer）；"
                     "对应 vshell: WS /api/screen/ws?id=&quality=&token=；token 走 query。"),
    Spec("vshell_screenshot_get", "GET", "/api/screenshot/get",
         (Param("id", "any", True, None, "客户端 Id"),
          Param("quality", "int", False, None, "画质")),
         timeout=120.0,
         description="获取单张截屏；对应 vshell: GET /api/screenshot/get；参数 id、quality；timeout 120s。"),

    # ----------------------------------------------------------------------- #
    # 6.7 setting（2）
    # ----------------------------------------------------------------------- #
    Spec("vshell_setting_get", "GET", "/api/setting/get",
         description="读取设置（返回前对密码/密钥做掩码）；对应 vshell: GET /api/setting/get。"),
    Spec("vshell_setting_edit", "POST", "/api/setting/edit", (_payload("设置对象"),), mutate=True,
         description="写设置；对应 vshell: POST /api/setting/edit；payload 为设置对象。"),

    # ----------------------------------------------------------------------- #
    # 6.8 download（6）— GET，token 走 query
    # ----------------------------------------------------------------------- #
    Spec("vshell_download_stage", "GET", "/api/download/stage",
         (Param("arch", "str", True, None, "目标架构"),
          Param("id", "any", True, None, "客户端 Id")),
         kind="download", token_in_query=True, mutate=True,
         description="生成 stage 载荷（二进制附件，落盘返回路径/sha256）；"
                     "对应 vshell: GET /api/download/stage；query: arch,id。"),
    Spec("vshell_download_shellcode", "GET", "/api/download/shellcode",
         (Param("arch", "str", True, None, "目标架构"),
          Param("format", "str", True, None, "格式"),
          Param("id", "any", True, None, "客户端 Id")),
         kind="download", token_in_query=True, mutate=True,
         description="生成 shellcode 载荷（二进制附件）；对应 vshell: GET /api/download/shellcode；"
                     "query: arch,format,id。"),
    Spec("vshell_download_listen", "GET", "/api/download/listen",
         (Param("arch", "str", True, None, "目标架构"),
          Param("tp", "str", True, None, "传输类型"),
          Param("host", "str", False, "0.0.0.0", "监听地址"),
          Param("port", "int", False, 49319, "监听端口"),
          Param("upx", "any", False, None, "是否 UPX"),
          Param("vkey", "str", False, None, "vkey"),
          Param("salt", "str", False, None, "加密盐"),
          Param("listen", "bool", False, True, "是否监听"),
          Param("ebpf", "bool", False, True, "是否 ebpf")),
         kind="download", token_in_query=True, mutate=True,
         description="生成 listen 载荷（二进制附件）；对应 vshell: GET /api/download/listen；"
                     "query: arch,tp,host,port,upx,vkey,salt,listen,ebpf"
                     "（默认 host=0.0.0.0,port=49319,listen=true,ebpf=true）。"),
    Spec("vshell_download_stageless", "GET", "/api/download/stageless",
         (Param("id", "any", True, None, "客户端 Id"),
          Param("arch", "str", True, None, "目标架构"),
          Param("upx", "any", False, None, "是否 UPX"),
          Param("proxy", "str", False, None, "代理")),
         kind="download", token_in_query=True, mutate=True,
         description="生成 stageless 载荷（二进制附件）；对应 vshell: GET /api/download/stageless；"
                     "query: id,arch,upx,proxy。"),
    Spec("vshell_download_dll", "GET", "/api/download/dll",
         (Param("id", "any", True, None, "客户端 Id"),
          Param("arch", "str", True, None, "目标架构"),
          Param("upx", "any", False, None, "是否 UPX"),
          Param("proxy", "str", False, None, "代理")),
         kind="download", token_in_query=True, mutate=True,
         description="生成 DLL 载荷（二进制附件）；对应 vshell: GET /api/download/dll；"
                     "query: id,arch,upx,proxy。"),
    Spec("vshell_download_listendll", "GET", "/api/download/listendll",
         (Param("arch", "str", True, None, "目标架构"),
          Param("tp", "str", True, None, "传输类型"),
          Param("host", "str", False, None, "监听地址"),
          Param("port", "int", False, None, "监听端口"),
          Param("vkey", "str", False, None, "vkey"),
          Param("salt", "str", False, None, "加密盐"),
          Param("upx", "any", False, None, "是否 UPX")),
         kind="download", token_in_query=True, mutate=True,
         description="生成 listen DLL 载荷（二进制附件）；对应 vshell: GET /api/download/listendll；"
                     "query: arch,tp,host,port,vkey,salt,upx。"),

    # ----------------------------------------------------------------------- #
    # 6.9 runner（3）
    # ----------------------------------------------------------------------- #
    Spec("vshell_runner_list", "GET", "/api/runner/list",
         description="列出 runner 插件；对应 vshell: GET /api/runner/list。"),
    Spec("vshell_runner_runplugin", "POST", "/api/runner/runplugin", (_payload("runner 请求参数"),), mutate=True,
         description="运行 runner 插件；对应 vshell: POST /api/runner/runplugin；payload 透传 JSON body。"),
    Spec("vshell_runner_upload", "POST", "/api/runner/upload",
         (Param("file_path", "str", True, None, "本地待上传文件的绝对路径"),
          Param("field_name", "str", False, "file", "multipart 表单文件字段名（默认 file）"),
          Param("payload", "dict", False, None, "额外表单字段")),
         timeout=86400.0, mutate=True, kind="upload",
         description="上传 runner 插件（multipart，timeout 24h）；对应 vshell: POST /api/runner/upload。"),

    # ----------------------------------------------------------------------- #
    # 6.10 install（2）
    # ----------------------------------------------------------------------- #
    Spec("vshell_install_install", "POST", "/api/install/install", (_payload("install 请求参数"),), mutate=True,
         description="安装客户端；对应 vshell: POST /api/install/install；payload 透传 JSON body。"),
    Spec("vshell_install_remove", "POST", "/api/install/remove", (_payload("install 请求参数"),),
         mutate=True, destructive=True,
         description="卸载客户端；对应 vshell: POST /api/install/remove；破坏性操作。"),
]

# 工具顺序应稳定可复现（按上表声明顺序）。
assert len(SPECS) == 61, f"expected 61 specs, got {len(SPECS)}"
assert len({s.name for s in SPECS}) == 61, "duplicate spec name"

SPEC_BY_NAME: dict[str, Spec] = {s.name: s for s in SPECS}
