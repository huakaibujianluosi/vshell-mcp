"""vshell-mcp 入口：python -m vshell_mcp 或 vshell-mcp 命令。"""

from __future__ import annotations

import argparse
import os

from .auth import TokenAuthMiddleware
from .config import load_config
from .server import build_server

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="vshell-mcp", description="vshell 4.9.3 外挂 MCP 服务")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP 传输方式（默认 stdio）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="streamable-http 监听地址")
    parser.add_argument("--port", type=int, default=8000, help="streamable-http 监听端口")
    parser.add_argument("--conf", default=None, help="setting.conf 路径（覆盖 VSHELL_CONF_PATH）")
    parser.add_argument(
        "--auth-token",
        default=None,
        help="streamable-http 共享令牌（默认读 VSHELL_MCP_TOKEN；绑定非回环地址时必填）",
    )
    args = parser.parse_args(argv)

    if args.conf:
        os.environ["VSHELL_CONF_PATH"] = args.conf

    config = load_config()
    mcp = build_server(config, host=args.host, port=args.port)

    if args.transport != "streamable-http":
        mcp.run(transport="stdio")
        return

    token = (args.auth_token or os.environ.get("VSHELL_MCP_TOKEN") or "").strip()
    if not token and args.host not in _LOOPBACK_HOSTS:
        parser.error("绑定非回环地址时必须提供 --auth-token 或 VSHELL_MCP_TOKEN，否则拒绝启动")
    if not token:
        mcp.run(transport="streamable-http")
        return

    import uvicorn

    app = mcp.streamable_http_app()
    app.add_middleware(TokenAuthMiddleware, token=token)  # type: ignore[arg-type]
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
