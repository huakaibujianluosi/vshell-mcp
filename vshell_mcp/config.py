"""配置发现：读取 <vshell_root>/conf/setting.conf，并允许环境变量覆盖。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

DEFAULT_PORT = "8082"


@dataclass(frozen=True)
class VshellConfig:
    base_url: str
    username: str
    password: str
    basic_auth: bool
    conf_path: Path | None
    db_path: Path | None
    readonly: bool = False


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def read_setting_conf(path: Path) -> dict[str, str]:
    """解析 setting.conf：形如 `key=value`，`#` 开头为注释，无 section。"""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    raw: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        raw[key.strip()] = value.strip()
    return raw


def _find_conf_path(env: Mapping[str, str]) -> Path | None:
    explicit = env.get("VSHELL_CONF_PATH")
    if explicit:
        return Path(explicit).expanduser()

    candidates: list[Path] = []
    root = env.get("VSHELL_ROOT")
    if root:
        candidates.append(Path(root).expanduser() / "conf" / "setting.conf")

    cwd = Path.cwd()
    for parent in (cwd, *cwd.parents):
        candidates.append(parent / "conf" / "setting.conf")
        candidates.append(parent / "setting.conf")

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _default_db_path(conf_path: Path | None) -> Path | None:
    """`<vshell_root>/conf/setting.conf` → `<vshell_root>/db/data.db`。"""
    if conf_path is None:
        return None
    root = conf_path.expanduser().resolve().parent.parent
    return root / "db" / "data.db"


def load_config(environ: Mapping[str, str] | None = None) -> VshellConfig:
    """按优先级：环境变量 > setting.conf > 默认值。"""
    env = os.environ if environ is None else environ
    conf_path = _find_conf_path(env)
    raw = read_setting_conf(conf_path) if conf_path is not None else {}

    port = (raw.get("web_port") or DEFAULT_PORT).strip() or DEFAULT_PORT
    scheme = "https" if _truthy(raw.get("web_open_ssl")) else "http"

    base_url = (env.get("VSHELL_BASE_URL") or f"{scheme}://127.0.0.1:{port}/api").strip().rstrip("/")
    username = env.get("VSHELL_USERNAME") or raw.get("web_username", "")
    password = env.get("VSHELL_PASSWORD") or raw.get("web_password", "")
    basic_env = env.get("VSHELL_BASIC_AUTH")
    basic_auth = _truthy(basic_env) if basic_env is not None else _truthy(raw.get("web_basic_auth"))

    db_env = env.get("VSHELL_DB_PATH")
    db_path = Path(db_env).expanduser() if db_env else _default_db_path(conf_path)

    return VshellConfig(
        base_url=base_url,
        username=username,
        password=password,
        basic_auth=basic_auth,
        conf_path=conf_path,
        db_path=db_path,
        readonly=_truthy(env.get("VSHELL_MCP_READONLY")),
    )
