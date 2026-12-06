"""Read-only SQL guard for SQL Server.

SQL Server has no session-level read-only mode, so this module is the only
code-level defence — the real boundary is the database role (``db_datareader``).
See SECURITY.md.

SQL Server specific hazards handled here:

* ``SELECT ... INTO new_table`` creates a table. ``INTO`` is blocked outright.
* ``WAITFOR DELAY`` parks a session; ``WAITFOR`` is blocked.
* ``OPENROWSET`` / ``OPENQUERY`` / ``OPENDATASOURCE`` reach outside the database.
* ``xp_cmdshell`` and friends run through ``EXEC``, which is blocked.
* ``DBCC``, ``BACKUP``, ``RESTORE``, ``SHUTDOWN``, ``KILL`` are all blocked.
"""

from __future__ import annotations

import re

ALLOWED_FIRST_KEYWORDS = frozenset({"SELECT", "WITH"})

FORBIDDEN_KEYWORDS = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "MERGE",
        "CREATE",
        "DROP",
        "ALTER",
        "TRUNCATE",
        "RENAME",
        "GRANT",
        "REVOKE",
        "DENY",
        "EXEC",
        "EXECUTE",
        "BACKUP",
        "RESTORE",
        "DBCC",
        "SHUTDOWN",
        "KILL",
        "WAITFOR",
        "OPENROWSET",
        "OPENQUERY",
        "OPENDATASOURCE",
        "OPENXML",
        "BULK",
        "INTO",
        "SET",
        "USE",
        "DECLARE",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "SAVE",
        "PRINT",
        "RAISERROR",
        "THROW",
        "WHILE",
        "GOTO",
        "RECONFIGURE",
        "ADD",
        "CHECKPOINT",
        "BULKINSERT",
    }
)

# Patterns that are dangerous even though every word in them is allowed.
FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bXP_\w+", "extended stored procedures are not allowed"),
    (r"\bSP_\w+", "stored procedures are not allowed"),
    (r"\bFOR\s+XML\b", "FOR XML is not allowed"),
    (r"\bOPTION\s*\(\s*RECOMPILE", "OPTION clauses are not allowed"),
)

_FIRST_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9$]*")


class UnsafeQuery(ValueError):
    """Raised when a query is not provably read-only."""


def _skip_quoted(sql: str, start: int, quote: str) -> int:
    """Return the index just past a quoted run.

    Both T-SQL quoting styles are handled: ``'...'`` / ``"..."`` escape by doubling,
    and ``[...]`` escapes ``]`` by doubling it.
    """
    i = start + 1
    n = len(sql)
    closing = "]" if quote == "[" else quote
    while i < n:
        if sql[i] == closing:
            if i + 1 < n and sql[i + 1] == closing:
                i += 2
                continue
            return i + 1
        i += 1
    raise UnsafeQuery("unterminated quoted string")


def _scan(sql: str) -> tuple[str, str]:
    """Strip comments and return (clean, masked).

    ``clean`` keeps literals so the query still runs. ``masked`` blanks literals
    and quoted identifiers so keyword scanning cannot be fooled by data.
    """
    clean: list[str] = []
    masked: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in "'\"[":
            end = _skip_quoted(sql, i, ch)
            clean.append(sql[i:end])
            masked.append("''" if ch == "'" else '""')
            i = end
            continue
        if sql.startswith("--", i):
            newline = sql.find("\n", i)
            i = n if newline == -1 else newline
            clean.append(" ")
            masked.append(" ")
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end == -1:
                raise UnsafeQuery("unterminated block comment")
            clean.append(" ")
            masked.append(" ")
            i = end + 2
            continue
        clean.append(ch)
        masked.append(ch)
        i += 1
    return "".join(clean), "".join(masked)


def _trim_statements(text: str) -> str:
    body = text.strip()
    # A leading semicolon is idiomatic before ;WITH, and is not a second statement.
    while body.startswith(";"):
        body = body[1:].lstrip()
    while body.endswith(";"):
        body = body[:-1].rstrip()
    return body


def validate_readonly_sql(sql: str) -> str:
    """Return cleaned SQL, or raise :class:`UnsafeQuery`."""
    if not sql or not sql.strip():
        raise UnsafeQuery("empty query")

    clean, masked = _scan(sql)
    body = _trim_statements(masked)

    if not body:
        raise UnsafeQuery("empty query")
    if ";" in body:
        raise UnsafeQuery("only a single statement is allowed")

    first = _FIRST_WORD.match(body)
    if not first:
        raise UnsafeQuery("query must start with a SQL keyword")
    keyword = first.group(0).upper()
    if keyword not in ALLOWED_FIRST_KEYWORDS:
        raise UnsafeQuery(
            f"{keyword} is not allowed; this server is read-only "
            f"(allowed: {', '.join(sorted(ALLOWED_FIRST_KEYWORDS))})"
        )

    upper = body.upper()
    for word in sorted(FORBIDDEN_KEYWORDS):
        if re.search(rf"\b{word}\b", upper):
            raise UnsafeQuery(f"{word} is not allowed in a read-only server")

    for pattern, reason in FORBIDDEN_PATTERNS:
        if re.search(pattern, upper):
            raise UnsafeQuery(reason)

    return _trim_statements(clean)
