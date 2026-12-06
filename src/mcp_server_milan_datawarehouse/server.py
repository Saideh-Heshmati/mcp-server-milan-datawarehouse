"""The MCP server: five tools, all read-only, against SQL Server.

Tool docstrings are the ``description`` field and are re-sent to the model on every
request, so they are kept to one short sentence. Nothing dynamic (schema lists, dates)
belongs in them — that would invalidate prompt caching. The catalog map is the one
exception: it is stable per install, so it caches.

Latency notes, because they drive the shape of this file:

* Every tool call is a network round trip, and the model pays its own thinking time
  between calls. Fewer, better-targeted calls beat many small ones.
* ``sys.*`` lookups are cached for ``SCHEMA_CACHE_TTL`` seconds: the schema does not
  change between two questions, and re-scanning 200 tables is pure latency.
* The connection is opened once and reused; there is no per-call health check.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import catalog as catalog_mod
from . import db
from .format import rows_to_tsv
from .guard import UnsafeQuery, validate_readonly_sql

BASE_INSTRUCTIONS = (
    "Read-only SQL Server access. Start with lookup: it returns business terms, "
    "table purpose AND that table's columns, so do not call describe_table after a "
    "single hit — go straight to run_query. Use search_schema and describe_table "
    "only when lookup has no match, or when you need exact types or sample rows. "
    "Select explicit columns rather than SELECT *. For analytical questions "
    "aggregate in SQL with GROUP BY instead of pulling raw rows. Answer the whole "
    "question with one well-formed query where you can; each extra tool call costs "
    "a full model turn, which is slower than the query itself. Results are TSV with "
    "a header line; NULL is an empty cell. Long results are truncated — continue "
    "with fetch_more using the cursor_id in the final # line instead of re-running."
)

_CATALOG = catalog_mod.load()


def _instructions() -> str:
    if not _CATALOG:
        return BASE_INSTRUCTIONS
    return (
        BASE_INSTRUCTIONS
        + "\n\nTeam catalog (table — purpose). Call lookup for columns, units and "
        + "business terms:\n"
        + _CATALOG.map_text()
    )


mcp = FastMCP("mcp-server-milan-datawarehouse", instructions=_instructions())

_IDENT = r"[A-Za-z0-9_$#@]+"
_TABLE_RE = re.compile(rf"^{_IDENT}(\.{_IDENT}){{0,2}}$")
_COLUMNS_PER_TABLE = 6

_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}


def _cache_ttl() -> int:
    try:
        return max(0, int(os.environ.get("SCHEMA_CACHE_TTL", "300")))
    except ValueError:
        return 300


def _memo(key: tuple[Any, ...], produce: Any) -> Any:
    ttl = _cache_ttl()
    if ttl == 0:
        return produce()
    now = time.time()
    hit = _cache.get(key)
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    value = produce()
    _cache[key] = (now, value)
    return value


def _reset_cache() -> None:
    _cache.clear()


def _execute(sql: str, params: Any = None, limit: int | None = None) -> tuple[list[str], list]:
    """Run one statement, reconnecting once if the socket died.

    A timeout is not retried: reconnecting would only repeat the same slow work.
    """
    last: BaseException | None = None
    for attempt in range(2):
        try:
            conn = db.connection()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                columns = [desc[0] for desc in (cur.description or [])]
                rows = cur.fetchall() if limit is None else cur.fetchmany(limit)
            return columns, rows
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt == 0 and db.is_connection_error(exc):
                db.close()
                continue
            raise
    raise last  # pragma: no cover - the loop either returns or raises


def _hard_cap() -> int:
    try:
        return max(1, int(os.environ.get("MAX_ROWS_HARD_CAP", "500")))
    except ValueError:
        return 500


def _clamp(max_rows: Any) -> int:
    try:
        value = int(max_rows)
    except (TypeError, ValueError):
        value = 100
    return max(1, min(value, _hard_cap()))


def _error(exc: BaseException) -> str:
    text = str(exc).strip()
    message = text.splitlines()[0] if text else exc.__class__.__name__
    if len(message) > 300:
        message = message[:300] + "…"
    return f"error: {exc.__class__.__name__}: {message}"


def _resolve_table(table: str) -> str:
    """Return an ``OBJECT_ID``-style name: ``schema.table`` or ``db.schema.table``."""
    name = (table or "").strip().strip("[]")
    if not _TABLE_RE.match(name):
        raise ValueError(f"invalid table name {table!r}; use schema.table")
    parts = [part.strip("[]") for part in name.split(".")]
    if len(parts) == 3:
        return f"{parts[0]}.{parts[1]}.{parts[2]}"
    if len(parts) == 2:
        return f"{parts[0]}.{parts[1]}"
    return f"{db.default_schema()}.{parts[0]}"


@mcp.tool()
def lookup(term: str, limit: int = 5) -> str:
    """Business terms, tables and columns from the team catalog. Includes columns."""
    if not _CATALOG:
        return "no catalog configured; set CATALOG_PATH or run scripts/build_catalog.py"
    try:
        cap = max(1, min(int(limit or 5), 20))
    except (TypeError, ValueError):
        cap = 5
    return _CATALOG.lookup(term, limit=cap)


@mcp.tool()
def search_schema(query: str, limit: int = 15) -> str:
    """Search table and column names in allowed databases. One line per match."""
    term = (query or "").strip()
    if not term:
        return "error: query is required"
    databases = db.allowed_databases()
    if not databases:
        return "error: set MSSQL_ALLOWED_DATABASES (e.g. Datawarehouse)"
    try:
        cap = max(1, min(int(limit or 15), 50))
    except (TypeError, ValueError):
        cap = 15

    key = ("search_schema", term.lower(), tuple(databases), cap)

    def produce() -> str:
        needle = f"%{term}%"
        found: dict[str, list[str]] = {}
        for database in databases:
            remaining = cap - len(found)
            if remaining <= 0:
                break
            prefix = db.quote(database)
            _, rows = _execute(
                f"""
                SELECT s.name, o.name, c.name, t.name
                FROM {prefix}.sys.columns AS c
                JOIN {prefix}.sys.objects AS o ON c.object_id = o.object_id
                JOIN {prefix}.sys.schemas AS s ON o.schema_id = s.schema_id
                JOIN {prefix}.sys.types AS t ON c.user_type_id = t.user_type_id
                WHERE o.type IN ('U', 'V')
                  AND (o.name LIKE %s OR c.name LIKE %s)
                ORDER BY s.name, o.name, c.column_id
                """,
                (needle, needle),
            )
            for schema_name, table_name, column_name, type_name in rows:
                table_key = f"{database}.{schema_name}.{table_name}"
                if table_key not in found:
                    if len(found) >= cap:
                        break
                    found[table_key] = []
                if len(found[table_key]) < _COLUMNS_PER_TABLE:
                    found[table_key].append(f"{column_name} {type_name}".lower())

        if not found:
            return f"no match for {term!r} in {len(databases)} database(s); try a shorter term"
        lines = [f"{k}\t{', '.join(cols)}" for k, cols in found.items()]
        if len(found) >= cap:
            lines.append(f"# showing {cap} tables; narrow the term or raise limit")
        return "\n".join(lines)

    try:
        return _memo(key, produce)
    except Exception as exc:  # noqa: BLE001 - surfaced to the model as text
        return _error(exc)


@mcp.tool()
def describe_table(table: str, sample_rows: int = 0) -> str:
    """Columns of one table as TSV, with the catalog's note, unit and values."""
    try:
        object_name = _resolve_table(table)
        _, rows = _memo(
            ("describe", object_name.lower()),
            lambda: _execute(
                """
                SELECT c.name, t.name, c.is_nullable,
                       CAST(ep.value AS NVARCHAR(4000))
                FROM sys.columns AS c
                JOIN sys.types AS t ON c.user_type_id = t.user_type_id
                LEFT JOIN sys.extended_properties AS ep
                       ON ep.major_id = c.object_id
                      AND ep.minor_id = c.column_id
                      AND ep.name = 'MS_Description'
                WHERE c.object_id = OBJECT_ID(%s)
                ORDER BY c.column_id
                """,
                (object_name,),
            ),
        )
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    if not rows:
        return f"error: {object_name} not found, or the login cannot see it"

    schema_part, _, table_part = object_name.rpartition(".")
    doc = _CATALOG.table(f"{schema_part}.{table_part}") or _CATALOG.table(table_part)
    head: list[str] = []
    if doc is not None:
        if doc.purpose:
            head.append(f"# {doc.purpose}")
        if doc.grain:
            head.append(f"# grain: {doc.grain}")
        if doc.notes:
            head.append(f"# {doc.notes}")

    enriched: list[tuple[Any, ...]] = []
    for col_name, type_name, nullable, comment in rows:
        entry = doc.column(str(col_name)) if doc else None
        note = entry.render() if entry else (comment or "")
        enriched.append((col_name, type_name, nullable, note))

    out = rows_to_tsv(["column", "type", "nullable", "note"], enriched)
    if head:
        out = "\n".join(head) + "\n" + out
    if doc is not None and doc.examples:
        out += "\n\n# examples\n" + "\n".join(doc.examples)

    try:
        samples = max(0, min(int(sample_rows or 0), 5))
    except (TypeError, ValueError):
        samples = 0
    if samples:
        try:
            columns, sample = _execute(
                f"SELECT TOP {samples} * FROM {object_name}", limit=samples
            )
            out += "\n\n# sample\n" + rows_to_tsv(columns, sample)
        except Exception as exc:  # noqa: BLE001
            out += "\n\n" + _error(exc)
    return out


@mcp.tool()
def run_query(sql: str, max_rows: int = 100) -> str:
    """Run one read-only SELECT/WITH query. Returns TSV: header then rows."""
    try:
        safe_sql = validate_readonly_sql(sql)
    except UnsafeQuery as exc:
        return f"error: {exc}"

    limit = _clamp(max_rows)
    try:
        columns, rows = _execute(safe_sql, limit=limit + 1)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    note = None
    if len(rows) > limit:
        rows = rows[:limit]
        query_id = db.remember_query(safe_sql)
        note = f'# truncated at {limit} rows; fetch_more(cursor_id="{query_id}")'
    return rows_to_tsv(columns, rows, note=note)


@mcp.tool()
def fetch_more(cursor_id: str, offset: int = 0, max_rows: int = 100) -> str:
    """Continue a truncated result using its cursor_id."""
    stored = db.recall_query((cursor_id or "").strip())
    if stored is None:
        return "error: unknown or expired cursor_id; re-run the query"
    try:
        start = max(0, int(offset or 0))
    except (TypeError, ValueError):
        start = 0
    limit = _clamp(max_rows)

    # SQL Server forbids ORDER BY inside a derived table, so the query cannot be
    # wrapped for paging. It is re-executed and the first `start` rows are skipped.
    try:
        columns, rows = _execute(stored, limit=start + limit + 1)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    rows = rows[start:]
    note = None
    if len(rows) > limit:
        rows = rows[:limit]
        note = (
            f"# truncated at {limit} rows; "
            f'fetch_more(cursor_id="{cursor_id}", offset={start + limit})'
        )
    return rows_to_tsv(columns, rows, note=note)


def main() -> None:
    transport = (os.environ.get("MCP_TRANSPORT") or "stdio").strip().lower()
    if transport in {"http", "streamable-http", "streamable_http"}:
        mcp.settings.host = os.environ.get("MCP_HOST", "127.0.0.1")
        mcp.settings.port = int(os.environ.get("MCP_PORT", "8000"))
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
