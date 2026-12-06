"""The guard is the safety net, so it gets the most tests."""

from __future__ import annotations

import pytest

from mcp_server_milan_datawarehouse.guard import UnsafeQuery, validate_readonly_sql

ALLOWED = [
    "SELECT 1",
    "select 1",
    "SELECT 1;",
    "  SELECT 1  ",
    ";WITH a AS (SELECT 1 AS x) SELECT x FROM a",
    "WITH a AS (SELECT 1 AS x) SELECT x FROM a",
    "SELECT ';DROP TABLE x' AS s",
    "SELECT * FROM t -- comment with ; DROP TABLE x",
    "/* leading block */ SELECT 1",
    "SELECT 1 /* trailing ; */",
    "SELECT [delete] FROM t",
    'SELECT "update" FROM t',
    "SELECT * FROM delete_log",
    "SELECT 'it''s' AS s",
    "SELECT N'سلام' AS s",
    "SELECT [odd]]name] FROM t",
    "SELECT TOP 10 * FROM t",
]

REJECTED = [
    "",
    "   ",
    ";",
    "INSERT INTO t VALUES (1)",
    "insert into t values (1)",
    "UPDATE t SET a = 1",
    "DELETE FROM t",
    "MERGE INTO t USING s ON 1 = 1 WHEN MATCHED THEN DELETE",
    "DROP TABLE t",
    "CREATE TABLE t (a int)",
    "ALTER TABLE t ADD c int",
    "TRUNCATE TABLE t",
    "GRANT SELECT ON t TO u",
    "DENY SELECT ON t TO u",
    "EXEC sp_who",
    "EXECUTE ('SELECT 1')",
    "EXEC xp_cmdshell 'dir'",
    "BACKUP DATABASE d TO DISK = 'x'",
    "RESTORE DATABASE d FROM DISK = 'x'",
    "DBCC CHECKDB",
    "SHUTDOWN",
    "KILL 55",
    "WAITFOR DELAY '00:10:00'",
    "SET NOCOUNT ON",
    "USE master",
    "DECLARE @x int",
    "COMMIT",
    "ROLLBACK",
    "SELECT * INTO new_table FROM t",
    "SELECT * FROM OPENROWSET('x', 'y', 'z')",
    "SELECT * FROM OPENDATASOURCE('x', 'y').d.s.t",
    "SELECT 1; DROP TABLE t",
    "SELECT 1;SELECT 2",
    "/* x */ DELETE FROM t",
    "-- x\nDELETE FROM t",
    "SELECT 1 /* unterminated",
    "SELECT 'unterminated",
    "SELECT * FROM t FOR XML PATH('')",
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


def test_keyword_as_bracketed_identifier_is_ignored() -> None:
    assert validate_readonly_sql("SELECT [update] FROM t")


def test_keyword_as_double_quoted_identifier_is_ignored() -> None:
    assert validate_readonly_sql('SELECT "delete" FROM t')


def test_leading_semicolon_before_cte_is_allowed() -> None:
    assert validate_readonly_sql(";WITH x AS (SELECT 1 AS a) SELECT a FROM x")


def test_trailing_semicolons_are_trimmed() -> None:
    assert validate_readonly_sql("SELECT 1; ;") == "SELECT 1"


def test_offset_is_not_mistaken_for_set() -> None:
    assert validate_readonly_sql(
        "SELECT a FROM t ORDER BY a OFFSET 10 ROWS FETCH NEXT 5 ROWS ONLY"
    )


def test_unterminated_bracket_identifier_is_rejected() -> None:
    with pytest.raises(UnsafeQuery):
        validate_readonly_sql("SELECT [abc FROM t")
