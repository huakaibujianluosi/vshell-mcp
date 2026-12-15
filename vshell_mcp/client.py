"""vshell HTTP API 客户端：登录 / token 头 / 响应包壳 / 401 自动重登 / 超时 / 上传下载。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlencode

import httpx

from .config import VshellConfig
from .specs import Spec

DOWNLOADS_DIR_NAME = "vshell_mcp_downloads"


class VshellError(Exception):
    """vshell 调用统一异常基类；str(e) 即给 MCP 客户端的可读文本。"""


class VshellAPIError(VshellError):
    """vshell 业务包壳返回 code != 0。"""

    def __init__(self, code: Any, message: str, call: str = ""):
        self.code = code
        self.message = message
        self.call = call
        text = f"vshell error: {code} {message}".strip()
        if call:
            text += f" ({call})"
        super().__init__(text)


def _as_int(value: Any, default: int = -1) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _extract_token(result: Any) -> str | None:
    """登录 result 的形状动态确认：容忍 string 与 {token: ...} 两种。"""
    if isinstance(result, str):
        return result or None
    if isinstance(result, dict):
        for key in ("token", "Token", "access_token", "accessToken", "jwt", "authorization"):
            value = result.get(key)
            if isinstance(value, str) and value:
                return value
    return None


def _clean_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """去掉 None；dict 值序列化为 JSON 文本（axios params 走 query string）。"""
    out: dict[str, Any] = {}
    for key, value in (params or {}).items():
        if value is None:
            continue
        if isinstance(value, dict):
            out[key] = json.dumps(value, ensure_ascii=False)
        else:
            out[key] = value
    return out


def _prepare_request(spec: Spec, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """把入参拆成 (path, query params)；payload 字典展开为 query 字段。"""
    path = spec.path
    path_fields = re.findall(r"{(\w+)}", spec.path) if "{" in spec.path else []
    if path_fields:
        path = path.format(**{k: quote(str(args.get(k, "")), safe="") for k in path_fields})

    params: dict[str, Any] = {}
    for p in spec.params:
        if p.name in path_fields:
            continue  # 路径参数不进 query
        value = args.get(p.name)
        if value is None:
            continue
        if p.name == "payload" and isinstance(value, dict):
            params.update(value)
        else:
            params[p.name] = value
    return path, params


def downloads_dir() -> Path:
    """下载落地白名单目录：<tmp>/vshell_mcp_downloads/。"""
    path = Path(tempfile.gettempdir()) / DOWNLOADS_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


class VshellClient:
    def __init__(self, config: VshellConfig):
        self.config = config
        self._token: str | None = None
        self._login_lock = asyncio.Lock()
        self._http: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------ #
    # 基础
    # ------------------------------------------------------------------ #
    def _http_client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(follow_redirects=True)
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    def _origin(self) -> str:
        base = self.config.base_url.rstrip("/")
        if base.endswith("/api"):
            base = base[: -len("/api")]
        return base

    def _url(self, path: str) -> str:
        return self._origin() + path

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.config.basic_auth:
            raw = f"{self.config.username}:{self.config.password}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        return headers

    # ------------------------------------------------------------------ #
    # 发送层
    # ------------------------------------------------------------------ #
    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        timeout: float = 30.0,
        token: str | None = None,
        token_in_query: bool = False,
        files: dict[str, Any] | None = None,
        data: Any = None,
    ) -> httpx.Response:
        headers = self._auth_headers()
        query = _clean_params(params)
        if token:
            if token_in_query:
                query["token"] = token
            else:
                headers["Token"] = token
        try:
            return await self._http_client().request(
                method,
                self._url(path),
                params=query or None,
                json=json_body,
                headers=headers,
                timeout=timeout,
                files=files,
                data=data,
            )
        except httpx.TimeoutException as exc:
            raise VshellError(f"超时 ({timeout:g}s)：可重试或缩小范围 ({method} {path})") from exc
        except httpx.ConnectError as exc:
            raise VshellError(f"vshell 不可达: {exc} ({method} {path})") from exc
        except httpx.HTTPError as exc:
            raise VshellError(f"HTTP 请求失败: {exc} ({method} {path})") from exc

    @staticmethod
    def _parse_response(resp: httpx.Response, method: str, path: str) -> dict[str, Any]:
        if resp.status_code == 401:
            raise VshellError(
                f"HTTP 401 认证失败：请检查 web_username / web_password / web_basic_auth ({method} {path})"
            )
        if resp.status_code >= 400:
            raise VshellError(f"HTTP {resp.status_code}: {resp.text[:300]} ({method} {path})")
        try:
            data = resp.json()
        except ValueError as exc:
            raise VshellError(f"非 JSON 响应 (HTTP {resp.status_code}): {resp.text[:200]} ({method} {path})") from exc
        if not isinstance(data, dict):
            raise VshellError(f"响应不是 JSON 对象 (HTTP {resp.status_code}) ({method} {path})")
        return data

    @staticmethod
    def _unwrap(data: dict[str, Any], method: str, path: str) -> Any:
        code = _as_int(data.get("code"), -1)
        if code == 0:
            return data.get("result")
        message = data.get("message") or data.get("msg") or ""
        raise VshellAPIError(code, str(message), f"{method} {path}")

    # ------------------------------------------------------------------ #
    # 登录 / token
    # ------------------------------------------------------------------ #
    async def _login_locked(self, username: str | None = None, password: str | None = None) -> Any:
        user = self.config.username if username is None else username
        pwd = self.config.password if password is None else password
        resp = await self._send("POST", "/api/login", json_body={"username": user, "password": pwd})
        data = self._parse_response(resp, "POST", "/api/login")
        code = _as_int(data.get("code"), -1)
        if code != 0:
            raise VshellAPIError(code, str(data.get("message") or "登录失败"), "POST /api/login")
        token = _extract_token(data.get("result"))
        if not token:
            raise VshellError("登录响应里找不到 token（result 形状未知） (POST /api/login)")
        self._token = token
        return data.get("result")

    async def login(self, username: str | None = None, password: str | None = None) -> Any:
        async with self._login_lock:
            return await self._login_locked(username, password)

    async def ensure_token(self) -> str:
        if self._token:
            return self._token
        async with self._login_lock:
            if self._token:
                return self._token
            await self._login_locked()
        return self._token or ""

    async def relogin(self) -> None:
        """token 过期（code=401）后自动重登一次。"""
        async with self._login_lock:
            self._token = None
            await self._login_locked()

    async def logout(self) -> Any:
        token = self._token
        self._token = None
        if not token:
            return None
        resp = await self._send("GET", "/api/logout", token=token)
        data = self._parse_response(resp, "GET", "/api/logout")
        if _as_int(data.get("code"), -1) == 401:
            return None
        return self._unwrap(data, "GET", "/api/logout")

    # ------------------------------------------------------------------ #
    # 主调用入口
    # ------------------------------------------------------------------ #
    async def api_call(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
        *,
        token_in_query: bool = False,
    ) -> Any:
        token = await self.ensure_token()
        if method.upper() == "GET":
            query, body = params, None
        else:
            query, body = None, {k: v for k, v in (params or {}).items() if v is not None}
        resp = await self._send(
            method, path, params=query, json_body=body, timeout=timeout, token=token, token_in_query=token_in_query
        )
        data = self._parse_response(resp, method, path)
        if _as_int(data.get("code"), -1) == 401:
            await self.relogin()
            resp = await self._send(
                method, path, params=query, json_body=body, timeout=timeout, token=self._token, token_in_query=token_in_query
            )
            data = self._parse_response(resp, method, path)
        return self._unwrap(data, method, path)

    async def call_spec(self, spec: Spec, args: dict[str, Any]) -> Any:
        """按 Spec 执行一次工具调用，返回 result（或下载/上传等结构化结果）。"""
        if spec.name == "vshell_login":
            return await self.login(args.get("username"), args.get("password"))
        if spec.name == "vshell_logout":
            return await self.logout()
        if spec.kind == "ws":
            return await self._ws_result(spec, args)
        if spec.kind == "download":
            return await self._download(spec, args)
        if spec.kind == "upload":
            return await self._upload(spec, args)

        path, params = _prepare_request(spec, args)
        return await self.api_call(spec.method, path, params, spec.timeout, token_in_query=spec.token_in_query)

    # ------------------------------------------------------------------ #
    # WebSocket URL
    # ------------------------------------------------------------------ #
    def _ws_url(self, path: str, params: dict[str, Any]) -> str:
        origin = self._origin()
        if origin.startswith("https://"):
            origin = "wss://" + origin[len("https://"):]
        elif origin.startswith("http://"):
            origin = "ws://" + origin[len("http://"):]
        return f"{origin}{path}?{urlencode(params, doseq=True)}"

    async def _ws_result(self, spec: Spec, args: dict[str, Any]) -> dict[str, Any]:
        token = await self.ensure_token()
        params = {k: v for k, v in args.items() if v is not None}
        params["token"] = token
        return {"url": self._ws_url(spec.path, params)}

    # ------------------------------------------------------------------ #
    # 下载（GET，token 走 query）
    # ------------------------------------------------------------------ #
    async def _download(self, spec: Spec, args: dict[str, Any]) -> dict[str, Any]:
        params = {k: v for k, v in args.items() if v is not None}
        resp: httpx.Response | None = None
        for attempt in (0, 1):
            token = await self.ensure_token()
            resp = await self._send(
                spec.method, spec.path, params=params, timeout=spec.timeout,
                token=token, token_in_query=True,
            )
            ctype = (resp.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                try:
                    data = resp.json()
                except ValueError:
                    break
                if isinstance(data, dict) and "code" in data:
                    code = _as_int(data.get("code"), -1)
                    if code == 401 and attempt == 0:
                        await self.relogin()
                        continue
                    if code != 0:
                        raise VshellAPIError(code, str(data.get("message") or ""), f"{spec.method} {spec.path}")
            break
        if resp is None:
            raise VshellError(f"下载失败 ({spec.method} {spec.path})")

        name = self._download_filename(resp, spec, args)
        target_dir = downloads_dir()
        dest = (target_dir / name).resolve()
        if dest.parent != target_dir.resolve():
            raise VshellError(f"非法下载文件名: {name}")
        dest.write_bytes(resp.content)
        return {
            "path": str(dest),
            "filename": dest.name,
            "size": len(resp.content),
            "sha256": hashlib.sha256(resp.content).hexdigest(),
            "content_type": resp.headers.get("content-type", ""),
        }

    @staticmethod
    def _download_filename(resp: httpx.Response, spec: Spec, args: dict[str, Any]) -> str:
        cd = resp.headers.get("content-disposition") or ""
        m = re.search(r"filename\*?=(?:UTF-8''|utf-8'')?\"?([^\";\r\n]+)\"?", cd)
        name = unquote(m.group(1).strip()) if m else ""
        if not name:
            suffix = "".join(f"_{args[k]}" for k in ("arch", "id") if args.get(k) is not None)
            name = f"{spec.name}{suffix}_{time.time_ns()}.bin"
        name = Path(name).name
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "download.bin"
        return name

    # ------------------------------------------------------------------ #
    # 上传（multipart）
    # ------------------------------------------------------------------ #
    async def _upload(self, spec: Spec, args: dict[str, Any]) -> Any:
        file_path = args.get("file_path")
        if not file_path:
            raise VshellError("file_path 必填")
        source = Path(str(file_path)).expanduser()
        if not source.is_file():
            raise VshellError(f"文件不存在: {source}")
        field_name = args.get("field_name") or "file"
        extra = args.get("payload") or {}

        for attempt in (0, 1):
            token = await self.ensure_token()
            with source.open("rb") as fh:
                resp = await self._send(
                    spec.method, spec.path, params=extra or None, data=extra or None, timeout=spec.timeout,
                    token=token, files={field_name: (source.name, fh)},
                )
            data = self._parse_response(resp, spec.method, spec.path)
            if _as_int(data.get("code"), -1) == 401 and attempt == 0:
                await self.relogin()
                continue
            return self._unwrap(data, spec.method, spec.path)

    # ------------------------------------------------------------------ #
    # 终端 WebSocket：在主机上执行单条命令（/api/terminal/ws）
    # ------------------------------------------------------------------ #
    _ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\x1b[>=]|\x1b[()][0-9A-Z]")

    @classmethod
    def _strip_ansi(cls, text: str) -> str:
        return cls._ANSI_ESCAPE.sub("", text)

    @classmethod
    def _has_prompt_suffix(cls, buf: str) -> bool:
        return cls._strip_ansi(buf).rstrip(" \t\r\n").endswith(("$", "#", ">"))

    async def _ws_recv_until(self, ws, predicate, wait: float) -> tuple[str, bool]:
        """在整段 wait 的绝对 deadline 内读消息，直到 predicate 成立或超时。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        buf = ""
        while True:
            left = deadline - loop.time()
            if left <= 0:
                return buf, False
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=left)
            except (asyncio.TimeoutError, TimeoutError):
                return buf, False
            except Exception:
                return buf, False
            buf += msg.decode("utf-8", "replace") if isinstance(msg, (bytes, bytearray)) else str(msg)
            if predicate(buf):
                return buf, True

    async def _terminal_exec_once(self, ws, command: str, workdir: str, timeout: float) -> str:
        """等 prompt → 关回显固定 PS1 → echo MCPB_/MCPD_ 夹出命令输出。"""
        buf, ok = await self._ws_recv_until(ws, self._has_prompt_suffix, 10.0)
        if not ok:
            raise VshellError("terminal: shell prompt not detected on connect")

        await ws.send("stty -echo 2>/dev/null; PS1='> '; clear\r")
        pbuf, _ = await self._ws_recv_until(ws, self._has_prompt_suffix, 5.0)
        clean = self._strip_ansi(pbuf).rstrip()
        last = clean.splitlines()[-1].strip() if clean else ""
        # POSIX shell 改 PS1 后 prompt 会变成 "> "；Windows cmd 还是 "C:\...>"
        posix = last == ">" or last.endswith(("$", "#"))

        begin = "MCPB_" + secrets.token_hex(4)
        end = "MCPD_" + secrets.token_hex(4)
        if posix:
            sent = (
                f"echo {begin}; cd {workdir} 2>/dev/null; {command}; echo {end}"
                if workdir
                else f"echo {begin}; {command}; echo {end}"
            )
        else:
            sent = (
                f"cd /d {workdir} & echo {begin} & {command} & echo {end}"
                if workdir
                else f"echo {begin} & {command} & echo {end}"
            )
        await ws.send(sent + "\r")
        # 非 POSIX（Windows cmd）回显整条命令行，end 会先出现一次在回显行里；等第 2 次出现再收结果
        need = 1 if posix else 2
        buf, _ = await self._ws_recv_until(ws, lambda b: b.count(end) >= need, timeout)

        # Windows cmd 回显整条命令行（含 begin/end），取最后一个 begin 之后的 end
        bi = buf.rfind(begin)
        ei = buf.find(end, bi) if bi >= 0 else buf.find(end)
        if bi >= 0 and ei > bi:
            result = buf[bi + len(begin) : ei]
        elif ei >= 0:
            result = buf[:ei]
        else:
            result = buf
        result = self._strip_ansi(result)
        if not posix and sent in result:
            result = result[result.index(sent) + len(sent) :]
        return result.strip("\r\n\x00 ").strip()

    async def exec_command(self, host_id: int, command: str, workdir: str = "", timeout: float = 60.0) -> str:
        """通过 /api/terminal/ws 在主机上执行一条命令，返回纯输出（最多尝试 3 次）。"""
        try:
            import websockets
        except ImportError as exc:  # pragma: no cover
            raise VshellError("缺少 websockets 依赖：pip install websockets") from exc

        if timeout <= 0:
            timeout = 60.0
        token = await self.ensure_token()
        url = self._ws_url("/api/terminal/ws", {"id": host_id, "token": token})
        last_err: Exception | None = None
        for _ in range(3):
            try:
                ws = await asyncio.wait_for(websockets.connect(url, open_timeout=15), timeout=15)
                try:
                    return await self._terminal_exec_once(ws, command, workdir, timeout)
                finally:
                    try:
                        await ws.close()
                    except Exception:
                        pass
            except Exception as exc:
                last_err = exc
        raise VshellError(f"terminal exec failed after 3 attempts: {last_err}")
