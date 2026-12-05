# Changelog

All notable changes are documented here. This project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
