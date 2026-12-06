# mcp-server-milan-datawarehouse

A read-only [MCP](https://modelcontextprotocol.io) server for SQL Server. It lets an
LLM explore a data warehouse schema and run `SELECT` queries — and nothing else.

Built for two things: **safety by default** and **low token cost**. It ships with a
team data catalog so a new teammate's model does not have to crawl the schema.

---

## Why this exists

Most database MCP servers dump the whole schema into the tool descriptions. That
schema is then re-sent to the model on *every* request, whether or not a tool is
called. This one does the opposite:

| Decision | Effect |
|---|---|
| 5 tools, not 30 | **~470 tokens** of tool definitions per request, measured — not thousands |
| Schema discovered on demand | No schema in the prompt at all |
| TSV output instead of JSON | Keys are not repeated per row; typically 60–75% fewer output tokens |
| 100-row default, page with `fetch_more` | The client does not resend SQL to see more rows |
| Static tool text | The prefix stays cacheable across turns |

Run `python scripts/measure_tokens.py` to see the current cost on your build. The
budget is 1,200 tokens and `tests/test_tools.py` fails if it is exceeded.

---

## Install

```bash
uv tool install "git+ssh://git@github.com/Saideh-Heshmati/mcp-server-milan-datawarehouse.git"
```

Requires Python 3.11+. For development, `pip install -e ".[dev]"`.

---

## Configure

Copy `.env.example` to `.env` and fill it in. The server loads `.env` from the working
directory on import; real environment variables always win, so a client config can
override the file.

| Variable | Required | Purpose |
|---|---|---|
| `MSSQL_HOST` | yes | server address |
| `MSSQL_PORT` | no | default `1433` |
| `MSSQL_USER` | yes | SQL login |
| `MSSQL_PASSWORD` | no | password |
| `MSSQL_DATABASE` | recommended | default database |
| `MSSQL_SCHEMA` | no | default schema (default `dbo`) |
| `MSSQL_ALLOWED_DATABASES` | recommended | comma-separated allowlist |
| `CATALOG_PATH` | recommended | path to `catalog.yaml` |
| `MAX_ROWS_HARD_CAP` | no | ceiling for `max_rows` (default `500`) |
| `STATEMENT_TIMEOUT` | no | query timeout in seconds (default `60`) |
| `SCHEMA_CACHE_TTL` | no | seconds to cache `sys.*` lookups (default `300`, `0` disables) |
| `MCP_TRANSPORT` | no | `stdio` (default) or `streamable-http` |

### Client config (Claude Desktop / Cursor)

```json
{
  "mcpServers": {
    "milan-dw": {
      "command": "milan-dw",
      "env": {
        "MSSQL_HOST": "37.32.10.86",
        "MSSQL_PORT": "1434",
        "MSSQL_USER": "your_login",
        "MSSQL_PASSWORD": "...",
        "MSSQL_DATABASE": "Datawarehouse",
        "MSSQL_SCHEMA": "dbo",
        "MSSQL_ALLOWED_DATABASES": "Datawarehouse",
        "CATALOG_PATH": "C:\\Users\\You\\source\\repos\\mcp-server-milan-datawarehouse\\catalog.yaml"
      }
    }
  }
}
```

`CATALOG_PATH` must be absolute here: the client does not run the server from your
project directory, so a relative path silently finds nothing.

---

## Tools

| Tool | What it does |
|---|---|
| `lookup(term, limit=5)` | Finds a business term, table or column in the team catalog. |
| `search_schema(query, limit=15)` | Finds tables/columns by name. One line per table. |
| `describe_table(table, sample_rows=0)` | Columns as TSV, enriched with the catalog's notes. Optional ≤5 sample rows. |
| `run_query(sql, max_rows=100)` | Runs one read-only statement. Returns TSV. |
| `fetch_more(cursor_id, offset=0, max_rows=100)` | Pages a truncated result. |

Table names are `schema.table`, `database.schema.table`, or just `table` (which uses
`MSSQL_SCHEMA`).

### Output contract

One header line, then one row per line, tab-separated. `NULL` is an empty cell. Dates
are ISO-8601, decimals keep at most 6 places, cells over 200 characters are truncated
with `…`, columns that are entirely null are dropped, `varbinary` becomes
`<binary N bytes>`. The executed SQL is never echoed back. When a result is cut, the
last line starts with `#` and carries the `cursor_id` needed to continue.

```
order_id	city	amount
1001	Tehran	12500
1002	Karaj	8300.5
# truncated at 2 rows; fetch_more(cursor_id="9f2c...")
```

---

## The team catalog

This is the part that makes the server cheap for people who did not build it. A new
teammate's model should not have to discover a 200-table warehouse; the catalog tells
it what each table is for, what a column's unit is, which rows to exclude, and what
the business means by "revenue".

```bash
python scripts/build_catalog.py --init     # skeleton from sys.columns
$EDITOR catalog.yaml                       # fill in purpose, units, gotchas, terms
python scripts/build_catalog.py --check    # coverage report
```

`--init` never overwrites an existing file, so hand-written descriptions are safe.
`--check` prints how many tables and columns still have no description — put it in CI
and the number stays visible.

```yaml
tables:
  Datawarehouse.dbo.fact_orders:
    purpose: یک ردیف به ازای هر سفارش؛ منبع رسمی درآمد
    grain: order_id
    notes: سفارش‌های تستی با is_test = 1 را حذف کن
    columns:
      amount_irr: { description: مبلغ بدون مالیات, unit: ریال }
      status: { description: وضعیت, values: [paid, refunded, pending] }
    examples:
      - SELECT FORMAT(created_at, 'yyyy-MM') AS m, SUM(amount_irr) FROM dbo.fact_orders WHERE status = 'paid' GROUP BY FORMAT(created_at, 'yyyy-MM')
terms:
  "درآمد": { sql: dbo.fact_orders.amount_irr WHERE status = 'paid', note: بدون مالیات }
```

Three things happen once the catalog exists:

1. A capped map (one line per table, at most 40 tables and 2,000 characters) is
   appended to the server instructions. It is stable between turns, so prompt caching
   makes it nearly free after the first turn.
2. `lookup` answers a business term in a few lines instead of a schema crawl.
3. `describe_table` returns the human note, unit and allowed values next to each
   column, plus any stored example query — which the model can adapt instead of
   inventing SQL.

Keep `catalog.yaml` in a **private** repository. The server is generic; the catalog is
your schema, your business terms, and your internal gotchas. That is the file that must
not be published.

---

## Security model

Read this part carefully: **SQL Server has no session-level read-only mode.** Unlike
MySQL's `SET SESSION TRANSACTION READ ONLY`, there is no switch that makes a connection
refuse writes. So the boundary is entirely about permissions and the guard.

**Layer 1 — the login's permissions. This is the real boundary.** Map the login to a
role that can only read:

```sql
CREATE LOGIN dw_mcp WITH PASSWORD = '...';
USE Datawarehouse;
CREATE USER dw_mcp FOR LOGIN dw_mcp;
ALTER ROLE db_datareader ADD MEMBER dw_mcp;
```

`db_datareader` cannot write, cannot change schema, and cannot read other databases.
Do not use `db_owner`, `sysadmin`, or an application account that can write. If you
run this server with such an account, nothing in this repository will stop it.

**Layer 2 — the query timeout.** `STATEMENT_TIMEOUT` sets the driver query timeout, so
a runaway `SELECT` is cancelled rather than pinning the server.

**Layer 3 — the SQL guard** (`guard.py`). One statement only, comments stripped,
literals and bracket/double-quote identifiers masked before keyword scanning, and the
statement must start with `SELECT` or `WITH`. Blocked outright: `INSERT`, `UPDATE`,
`DELETE`, `MERGE`, `CREATE`, `DROP`, `ALTER`, `TRUNCATE`, `GRANT`, `DENY`, `EXEC`,
`DBCC`, `BACKUP`, `RESTORE`, `SHUTDOWN`, `KILL`, `WAITFOR`, `OPENROWSET`, `OPENQUERY`,
`OPENDATASOURCE`, `INTO` (so `SELECT ... INTO new_table` cannot create a table), plus
`xp_*` / `sp_*` names and `FOR XML`.

For the strongest posture, expose views that exclude PII rather than base tables, and
consider running against a read-only replica or an AlwaysOn secondary.

---

## Limits

- `fetch_more` re-executes the query and skips rows, because SQL Server forbids
  `ORDER BY` inside a derived table. For a large offset, add `OFFSET/FETCH` or a
  `WHERE` filter to the query yourself instead of paging deep.
- A paged result is held in the server's memory for one hour. Restarting the server
  invalidates outstanding `cursor_id`s.
- `describe_table` reads `sys.*` from the connected database; a three-part name reaches
  another database only if the login is mapped into it.
- No write path, by design. There is no plan to add one.

## Development

> Targets the MCP Python SDK **1.x**. SDK 2.x renamed `FastMCP` to `MCPServer`, so the
> dependency is pinned to `mcp[cli]>=1.9,<2`.

```bash
git clone https://github.com/Saideh-Heshmati/mcp-server-milan-datawarehouse
cd mcp-server-milan-datawarehouse
pip install -e ".[dev]"
pytest
python scripts/measure_tokens.py
```

Tests need no database — the connector is stubbed.

## License

MIT
