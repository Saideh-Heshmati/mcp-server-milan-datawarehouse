"""SQL Server access layer.

Unlike MySQL there is no session-level read-only switch in SQL Server, so the
enforcement story here is different and worth stating plainly:

* The **real** boundary is the database role — a login mapped to ``db_datareader``
  only. Nothing in this file can compensate for a login that can write.
* The driver query timeout (``timeout``) cancels a runaway statement.
* ``guard.py`` rejects anything that is not provably read-only before it is sent.

The connector import is lazy so ``tools/list`` works — and the token budget can be
measured — without the driver installed.
"""

from __future__ import annotations

import os
import re
import uuid
from typing import Any

QUERY_TTL_SECONDS = 3600
_ID_RE = re.compile(r"^[0-9a-f]{32}$")

_queries: dict[str, tuple[str, float]] = {}
_conn: Any = None


class ConfigError(RuntimeError):
    """Raised when required configuration is missing."""


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def _int_env(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)) or default)
    except ValueError:
        return default


def app_name() -> str:
    return _env("MCP_APP_NAME", "mcp-server-milan-datawarehouse") or "mcp"


def connect_kwargs() -> dict[str, Any]:
    host = _env("MSSQL_HOST")
    user = _env("MSSQL_USER")
    if not host:
        raise ConfigError("set MSSQL_HOST (the server address)")
    if not user:
        raise ConfigError("set MSSQL_USER and MSSQL_PASSWORD")

    kwargs: dict[str, Any] = {
        "server": host,
        "port": _int_env("MSSQL_PORT", 1433),
        "user": user,
        "charset": "UTF-8",
        "login_timeout": _int_env("MSSQL_LOGIN_TIMEOUT", 10),
        # Query timeout in seconds. This is what cancels a runaway SELECT.
        "timeout": _int_env("STATEMENT_TIMEOUT", 60),
        "appname": app_name()[:30],
    }
    password = _env("MSSQL_PASSWORD")
    if password:
        kwargs["password"] = password
    database = _env("MSSQL_DATABASE")
    if database:
        kwargs["database"] = database
    return kwargs


def connection() -> Any:
    """Return the cached connection, opening one on first use.

    There is deliberately no ``SELECT 1`` health check here. Over a wide-area link
    that is a full round trip paid on *every* tool call, and it rarely detects a
    dropped connection before the real query would have failed anyway. Callers
    retry once through :func:`is_connection_error` instead.
    """
    global _conn
    if _conn is not None:
        return _conn

    try:
        import pymssql
    except ImportError as exc:  # pragma: no cover - depends on install
        raise ConfigError("pymssql is not installed") from exc

    _conn = pymssql.connect(**connect_kwargs())
    return _conn


def is_connection_error(exc: BaseException) -> bool:
    """True when retrying on a fresh connection could plausibly succeed.

    A timeout or a bad query is *not* retried: reconnecting would only repeat the
    same slow work.
    """
    try:
        import pymssql
    except ImportError:  # pragma: no cover
        return False
    if not isinstance(exc, (pymssql.OperationalError, pymssql.InterfaceError)):
        return False
    text = str(exc).lower()
    if "timeout" in text or "timed out" in text:
        return False
    return any(
        marker in text
        for marker in (
            "connection",
            "network",
            "broken",
            "closed",
            "server is unavailable",
            "db-lib",
            "unable to connect",
        )
    )


def close() -> None:
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        finally:
            _conn = None


def allowed_databases() -> list[str]:
    raw = _env("MSSQL_ALLOWED_DATABASES", "") or ""
    names = [part.strip() for part in raw.split(",") if part.strip()]
    if not names:
        default = _env("MSSQL_DATABASE")
        if default:
            names = [default]
    return names


def default_schema() -> str:
    return _env("MSSQL_SCHEMA", "dbo") or "dbo"


def quote(name: str) -> str:
    """Quote an identifier for SQL Server, escaping brackets."""
    return "[" + name.replace("]", "]]") + "]"


def remember_query(sql: str) -> str:
    """Store a query so ``fetch_more`` can page it without the client resending it."""
    import time

    now = time.time()
    for key in [k for k, (_, ts) in _queries.items() if now - ts > QUERY_TTL_SECONDS]:
        _queries.pop(key, None)

    query_id = uuid.uuid4().hex
    _queries[query_id] = (sql, now)
    return query_id


def recall_query(query_id: str) -> str | None:
    import time

    if not _ID_RE.match(query_id or ""):
        return None
    entry = _queries.get(query_id)
    if entry is None:
        return None
    sql, ts = entry
    if time.time() - ts > QUERY_TTL_SECONDS:
        _queries.pop(query_id, None)
        return None
    return sql


def reset_for_tests() -> None:
    global _conn
    _conn = None
    _queries.clear()
