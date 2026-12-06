# Security Policy

## Scope

This server is designed to be **read-only** against SQL Server. If you find a way to
make it modify data, schema, permissions, or session state, that is a security bug —
please report it privately.

## Reporting

Open a private security advisory on GitHub
(https://github.com/Saideh-Heshmati/mcp-server-milan-datawarehouse/security/advisories/new)
rather than a public issue. Expect an acknowledgement within a few days.

## What this project does and does not guarantee

Be clear about this before you deploy it.

**There is no session-level read-only mode in SQL Server.** MySQL has
`SET SESSION TRANSACTION READ ONLY`; SQL Server does not have an equivalent. This
server therefore cannot force the connection to be read-only. What it does instead:

1. **Permissions (the real boundary).** Map the login to `db_datareader`. That role
   cannot write, cannot change schema, and cannot read other databases. Everything
   below is secondary to this.
2. **Query timeout.** `STATEMENT_TIMEOUT` sets the driver timeout so a runaway query
   is cancelled.
3. **SQL guard** (`guard.py`). Rejects statements that are not provably read-only,
   including SQL Server specific escapes such as `SELECT ... INTO`, `EXEC`, `xp_*`,
   `sp_*`, `WAITFOR`, `OPENROWSET`, `OPENQUERY`, `OPENDATASOURCE`, `DBCC`, `BACKUP`,
   `RESTORE`, `SHUTDOWN`, `KILL` and `FOR XML`.

Layers 2 and 3 are guard rails against mistakes. Layer 1 is what holds.

Known, accepted limitations:

- A query that is syntactically read-only can still be expensive. Mitigations are the
  query timeout, a read-only replica, and a dedicated low-privilege login.
- The guard is a keyword and shape check, not a parser. A novel T-SQL construct could
  in principle slip past it. This is exactly why layer 1 must be correct.
- Database allowlisting is by name, not per-object. Use SQL Server permissions if you
  need per-table control.
- The server does not redact query results. If a column contains sensitive data, point
  the server at a view that excludes it.

## Credentials

The server never logs credentials, connection strings, or passwords. Errors are
truncated to the first line of the driver message before being returned to the model.
Configuration is read from the environment, or from `.env` in the working directory,
which is gitignored.

Do not commit `.env`. If it was ever committed, or pasted into a chat, rotate the
password — removing the file from a later commit does not remove it from history.
