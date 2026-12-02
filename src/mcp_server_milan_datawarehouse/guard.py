"""Read-only SQL guard.

Snowflake has no per-session read-only switch, so the code-level defence is a
strict statement validator. This is a safety net for mistakes, not a security
boundary: real safety comes from the grants on the DB role. See SECURITY.md.
"""

from __future__ import annotations

import re

ALLOWED_FIRST_KEYWORDS = frozenset(
    {"SELECT", "WITH", "EXPLAIN", "SHOW", "DESCRIBE", "DESC"}
)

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
        "GRANT",
        "REVOKE",
        "COPY",
        "PUT",
        "GET",
        "REMOVE",
        "CALL",
        "EXECUTE",
        "UNDROP",
        "USE",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "UNLOAD",
        "CREATE_TASK",
        "EXECUTE_TASK",
    }
)

_FIRST_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9$]*")


class UnsafeQuery(ValueError):
    """Raised when a query is not provably read-only."""


def _skip_quoted(sql: str, start: int, quote: str) -> int:
    """Return the index just past a quoted run starting at ``start``.

    Snowflake escapes a quote by doubling it, so ``'it''s'`` is one literal.
    """
    i = start + 1
    n = len(sql)
    while i < n:
        if sql[i] == quote:
            if i + 1 < n and sql[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    raise UnsafeQuery("unterminated quoted string")


def _scan(sql: str) -> tuple[str, str]:
    """Strip comments, and return (clean, masked).

    ``clean`` keeps string literals so the query can still be executed.
    ``masked`` replaces literals and quoted identifiers with empty placeholders
    so keyword scanning cannot be fooled by data that looks like SQL.
    """
    clean: list[str] = []
    masked: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in "'\"":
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
    while body.endswith(";"):
        body = body[:-1].rstrip()
    return body


def validate_readonly_sql(sql: str) -> str:
    """Return the cleaned SQL, or raise :class:`UnsafeQuery`.

    The returned string has comments removed and trailing semicolons trimmed.
    """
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

    return _trim_statements(clean)
