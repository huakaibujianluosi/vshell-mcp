"""SQLite 只读访问：白名单 4 表（clients/listeners/tunnels/hosts）+ 敏感列掩码。

只允许 SELECT；连接串 mode=ro + PRAGMA query_only=ON，绝不写库。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

MASK = "******"

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "clients": (
        "Id", "IsConnect", "VerifyKey", "Tp", "Addr", "Remark", "Status", "LocalIP",
        "UserName", "HostName", "Location", "OsName", "ProcessName", "PingCheckTime",
        "RateLimit", "InletFlow", "ExportFlow", "FlowLimit", "NoStore", "NoDisplay",
        "MaxConn", "NowConn",
    ),
    "listeners": (
        "Id", "Status", "ListenAddr", "ConnectAddr", "Remark", "Mode", "Vkey",
        "EncryptSalt", "DisconnectTimeout", "PingInterval", "DNSDomain", "PublicDNS",
        "MaxDNSsize", "OssUrl", "NoStore",
    ),
    "tunnels": (
        "Id", "Port", "ServerIp", "Mode", "Status", "RunStatus", "ClientId", "Ports",
        "InletFlow", "ExportFlow", "FlowLimit", "Username", "Password", "Remark",
        "TargetAddr", "NoStore", "LocalPath", "StripPre", "HealthCheckTimeout",
        "HealthMaxFail", "HealthCheckInterval", "HealthNextTime", "HttpHealthUrl",
        "HealthCheckType", "HealthCheckTarget",
    ),
    "hosts": (
        "Id", "Host", "HeaderChange", "HostChange", "Location", "Remark", "Scheme",
        "CertFilePath", "KeyFilePath", "NoStore", "IsClose", "InletFlow", "ExportFlow",
        "FlowLimit", "ClientId", "TargetStr", "HealthCheckTimeout", "HealthMaxFail",
        "HealthCheckInterval", "HealthNextTime", "HttpHealthUrl", "HealthCheckType",
        "HealthCheckTarget",
    ),
}

SENSITIVE_COLUMNS: dict[str, frozenset[str]] = {
    "clients": frozenset({"VerifyKey"}),
    "listeners": frozenset({"Vkey", "EncryptSalt"}),
    "tunnels": frozenset({"Password"}),
    "hosts": frozenset(),
}

TABLES = tuple(TABLE_COLUMNS)


class VshellDbError(Exception):
    """SQLite 只读访问错误。"""


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path).expanduser().resolve()
    if not db_path.is_file():
        raise VshellDbError(f"数据库不存在: {db_path}")
    # Path.as_uri() → file:///D:/...，SQLite 支持 file URI
    uri = db_path.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA busy_timeout=2000")
    conn.row_factory = sqlite3.Row
    return conn


def mask_row(table: str, row: dict[str, Any], reveal: bool = False) -> dict[str, Any]:
    if reveal:
        return row
    masked = dict(row)
    for column in SENSITIVE_COLUMNS.get(table, frozenset()):
        if column in masked and masked[column] not in (None, ""):
            masked[column] = MASK
    return masked


def read_table(
    db_path: Path | str | None,
    table: str,
    *,
    reveal: bool = False,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """白名单表的只读分页查询（默认掩码敏感列）。"""
    if table not in TABLE_COLUMNS:
        raise VshellDbError(f"不允许的表: {table!r}（白名单: {', '.join(TABLES)}）")
    if db_path is None:
        raise VshellDbError("未配置数据库路径：请设置 VSHELL_DB_PATH 或 VSHELL_CONF_PATH")
    if limit < 0 or offset < 0:
        raise VshellDbError("limit / offset 不能为负")
    limit = min(int(limit), 5000)

    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_ro(Path(db_path))
        cur = conn.execute(
            f'SELECT * FROM "{table}" LIMIT ? OFFSET ?', (limit, offset)
        )
        rows = [dict(r) for r in cur.fetchall()]
    except sqlite3.Error as exc:
        raise VshellDbError(f"SQLite 只读查询失败: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()
    return [mask_row(table, row, reveal) for row in rows]


def count_table(db_path: Path | str | None, table: str) -> int:
    if table not in TABLE_COLUMNS:
        raise VshellDbError(f"不允许的表: {table!r}")
    if db_path is None:
        raise VshellDbError("未配置数据库路径：请设置 VSHELL_DB_PATH 或 VSHELL_CONF_PATH")
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_ro(Path(db_path))
        return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    except sqlite3.Error as exc:
        raise VshellDbError(f"SQLite 只读查询失败: {exc}") from exc
    finally:
        if conn is not None:
            conn.close()
