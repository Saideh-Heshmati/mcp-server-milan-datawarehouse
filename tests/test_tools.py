"""Tool behaviour with a stubbed connector — no Snowflake account needed."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("mcp.server.fastmcp")

from mcp_server_milan_datawarehouse import server, snow  # noqa: E402

QUERY_ID = "01b2c3d4-0000-0000-0000-000000000001"


class FakeCursor:
    def __init__(self, rows, columns, query_id=QUERY_ID):
        self._rows = list(rows)
        self.description = [(name,) for name in columns]
        self.sfqid = query_id
        self.executed: list[tuple[str, object]] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchmany(self, size):
        return self._rows[:size]

    def fetchall(self):
        return list(self._rows)


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def is_closed(self):
        return False


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    snow.reset_for_tests()
    monkeypatch.setenv("ALLOWED_SCHEMAS", "ANALYTICS.PUBLIC")
    monkeypatch.setenv("MAX_ROWS_HARD_CAP", "500")
    yield
    snow.reset_for_tests()


def stub(monkeypatch, rows, columns, query_id=QUERY_ID):
    cursor = FakeCursor(rows, columns, query_id)
    monkeypatch.setattr(server.snow, "connection", lambda: FakeConnection(cursor))
    return cursor


def test_run_query_returns_tsv(monkeypatch):
    cursor = stub(monkeypatch, [(1, "Tehran"), (2, "Karaj")], ["order_id", "city"])
    out = server.run_query("SELECT order_id, city FROM orders")
    assert out == "order_id\tcity\n1\tTehran\n2\tKaraj"
    assert cursor.executed[0][0].upper().startswith("SELECT")


def test_run_query_blocks_writes(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.run_query("DROP TABLE orders")
    assert out.startswith("error:")
    assert "read-only" in out


def test_run_query_without_truncation_adds_no_note(monkeypatch):
    stub(monkeypatch, [(i,) for i in range(5)], ["n"])
    out = server.run_query("SELECT n FROM t", max_rows=5)
    assert len(out.splitlines()) == 6  # header + 5 rows
    assert "truncated" not in out


def test_run_query_truncation_reports_cursor(monkeypatch):
    stub(monkeypatch, [(i,) for i in range(6)], ["n"])
    out = server.run_query("SELECT n FROM t", max_rows=3)
    assert out.splitlines()[-1].startswith("# truncated at 3 rows")
    assert QUERY_ID in out
    assert snow.is_known_query(QUERY_ID)


def test_max_rows_is_clamped_by_hard_cap(monkeypatch):
    monkeypatch.setenv("MAX_ROWS_HARD_CAP", "2")
    stub(monkeypatch, [(i,) for i in range(10)], ["n"])
    out = server.run_query("SELECT n FROM t", max_rows=999)
    assert len(out.splitlines()) == 4  # header + 2 rows + note


def test_fetch_more_uses_result_scan(monkeypatch):
    cursor = stub(monkeypatch, [(i,) for i in range(3)], ["n"])
    snow.remember_query(QUERY_ID)
    out = server.fetch_more(QUERY_ID, offset=2, max_rows=2)
    assert "RESULT_SCAN" in cursor.executed[0][0]
    assert "OFFSET 2" in cursor.executed[0][0]
    assert out.splitlines()[0] == "n"


def test_fetch_more_rejects_unknown_cursor(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.fetch_more("deadbeef-0000")
    assert out.startswith("error:")


def test_fetch_more_rejects_malformed_cursor(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.fetch_more("x' OR 1=1 --")
    assert out.startswith("error:")


def test_describe_table(monkeypatch):
    rows = [("ORDER_ID", "NUMBER", "NO", "pk"), ("CITY", "TEXT", "YES", None)]
    stub(monkeypatch, rows, ["COLUMN_NAME", "DATA_TYPE", "IS_NULLABLE", "COMMENT"])
    out = server.describe_table("ANALYTICS.PUBLIC.ORDERS")
    assert out.splitlines()[0] == "column\ttype\tnullable\tnote"
    assert "ORDER_ID" in out


def test_describe_table_prefers_catalog_note(monkeypatch):
    from mcp_server_milan_datawarehouse import catalog as cat

    doc = cat.parse(
        {
            "tables": {
                "ANALYTICS.PUBLIC.ORDERS": {
                    "purpose": "یک ردیف به ازای هر سفارش",
                    "grain": "order_id",
                    "columns": {"AMOUNT_IRR": {"description": "مبلغ", "unit": "ریال"}},
                    "examples": ["SELECT 1"],
                }
            }
        }
    )
    monkeypatch.setattr(server, "_CATALOG", doc)
    rows = [("AMOUNT_IRR", "NUMBER", "NO", "db comment")]
    stub(monkeypatch, rows, ["COLUMN_NAME", "DATA_TYPE", "IS_NULLABLE", "COMMENT"])
    out = server.describe_table("ANALYTICS.PUBLIC.ORDERS")
    assert "یک ردیف به ازای هر سفارش" in out
    assert "grain: order_id" in out
    assert "واحد: ریال" in out
    assert "db comment" not in out
    assert "# examples" in out


def test_describe_table_rejects_injected_name(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.describe_table("orders; DROP TABLE x")
    assert out.startswith("error:")


def test_search_schema_groups_columns_by_table(monkeypatch):
    rows = [("ORDERS", "ORDER_ID", "NUMBER"), ("ORDERS", "CITY", "TEXT")]
    stub(monkeypatch, rows, ["TABLE_NAME", "COLUMN_NAME", "DATA_TYPE"])
    out = server.search_schema("ord")
    assert out.splitlines()[0].startswith("ANALYTICS.PUBLIC.ORDERS\t")
    assert "order_id" in out


def test_search_schema_needs_allowed_schemas(monkeypatch):
    monkeypatch.delenv("ALLOWED_SCHEMAS")
    monkeypatch.delenv("SNOWFLAKE_DATABASE", raising=False)
    monkeypatch.delenv("SNOWFLAKE_SCHEMA", raising=False)
    out = server.search_schema("orders")
    assert out.startswith("error:")


def test_tool_payload_fits_token_budget():
    """tools/list is re-sent every request, so it is budgeted."""
    tiktoken = pytest.importorskip("tiktoken")
    import asyncio

    tools = asyncio.run(server.mcp.list_tools())
    payload = json.dumps(
        [
            {"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
            for t in tools
        ],
        ensure_ascii=False,
    )
    tokens = len(tiktoken.get_encoding("o200k_base").encode(payload))
    assert tokens <= 1200, f"tools/list costs {tokens} tokens; budget is 1200"
