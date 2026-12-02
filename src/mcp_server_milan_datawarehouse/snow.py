"""Connection handling and per-session setup.

The connector import is lazy so that ``tools/list`` works — and the token budget
can be measured — without a Snowflake driver or credentials present.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

QUERY_ID_TTL_SECONDS = 3600
_QUERY_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")

_query_ids: dict[str, float] = {}
_conn: Any = None


class ConfigError(RuntimeError):
    """Raised when required configuration is missing."""


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def app_name() -> str:
    return _env("SNOWFLAKE_APP_NAME", "mcp-server-milan-datawarehouse") or "mcp"


def query_tag() -> str:
    """A tag safe to embed in SQL: alphanumerics, dash, underscore, dot only."""
    safe = "".join(ch for ch in app_name() if ch.isalnum() or ch in "-_.")
    return f"mcp:{safe or 'dw'}"


def qid(name: str) -> str:
    """Quote an identifier for interpolation into SQL.

    Names are upper-cased because Snowflake folds unquoted identifiers that way.
    Objects created with quoted lower-case names are not supported.
    """
    return '"' + name.upper().replace('"', '""') + '"'


def connect_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {}

    connection_name = _env("SNOWFLAKE_CONNECTION_NAME")
    if connection_name:
        kwargs["connection_name"] = connection_name

    private_key = _env("SNOWFLAKE_PRIVATE_KEY_PATH")
    if private_key:
        kwargs["private_key_file"] = private_key
        passphrase = _env("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")
        if passphrase:
            kwargs["private_key_file_pwd"] = passphrase
    else:
        user = _env("SNOWFLAKE_USER")
        if not user:
            raise ConfigError(
                "set SNOWFLAKE_USER + SNOWFLAKE_PASSWORD, or "
                "SNOWFLAKE_PRIVATE_KEY_PATH, or SNOWFLAKE_CONNECTION_NAME"
            )
        kwargs["user"] = user
        password = _env("SNOWFLAKE_PASSWORD")
        if password:
            kwargs["password"] = password

    for env_name, key in (
        ("SNOWFLAKE_ACCOUNT", "account"),
        ("SNOWFLAKE_WAREHOUSE", "warehouse"),
        ("SNOWFLAKE_ROLE", "role"),
        ("SNOWFLAKE_DATABASE", "database"),
        ("SNOWFLAKE_SCHEMA", "schema"),
    ):
        value = _env(env_name)
        if value:
            kwargs[key] = value

    kwargs.setdefault("application", app_name())
    return kwargs


def connection() -> Any:
    """Return a live connection, opening one on first use."""
    global _conn
    if _conn is not None and not _conn.is_closed():
        return _conn

    try:
        import snowflake.connector as sf
    except ImportError as exc:  # pragma: no cover - depends on install
        raise ConfigError("snowflake-connector-python is not installed") from exc

    _conn = sf.connect(**connect_kwargs())

    timeout = int(_env("STATEMENT_TIMEOUT", "60") or "60")
    with _conn.cursor() as cur:
        cur.execute(f"ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = {timeout}")
        cur.execute(f"ALTER SESSION SET QUERY_TAG = '{query_tag()}'")
    return _conn


def close() -> None:
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        finally:
            _conn = None


def allowed_schemas() -> list[tuple[str, str]]:
    """Parse ``ALLOWED_SCHEMAS`` into (database, schema) pairs."""
    pairs: list[tuple[str, str]] = []
    raw = _env("ALLOWED_SCHEMAS", "") or ""
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        bits = [b.strip() for b in part.split(".") if b.strip()]
        if len(bits) == 2:
            pairs.append((bits[0], bits[1]))
        elif len(bits) == 1:
            database = _env("SNOWFLAKE_DATABASE")
            if database:
                pairs.append((database, bits[0]))

    if not pairs:
        database = _env("SNOWFLAKE_DATABASE")
        schema = _env("SNOWFLAKE_SCHEMA")
        if database and schema:
            pairs.append((database, schema))
    return pairs


def remember_query(query_id: str) -> None:
    if not _QUERY_ID_RE.match(query_id):
        return
    now = time.time()
    for key in [k for k, ts in _query_ids.items() if now - ts > QUERY_ID_TTL_SECONDS]:
        _query_ids.pop(key, None)
    _query_ids[query_id] = now


def is_known_query(query_id: str) -> bool:
    if not _QUERY_ID_RE.match(query_id):
        return False
    started = _query_ids.get(query_id)
    return started is not None and time.time() - started <= QUERY_ID_TTL_SECONDS


def reset_for_tests() -> None:
    global _conn
    _conn = None
    _query_ids.clear()
