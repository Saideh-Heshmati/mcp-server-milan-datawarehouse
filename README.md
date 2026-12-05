# mcp-server-milan-datawarehouse

A read-only [MCP](https://modelcontextprotocol.io) server for Snowflake. It lets an
LLM explore your warehouse schema and run `SELECT` queries — and nothing else.

Built for two things: **safety by default** and **low token cost**.

---

## Why another Snowflake MCP server

Most database MCP servers dump the whole schema into the tool descriptions. That
schema is then re-sent to the model on *every* request, whether or not a tool is
called. This one does the opposite:

| Decision | Effect |
|---|---|
| 5 tools, not 30 | **472 tokens** of tool definitions per request, measured — not thousands |
| Schema discovered on demand (`search_schema`, `describe_table`) | No schema in the prompt at all |
| TSV output instead of JSON | Keys are not repeated per row; typically 60–75% fewer output tokens |
| 100-row default, continue via `RESULT_SCAN` | The query is not re-run to page; less compute and fewer tokens |
| Static tool text | The prefix stays cacheable across turns |

`tools/list` costs **472 tokens** on this build (5 tools, `o200k_base`). Re-run
`python scripts/measure_tokens.py` to check your own build; the budget is 1,200 and
`tests/test_tools.py` fails above it.

---

## Install

```bash
uvx mcp-server-milan-datawarehouse
```

or

```bash
pipx install mcp-server-milan-datawarehouse
```

Requires Python 3.11+.

---

## Configure

Everything comes from environment variables. Copy `.env.example` and fill it in.

| Variable | Required | Purpose |
|---|---|---|
| `SNOWFLAKE_ACCOUNT` | yes | `<org>-<account>` |
| `SNOWFLAKE_USER` | yes\* | login name of the read-only service user |
| `SNOWFLAKE_PASSWORD` | \* | password, if not using key-pair |
| `SNOWFLAKE_PRIVATE_KEY_PATH` | \* | path to `rsa_key.p8` (preferred) |
| `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE` | no | passphrase for the key |
| `SNOWFLAKE_CONNECTION_NAME` | \* | reuse an entry from `~/.snowflake/connections.toml` |
| `SNOWFLAKE_ROLE` | recommended | the read-only role |
| `SNOWFLAKE_WAREHOUSE` | recommended | warehouse to run on |
| `SNOWFLAKE_DATABASE` | recommended | default database |
| `SNOWFLAKE_SCHEMA` | no | default schema |
| `ALLOWED_SCHEMAS` | recommended | `DB.SCHEMA,DB.SCHEMA` allowlist |
| `MAX_ROWS_HARD_CAP` | no | ceiling for `max_rows` (default `500`) |
| `STATEMENT_TIMEOUT` | no | seconds, set on every session (default `60`) |
| `MCP_TRANSPORT` | no | `stdio` (default) or `streamable-http` |

\* exactly one auth method is required: key-pair, password, or connection name.

Key-pair is recommended: it survives MFA enforcement and cannot be replayed.

### Client config (Claude Desktop / Cursor)

```json
{
  "mcpServers": {
    "milan-dw": {
      "command": "uvx",
      "args": ["mcp-server-milan-datawarehouse"],
      "env": {
        "SNOWFLAKE_ACCOUNT": "myorg-myaccount",
        "SNOWFLAKE_USER": "DW_MCP_READONLY",
        "SNOWFLAKE_PRIVATE_KEY_PATH": "/Users/me/.snowflake/rsa_key.p8",
        "SNOWFLAKE_ROLE": "DW_MCP_READONLY",
        "SNOWFLAKE_WAREHOUSE": "COMPUTE_WH",
        "SNOWFLAKE_DATABASE": "ANALYTICS",
        "ALLOWED_SCHEMAS": "ANALYTICS.PUBLIC,ANALYTICS.MARTS"
      }
    }
  }
}
```

---

## Tools

| Tool | What it does |
|---|---|
| `lookup(term, limit=5)` | Finds a business term, table or column in the team catalog. |
| `search_schema(query, limit=15)` | Finds tables/columns by name or comment. One line per table. |
| `describe_table(table, sample_rows=0)` | Columns as TSV, enriched with the catalog's notes. Optional ≤5 sample rows. |
| `run_query(sql, max_rows=100)` | Runs one read-only statement. Returns TSV. |
| `fetch_more(cursor_id, offset=0, max_rows=100)` | Pages a truncated result via `RESULT_SCAN`. |

### Output contract

One header line, then one row per line, tab-separated. `NULL` is an empty cell.
Dates are ISO-8601, decimals keep at most 6 places, cells over 200 characters are
truncated with `…`, columns that are entirely null are dropped. The executed SQL is
never echoed back. When a result is cut, the last line starts with `#` and carries
the `cursor_id` needed to continue.

```
order_id	city	amount
1001	Tehran	12500
1002	Karaj	8300.5
# truncated at 2 rows; fetch_more(cursor_id="01b2c3d4-...")
```

---

## The team catalog

This is the part that makes the server cheap for people who did not build it. A new
teammate's model should not have to discover a 200-table warehouse; the catalog tells
it what each table is for, what a column's unit is, which rows to exclude, and what
the business means by "revenue".

```bash
python scripts/build_catalog.py --init     # skeleton from INFORMATION_SCHEMA
$EDITOR catalog.yaml                       # fill in purpose, units, gotchas, terms
python scripts/build_catalog.py --check    # coverage report
```

`--init` never overwrites an existing file, so hand-written descriptions are safe.
`--check` prints how many tables and columns still have no description — put it in CI
and the number stays visible.

```yaml
tables:
  ANALYTICS.PUBLIC.FCT_ORDERS:
    purpose: یک ردیف به ازای هر سفارش؛ منبع رسمی درآمد
    grain: order_id
    notes: سفارش‌های تستی با is_test = true را حذف کن
    columns:
      amount_irr: { description: مبلغ بدون مالیات, unit: ریال }
      status: { description: وضعیت, values: [paid, refunded, pending] }
    examples:
      - SELECT date_trunc('month', created_at), sum(amount_irr) FROM FCT_ORDERS WHERE status = 'paid' GROUP BY 1
terms:
  "درآمد": { sql: FCT_ORDERS.amount_irr WHERE status = 'paid', note: بدون مالیات }
```

Three things happen once the catalog exists:

1. A capped map (one line per table, at most 40 tables and 2,000 characters) is
   appended to the server instructions. It is stable between turns, so prompt caching
   makes it nearly free after the first turn.
2. `lookup` answers a business term in a few lines instead of a schema crawl.
3. `describe_table` returns the human note, unit and allowed values next to each
   column, plus any stored example query — which the model can adapt instead of
   inventing SQL.

Keep `catalog.yaml` in a **private** repository. The MCP server itself is generic;
the catalog is your schema, your business terms, and your internal gotchas. That is
the file that must not be published.

---

## Security model

Two layers, and only the second one is a real boundary.

**Layer 1 — the SQL guard** (`guard.py`). One statement only. Comments are stripped,
string literals and quoted identifiers are masked before keyword scanning, and the
statement must start with `SELECT`, `WITH`, `EXPLAIN`, `SHOW`, `DESCRIBE` or `DESC`.
Anything containing `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE`, `DROP`, `ALTER`,
`TRUNCATE`, `GRANT`, `REVOKE`, `COPY`, `PUT`, `GET`, `CALL`, `USE`, `COMMIT` and
friends is rejected. Every session also sets `STATEMENT_TIMEOUT_IN_SECONDS` and a
`QUERY_TAG` so runaway queries and their origin are visible in `QUERY_HISTORY`.

**Layer 2 — the role.** This is what actually protects your warehouse. Use a role
that cannot write:

```sql
CREATE ROLE DW_MCP_READONLY;
GRANT USAGE ON WAREHOUSE COMPUTE_WH TO ROLE DW_MCP_READONLY;
GRANT USAGE ON DATABASE ANALYTICS TO ROLE DW_MCP_READONLY;
GRANT USAGE ON SCHEMA ANALYTICS.PUBLIC TO ROLE DW_MCP_READONLY;
GRANT SELECT ON ALL TABLES IN SCHEMA ANALYTICS.PUBLIC TO ROLE DW_MCP_READONLY;
GRANT SELECT ON FUTURE TABLES IN SCHEMA ANALYTICS.PUBLIC TO ROLE DW_MCP_READONLY;
GRANT ROLE DW_MCP_READONLY TO USER DW_MCP_READONLY;
```

The guard is a guard rail for mistakes, not a sandbox. If you run this server with
an account that can write, nothing here will stop it. Do not do that.

For the strongest posture, point the server at **secure views** instead of base
tables, and never at a schema containing PII.

---

## Limits

- Only objects created with unquoted (upper-case) identifiers are found; quoted
  lower-case identifiers are not supported.
- `INFORMATION_SCHEMA` is read per database, so `ALLOWED_SCHEMAS` must list every
  database you want to search.
- `fetch_more` works within Snowflake's result-retention window (24h by default).
- No write path, by design. There is no plan to add one.

## Development

```bash
git clone https://github.com/Saideh-Heshmati/mcp-server-milan-datawarehouse
cd mcp-server-milan-datawarehouse
pip install -e ".[dev]"
pytest
python scripts/measure_tokens.py
```

Tests need no Snowflake account — the connector is stubbed.

## License

MIT
