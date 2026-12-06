# Changelog

All notable changes are documented here. This project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0] - 2026-12-05

### Changed

- **Backend switched from MySQL to SQL Server.** The warehouse turned out to be a
  SQL Server instance on port 1434, so `pymysql` and the MySQL `information_schema`
  queries were wrong for it.
- `db.py` now uses `pymssql`; no separate ODBC driver install is needed.
- Schema discovery reads `sys.columns` / `sys.objects` / `sys.schemas` / `sys.types`,
  and picks up column descriptions from `sys.extended_properties` (`MS_Description`).
- `fetch_more` re-executes the stored query and skips rows in Python, because SQL
  Server forbids `ORDER BY` inside a derived table and so cannot be wrapped for
  paging.
- Configuration renamed: `MSSQL_HOST`, `MSSQL_PORT`, `MSSQL_USER`, `MSSQL_PASSWORD`,
  `MSSQL_DATABASE`, `MSSQL_SCHEMA`, `MSSQL_ALLOWED_DATABASES`.

### Removed

- `SET SESSION TRANSACTION READ ONLY`. SQL Server has no session-level read-only
  mode, so this claim is gone rather than silently ineffective. The documented
  boundary is now `db_datareader` plus the SQL guard.

### Added

- Guard rules for SQL Server escapes: `SELECT ... INTO`, `EXEC` / `xp_` / `sp_`,
  `WAITFOR`, `OPENROWSET`, `OPENQUERY`, `OPENDATASOURCE`, `DBCC`, `BACKUP`,
  `RESTORE`, `FOR XML`.
- Bracket-quoted identifiers (`[name]`) are masked before keyword scanning, and a
  leading `;` before `WITH` is accepted.

## [0.3.0] - 2026-12-05

### Changed

- **Backend switched from Snowflake to MySQL / MariaDB.** The warehouse is a
  self-hosted MySQL instance, so the Snowflake connector, `RESULT_SCAN` paging and
  upper-cased identifiers were all wrong for it.
- `snow.py` replaced by `db.py` (PyMySQL). Snowflake's `snowflake-connector-python`
  dependency is gone.
- `fetch_more` pages by wrapping the stored SQL in a derived table with
  `LIMIT/OFFSET`. `SHOW` / `DESCRIBE` / `EXPLAIN` are re-run and skipped instead.
- Identifiers are no longer upper-cased; MySQL is case-sensitive on Linux.
- Configuration renamed: `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`,
  `MYSQL_DATABASE`, `MYSQL_ALLOWED_DATABASES`, `MYSQL_ROLE`.
- `.env` in the working directory is now loaded on import (`python-dotenv`).

### Added

- `SET SESSION TRANSACTION READ ONLY` on every connection: server-enforced read-only,
  not just a code check.
- `MYSQL_ROLE` so the session adopts a `SELECT`-only role without creating a new user.
- Guard rules for MySQL-specific escapes: `INTO OUTFILE`, `INTO DUMPFILE`,
  `LOAD_FILE`, `SLEEP`, `BENCHMARK`, `FOR UPDATE`, `LOCK IN SHARE MODE`,
  `SELECT ... INTO @var`.

## [0.2.0] - 2026-12-05

### Added

- Team data catalog (`catalog.yaml`) loaded at startup from `CATALOG_PATH`.
- `lookup` tool: resolves a business term, table purpose or column name in a few lines.
- `describe_table` now returns the catalog's note, unit, allowed values and stored
  example query next to each column.
- Capped catalog map (≤40 tables, ≤2,000 characters) appended to server instructions;
  stable between turns so prompt caching applies.
- `scripts/build_catalog.py --init` generates a skeleton from `INFORMATION_SCHEMA`
  without overwriting hand-written descriptions.
- `scripts/build_catalog.py --check` reports table and column coverage for CI.
- `pyyaml` dependency.

### Fixed

- The sdist bundled the local `.check` virtualenv, inflating it from 15 KB to 9.6 MB.
  `[tool.hatch.build.targets.sdist]` now lists what ships.

## [0.1.1] - 2026-12-02

### Added

- Four read-only tools: `search_schema`, `describe_table`, `run_query`, `fetch_more`.
- Strict single-statement read-only SQL guard with comment stripping and literal masking.
- TSV output contract: dropped null columns, truncated cells, no echoed SQL.
- Truncated results continue through `RESULT_SCAN` instead of re-running the query.
- `ALLOWED_SCHEMAS`, `MAX_ROWS_HARD_CAP` and `STATEMENT_TIMEOUT` guard rails.
- Per-session `QUERY_TAG` and statement timeout.
- Key-pair, password, and `connections.toml` authentication.
- `stdio` and `streamable-http` transports.
- Token-budget test that fails if `tools/list` exceeds 1,200 tokens.
