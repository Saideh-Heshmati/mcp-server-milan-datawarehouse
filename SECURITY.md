# Security Policy

## Scope

This server is designed to be **read-only**. If you find a way to make it execute a
statement that modifies data, schema, grants, or session state, that is a security
bug — please report it privately.

## Reporting

Open a private security advisory on GitHub
(https://github.com/Saideh-Heshmati/mcp-server-milan-datawarehouse/security/advisories/new)
rather than a public issue. Expect an acknowledgement within a few days.

## What this project does and does not guarantee

The SQL guard in `guard.py` is a **guard rail**, not a sandbox. It rejects statements
that are not provably read-only, but it cannot compensate for an over-privileged
database account. Real protection comes from the grants on the Snowflake role — see
the Security model section of the README.

Known, accepted limitations:

- A query that is syntactically read-only can still be expensive. Mitigations are
  `STATEMENT_TIMEOUT_IN_SECONDS`, a small warehouse, and `QUERY_TAG` for auditing.
- Identifier allowlisting is by `ALLOWED_SCHEMAS`, not by per-object grants. Use
  Snowflake grants if you need per-object control.
- The server does not redact query results. If a column contains sensitive data, do
  not expose that schema.

## Credentials

The server never logs credentials, connection strings, or private keys. Errors are
truncated to the first line of the driver message before being returned to the model.
Configuration is read from the environment only; nothing is written to disk.
