"""FastMCP 服务组装：61 个 HTTP 映射工具 + 4 个 SQLite 只读工具/资源。"""

from __future__ import annotations

import inspect
import json
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field as PydanticField

from .client import VshellClient, VshellError
from .config import VshellConfig, load_config
from .db import TABLES, VshellDbError, count_table, read_table
from .specs import SPECS, Param, Spec

MASK = "******"

_TYPE_MAP: dict[str, Any] = {
    "str": str,
    "int": int,
    "bool": bool,
    "dict": dict[str, Any],
    "list": list[Any],
    "any": Any,
}

_SENSITIVE_FRAGMENTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "vkey",
    "verifykey",
    "encryptsalt",
    "privatekey",
    "wxkey",
)


def mask_sensitive(value: Any) -> Any:
    """递归掩码：设置里的密码/密钥等字段 → ******（tool 结果返回前调用）。"""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower().replace("_", "")
            if any(frag in lowered for frag in _SENSITIVE_FRAGMENTS) and item not in (None, ""):
                out[key] = MASK
            else:
                out[key] = mask_sensitive(item)
        return out
    if isinstance(value, list):
        return [mask_sensitive(item) for item in value]
    return value


def _annotation_for(param: Param) -> Any:
    base = _TYPE_MAP.get(param.type, Any)
    if param.description:
        base = Annotated[base, PydanticField(description=param.description)]
    if param.required:
        return base
    try:
        return base | None
    except TypeError:  # Any 等无 __or__ 的情况
        return Any


def _build_signature(spec: Spec) -> inspect.Signature:
    """由 Spec.params 生成函数签名 → FastMCP 自动生成 pydantic 输入模型。"""
    parameters: list[inspect.Parameter] = []
    for p in spec.params:
        default = inspect.Parameter.empty if p.required else p.default
        parameters.append(
            inspect.Parameter(
                p.name,
                inspect.Parameter.KEYWORD_ONLY,
                default=default,
                annotation=_annotation_for(p),
            )
        )
    return inspect.Signature(parameters=parameters, return_annotation=CallToolResult)


def _success_result(result: Any) -> CallToolResult:
    try:
        text = json.dumps(result, ensure_ascii=False, default=str)
    except Exception:  # pragma: no cover - 极端不可序列化
        text = str(result)
    if len(text) > 4000:
        text = text[:4000] + "...(truncated)"
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent={"code": 0, "result": result},
        isError=False,
    )


def _error_result(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], isError=True)


def _tool_annotations(spec: Spec) -> ToolAnnotations:
    return ToolAnnotations(
        title=spec.name,
        readOnlyHint=not spec.mutate,
        destructiveHint=spec.destructive,
        idempotentHint=not spec.mutate,
        openWorldHint=True,
    )


def _make_api_tool(spec: Spec, client: VshellClient):
    async def _invoke(**kwargs: Any) -> CallToolResult:
        try:
            result = await client.call_spec(spec, kwargs)
            if spec.name == "vshell_setting_get":
                result = mask_sensitive(result)
            return _success_result(result)
        except VshellError as exc:
            return _error_result(str(exc))
        except Exception as exc:  # 兜底：统一 isError 文本
            return _error_result(f"vshell error: internal {type(exc).__name__}: {exc} ({spec.method} {spec.path})")

    _invoke.__name__ = spec.name
    _invoke.__qualname__ = spec.name
    _invoke.__doc__ = spec.description
    _invoke.__signature__ = _build_signature(spec)  # type: ignore[attr-defined]
    return _invoke


def register_api_tools(mcp: FastMCP, client: VshellClient, *, readonly: bool = False) -> int:
    count = 0
    for spec in SPECS:
        if readonly and spec.mutate:  # VSHELL_MCP_READONLY=1：只注册等级 0 的 tool
            continue
        mcp.add_tool(
            _make_api_tool(spec, client),
            name=spec.name,
            description=spec.description,
            annotations=_tool_annotations(spec),
        )
        count += 1
    return count


def register_db_tools(mcp: FastMCP, config: VshellConfig) -> int:
    """白名单 4 表的只读 SQLite 工具 vshell_db_<table>。"""
    count = 0
    for table in TABLES:
        def _make(table: str = table):
            def _tool(reveal: bool = False, limit: int = 200, offset: int = 0) -> CallToolResult:
                try:
                    rows = read_table(config.db_path, table, reveal=reveal, limit=limit, offset=offset)
                    total = count_table(config.db_path, table)
                    return _success_result(
                        {"table": table, "count": total, "returned": len(rows), "rows": rows}
                    )
                except VshellDbError as exc:
                    return _error_result(f"vshell error: db {exc}")

            _tool.__name__ = f"vshell_db_{table}"
            _tool.__qualname__ = f"vshell_db_{table}"
            _tool.__doc__ = (
                f"只读查询 SQLite 表 {table}（默认掩码敏感列，reveal=True 才显示原文）；"
                f"resource: vshell://db/{table}"
            )
            return _tool

        tool = _make()
        mcp.add_tool(
            tool,
            name=f"vshell_db_{table}",
            description=tool.__doc__,
            annotations=ToolAnnotations(
                title=f"vshell_db_{table}",
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        )
        count += 1
    return count


def register_db_resources(mcp: FastMCP, config: VshellConfig) -> int:
    count = 0
    for table in TABLES:
        def _make_reader(table: str = table):
            def _reader() -> str:
                try:
                    return json.dumps(read_table(config.db_path, table), ensure_ascii=False, default=str)
                except VshellDbError as exc:
                    return json.dumps({"error": str(exc)}, ensure_ascii=False)

            _reader.__name__ = f"vshell_db_{table}_resource"
            return _reader

        mcp.resource(
            f"vshell://db/{table}",
            name=f"vshell_db_{table}",
            description=f"SQLite 只读快照：{table}（默认掩码敏感列）",
            mime_type="application/json",
        )(_make_reader())
        count += 1
    return count


def register_extended_tools(mcp: FastMCP, client: VshellClient) -> int:
    """高层封装工具：在主机上执行 shell 命令（走 /api/terminal/ws 交互式终端）。"""

    async def vshell_exec_cmd(
        host_id: int,
        command: str,
        workdir: str = "",
        timeout_seconds: int = 60,
    ) -> CallToolResult:
        """在指定主机上执行一条 shell 命令，返回命令输出（stdout+stderr）。

        host_id: 主机 Id，可从 vshell_client_list 的 items[].Id 取；
        command: 单条非交互命令（如 whoami、ipconfig /all）；
        workdir: 可选，先 cd 到该目录再执行；
        timeout_seconds: 超时秒数，默认 60。
        """
        try:
            output = await client.exec_command(host_id, command, workdir or "", float(timeout_seconds or 60))
            return _success_result({"host_id": host_id, "command": command, "output": output})
        except VshellError as exc:
            return _error_result(str(exc))
        except Exception as exc:
            return _error_result(f"vshell error: internal {type(exc).__name__}: {exc}")

    mcp.add_tool(
        vshell_exec_cmd,
        name="vshell_exec_cmd",
        description=vshell_exec_cmd.__doc__,
        annotations=ToolAnnotations(
            title="vshell_exec_cmd",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=True,
        ),
    )
    return 1


def build_server(config: VshellConfig | None = None, *, host: str = "127.0.0.1", port: int = 8000) -> FastMCP:
    """构建 vshell-mcp 的 FastMCP 实例（stdio 由 __main__ 启动）。"""
    cfg = config or load_config()
    mcp = FastMCP(
        "vshell-mcp",
        instructions=(
            "vshell 4.9.3 外挂 MCP 服务：61 个 HTTP /api 映射工具 + vshell_exec_cmd（终端 WS 命令执行）"
            " + 4 个 SQLite 只读工具(vshell_db_*)。读走只读快照，写走 vshell 自己的 HTTP API；工具会自动登录并缓存 token。"
        ),
        host=host,
        port=port,
    )
    client = VshellClient(cfg)
    register_api_tools(mcp, client, readonly=cfg.readonly)
    register_extended_tools(mcp, client)
    register_db_tools(mcp, cfg)
    register_db_resources(mcp, cfg)
    mcp._vshell_client = client  # type: ignore[attr-defined]  # 测试/清理用
    return mcp
