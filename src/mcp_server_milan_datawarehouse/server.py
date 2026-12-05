"""The MCP server: five tools, all read-only.

Tool docstrings are the ``description`` field and are re-sent to the model on
every request, so they are kept to one short sentence. Nothing dynamic (schema
lists, dates, versions) belongs in them — that would invalidate prompt caching.
The catalog map is the one exception: it is stable per install, so it caches.
"""

from __future__ import annotations

import os
import re
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import catalog as catalog_mod
from . import snow
from .format import rows_to_tsv
from .guard import UnsafeQuery, validate_readonly_sql

BASE_INSTRUCTIONS = (
    "Read-only Snowflake access. For business terms, units, allowed values and "
    "table purpose call lookup first — the team catalog already answers most "
    "questions, so do not crawl the schema and do not guess column names. Use "
    "search_schema and describe_table only when lookup has no match. Select "
    "explicit columns rather than SELECT *. For analytical questions aggregate in "
    "SQL with GROUP BY instead of pulling raw rows. Results are TSV with a header "
    "line; NULL is an empty cell. Long results are truncated — continue with "
    "fetch_more using the cursor_id in the final # line instead of re-running."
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

_TABLE_RE = re.compile(r"^[A-Za-z0-9_$]+(\.[A-Za-z0-9_$]+){0,2}$")
_COLUMNS_PER_TABLE = 6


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


def _default_database() -> str | None:
    return os.environ.get("SNOWFLAKE_DATABASE") or None


def _resolve_table(table: str) -> tuple[str, str, str]:
    name = (table or "").strip().strip('"')
    if not _TABLE_RE.match(name):
        raise ValueError(f"invalid table name {table!r}; use DB.SCHEMA.TABLE")
    parts = [part.strip('"') for part in name.split(".")]
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2:
        database = _default_database()
        if not database:
            raise ValueError("set SNOWFLAKE_DATABASE or pass DB.SCHEMA.TABLE")
        return database, parts[0], parts[1]
    pairs = snow.allowed_schemas()
    if not pairs:
        raise ValueError("set ALLOWED_SCHEMAS or pass DB.SCHEMA.TABLE")
    database, schema = pairs[0]
    return database, schema, parts[0]


@mcp.tool()
def lookup(term: str, limit: int = 5) -> str:
    """Find a business term, table or column in the team catalog."""
    if not _CATALOG:
        return "no catalog configured; set CATALOG_PATH or run scripts/build_catalog.py"
    try:
        cap = max(1, min(int(limit or 5), 20))
    except (TypeError, ValueError):
        cap = 5
    return _CATALOG.lookup(term, limit=cap)


@mcp.tool()
def search_schema(query: str, limit: int = 15) -> str:
    """Search table and column names in allowed schemas. One line per match."""
    term = (query or "").strip()
    if not term:
        return "error: query is required"
    pairs = snow.allowed_schemas()
    if not pairs:
        return "error: set ALLOWED_SCHEMAS (e.g. ANALYTICS.PUBLIC,ANALYTICS.MARTS)"
    try:
        cap = max(1, min(int(limit or 15), 50))
    except (TypeError, ValueError):
        cap = 15

    needle = f"%{term.upper()}%"
    found: dict[str, list[str]] = {}
    try:
        conn = snow.connection()
        with conn.cursor() as cur:
            for database, schema in pairs:
                remaining = cap - len(found)
                if remaining <= 0:
                    break
                cur.execute(
                    f"""
                    SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE
                    FROM {snow.qid(database)}.INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = %(schema)s
                      AND (UPPER(TABLE_NAME) LIKE %(needle)s
                           OR UPPER(COLUMN_NAME) LIKE %(needle)s)
                    ORDER BY TABLE_NAME, ORDINAL_POSITION
                    LIMIT %(limit)s
                    """,
                    {
                        "schema": schema.upper(),
                        "needle": needle,
                        "limit": remaining * _COLUMNS_PER_TABLE,
                    },
                )
                for table_name, column_name, data_type in cur.fetchall():
                    key = f"{database}.{schema}.{table_name}"
                    if key not in found:
                        if len(found) >= cap:
                            break
                        found[key] = []
                    if len(found[key]) < _COLUMNS_PER_TABLE:
                        found[key].append(f"{column_name} {data_type}".lower())
    except Exception as exc:  # noqa: BLE001 - surfaced to the model as text
        return _error(exc)

    if not found:
        return f"no match for {term!r} in {len(pairs)} schema(s); try a shorter term"
    lines = [f"{key}\t{', '.join(cols)}" for key, cols in found.items()]
    if len(found) >= cap:
        lines.append(f"# showing {cap} tables; narrow the term or raise limit")
    return "\n".join(lines)


@mcp.tool()
def describe_table(table: str, sample_rows: int = 0) -> str:
    """Columns of one table as TSV, with the catalog's note, unit and values."""
    try:
        database, schema, name = _resolve_table(table)
        conn = snow.connection()
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COMMENT
                FROM {snow.qid(database)}.INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %(schema)s AND TABLE_NAME = %(table)s
                ORDER BY ORDINAL_POSITION
                """,
                {"schema": schema.upper(), "table": name.upper()},
            )
            rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    if not rows:
        return f"error: {database}.{schema}.{name} not found or not in an allowed schema"

    doc = _CATALOG.table(f"{database}.{schema}.{name}")
    head: list[str] = []
    if doc is not None:
        if doc.purpose:
            head.append(f"# {doc.purpose}")
        if doc.grain:
            head.append(f"# grain: {doc.grain}")
        if doc.notes:
            head.append(f"# {doc.notes}")

    enriched: list[tuple[Any, ...]] = []
    for col_name, data_type, nullable, comment in rows:
        entry = doc.columns.get(str(col_name).upper()) if doc else None
        note = entry.render() if entry else (comment or "")
        enriched.append((col_name, data_type, nullable, note))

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
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT * FROM {snow.qid(database)}.{snow.qid(schema)}."
                    f"{snow.qid(name)} LIMIT {samples}"
                )
                columns = [desc[0] for desc in (cur.description or [])]
                sample = cur.fetchmany(samples)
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
        conn = snow.connection()
        with conn.cursor() as cur:
            cur.execute(safe_sql)
            columns = [desc[0] for desc in (cur.description or [])]
            rows = cur.fetchmany(limit + 1)
            query_id = getattr(cur, "sfqid", None)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    note = None
    if len(rows) > limit:
        rows = rows[:limit]
        if query_id:
            snow.remember_query(query_id)
            note = f'# truncated at {limit} rows; fetch_more(cursor_id="{query_id}")'
        else:
            note = f"# truncated at {limit} rows; narrow the query or aggregate in SQL"
    return rows_to_tsv(columns, rows, note=note)


@mcp.tool()
def fetch_more(cursor_id: str, offset: int = 0, max_rows: int = 100) -> str:
    """Continue a truncated result using its cursor_id."""
    query_id = (cursor_id or "").strip()
    if not snow.is_known_query(query_id):
        return "error: unknown or expired cursor_id; re-run the query"
    try:
        start = max(0, int(offset or 0))
    except (TypeError, ValueError):
        start = 0
    limit = _clamp(max_rows)

    try:
        conn = snow.connection()
        with conn.cursor() as cur:
            # query_id was validated by is_known_query() against a strict regex,
            # so interpolating it is safe; RESULT_SCAN does not accept a bind.
            cur.execute(
                f"SELECT * FROM TABLE(RESULT_SCAN('{query_id}')) "
                f"LIMIT {limit + 1} OFFSET {start}"
            )
            columns = [desc[0] for desc in (cur.description or [])]
            rows = cur.fetchmany(limit + 1)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    note = None
    if len(rows) > limit:
        rows = rows[:limit]
        note = (
            f'# truncated at {limit} rows; '
            f'fetch_more(cursor_id="{query_id}", offset={start + limit})'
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
