# Changelog

All notable changes are documented here. This project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-02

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
