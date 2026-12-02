"""The guard is the safety net, so it gets the most tests."""

from __future__ import annotations

import pytest

from mcp_server_milan_datawarehouse.guard import UnsafeQuery, validate_readonly_sql

ALLOWED = [
    "SELECT 1",
    "select 1",
    "SELECT 1;",
    "  SELECT 1  ",
    "WITH a AS (SELECT 1) SELECT * FROM a",
    "SELECT ';DROP TABLE x' AS s",
    "SELECT * FROM t -- comment with ; DROP TABLE x",
    "/* leading block */ SELECT 1",
    "SELECT 1 /* trailing ; */",
    'SELECT "delete" FROM t',
    "SHOW TABLES",
    "DESCRIBE TABLE analytics.public.orders",
    "EXPLAIN SELECT 1",
    "SELECT * FROM delete_log",
]

REJECTED = [
    "",
    "   ",
    ";",
    "INSERT INTO t VALUES (1)",
    "insert into t values (1)",
    "UPDATE t SET a = 1",
    "DELETE FROM t",
    "MERGE INTO t USING s ON 1 = 1",
    "DROP TABLE t",
    "CREATE TABLE t (a int)",
    "ALTER SESSION SET TIMEZONE = 'UTC'",
    "TRUNCATE TABLE t",
    "GRANT SELECT ON t TO ROLE r",
    "COPY INTO t FROM @stage",
    "PUT file:///tmp/a @stage",
    "CALL proc()",
    "USE DATABASE x",
    "COMMIT",
    "SELECT 1; DROP TABLE t",
    "SELECT 1;SELECT 2",
    "/* x */ DELETE FROM t",
    "-- x\nDELETE FROM t",
    "SELECT 1 /* unterminated",
    "SELECT 'unterminated",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allows_read_only(sql: str) -> None:
    assert validate_readonly_sql(sql)


@pytest.mark.parametrize("sql", REJECTED)
def test_rejects_unsafe(sql: str) -> None:
    with pytest.raises(UnsafeQuery):
        validate_readonly_sql(sql)


def test_strips_comments_from_returned_sql() -> None:
    cleaned = validate_readonly_sql("/* hi */ SELECT 1 -- bye")
    assert "hi" not in cleaned
    assert "bye" not in cleaned
    assert cleaned.upper().startswith("SELECT 1")


def test_keyword_inside_string_literal_is_ignored() -> None:
    assert validate_readonly_sql("SELECT 'DROP TABLE users' AS note")


def test_keyword_as_quoted_identifier_is_ignored() -> None:
    assert validate_readonly_sql('SELECT "update" FROM t')


def test_trailing_semicolons_are_trimmed() -> None:
    assert validate_readonly_sql("SELECT 1; ;") == "SELECT 1"
