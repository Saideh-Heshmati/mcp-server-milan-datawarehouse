"""Tool behaviour with a stubbed connector — no SQL Server needed."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("mcp.server.fastmcp")

from mcp_server_milan_datawarehouse import db, server  # noqa: E402


class FakeCursor:
    def __init__(self, rows, columns):
        self._rows = list(rows)
        self.description = [(name,) for name in columns]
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


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    db.reset_for_tests()
    server._reset_cache()
    monkeypatch.setenv("MSSQL_ALLOWED_DATABASES", "Datawarehouse")
    monkeypatch.setenv("MSSQL_DATABASE", "Datawarehouse")
    monkeypatch.setenv("MSSQL_SCHEMA", "dbo")
    monkeypatch.setenv("MAX_ROWS_HARD_CAP", "500")
    monkeypatch.setenv("SCHEMA_CACHE_TTL", "300")
    yield
    db.reset_for_tests()
    server._reset_cache()


def stub(monkeypatch, rows, columns):
    cursor = FakeCursor(rows, columns)
    monkeypatch.setattr(server.db, "connection", lambda: FakeConnection(cursor))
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


def test_run_query_blocks_select_into(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.run_query("SELECT * INTO copy_orders FROM orders")
    assert out.startswith("error:")


def test_run_query_blocks_exec(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.run_query("EXEC sp_who")
    assert out.startswith("error:")


def test_run_query_without_truncation_adds_no_note(monkeypatch):
    stub(monkeypatch, [(i,) for i in range(5)], ["n"])
    out = server.run_query("SELECT n FROM t", max_rows=5)
    assert len(out.splitlines()) == 6  # header + 5 rows
    assert "truncated" not in out


def test_run_query_truncation_reports_cursor(monkeypatch):
    stub(monkeypatch, [(i,) for i in range(6)], ["n"])
    out = server.run_query("SELECT n FROM t", max_rows=3)
    note = out.splitlines()[-1]
    assert note.startswith("# truncated at 3 rows")
    query_id = note.split('cursor_id="')[1].split('"')[0]
    assert db.recall_query(query_id) == "SELECT n FROM t"


def test_max_rows_is_clamped_by_hard_cap(monkeypatch):
    monkeypatch.setenv("MAX_ROWS_HARD_CAP", "2")
    stub(monkeypatch, [(i,) for i in range(10)], ["n"])
    out = server.run_query("SELECT n FROM t", max_rows=999)
    assert len(out.splitlines()) == 4  # header + 2 rows + note


def test_fetch_more_reruns_and_skips(monkeypatch):
    cursor = stub(monkeypatch, [(i,) for i in range(6)], ["n"])
    query_id = db.remember_query("SELECT n FROM t ORDER BY n")
    server.fetch_more(query_id, offset=2, max_rows=2)
    sql, params = cursor.executed[0]
    # The query is re-executed verbatim: SQL Server forbids ORDER BY in a derived table.
    assert sql == "SELECT n FROM t ORDER BY n"
    assert params is None


def test_fetch_more_slices_the_right_window(monkeypatch):
    rows = [(i,) for i in range(10)]
    stub(monkeypatch, rows, ["n"])
    query_id = db.remember_query("SELECT n FROM t")
    out = server.fetch_more(query_id, offset=3, max_rows=2)
    lines = out.splitlines()
    assert lines[:3] == ["n", "3", "4"]
    # Rows 5+ still exist, so the page must announce itself as truncated.
    assert lines[3].startswith("# truncated at 2 rows")
    assert "offset=5" in lines[3]


def test_fetch_more_last_page_has_no_note(monkeypatch):
    rows = [(i,) for i in range(5)]
    stub(monkeypatch, rows, ["n"])
    query_id = db.remember_query("SELECT n FROM t")
    out = server.fetch_more(query_id, offset=3, max_rows=2)
    assert out.splitlines() == ["n", "3", "4"]


def test_fetch_more_rejects_unknown_cursor(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.fetch_more("deadbeef")
    assert out.startswith("error:")


def test_fetch_more_rejects_malformed_cursor(monkeypatch):
    stub(monkeypatch, [], [])
    out = server.fetch_more("x' OR 1=1 --")
    assert out.startswith("error:")


def test_describe_table(monkeypatch):
    rows = [("order_id", "int", 0, "pk"), ("city", "varchar", 1, None)]
    stub(monkeypatch, rows, ["name", "type", "is_nullable", "description"])
    out = server.describe_table("Datawarehouse.dbo.orders")
    assert out.splitlines()[0] == "column\ttype\tnullable\tnote"
    assert "order_id" in out


def test_describe_table_uses_default_schema(monkeypatch):
    cursor = stub(monkeypatch, [("a", "int", 0, None)], ["name", "type", "is_nullable", "description"])
    server.describe_table("orders")
    assert cursor.executed[0][1] == ("dbo.orders",)


def test_describe_table_prefers_catalog_note(monkeypatch):
    from mcp_server_milan_datawarehouse import catalog as cat

    doc = cat.parse(
        {
            "tables": {
                "Datawarehouse.dbo.orders": {
                    "purpose": "یک ردیف به ازای هر سفارش",
                    "grain": "order_id",
                    "columns": {"amount_irr": {"description": "مبلغ", "unit": "ریال"}},
                    "examples": ["SELECT 1"],
                }
            }
        }
    )
    monkeypatch.setattr(server, "_CATALOG", doc)
    rows = [("amount_irr", "bigint", 0, "db comment")]
    stub(monkeypatch, rows, ["name", "type", "is_nullable", "description"])
    out = server.describe_table("Datawarehouse.dbo.orders")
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
    rows = [("dbo", "orders", "order_id", "int"), ("dbo", "orders", "city", "varchar")]
    stub(monkeypatch, rows, ["schema", "table", "column", "type"])
    out = server.search_schema("ord")
    assert out.splitlines()[0].startswith("Datawarehouse.dbo.orders\t")
    assert "order_id" in out


def test_search_schema_needs_allowed_databases(monkeypatch):
    monkeypatch.delenv("MSSQL_ALLOWED_DATABASES")
    monkeypatch.delenv("MSSQL_DATABASE", raising=False)
    out = server.search_schema("orders")
    assert out.startswith("error:")


def test_describe_table_is_cached(monkeypatch):
    """The schema does not change between two questions; re-scanning is latency."""
    cursor = stub(monkeypatch, [("a", "int", 0, None)], ["name", "type", "is_nullable", "description"])
    server.describe_table("Datawarehouse.dbo.orders")
    server.describe_table("Datawarehouse.dbo.orders")
    assert len(cursor.executed) == 1


def test_cache_can_be_disabled(monkeypatch):
    monkeypatch.setenv("SCHEMA_CACHE_TTL", "0")
    cursor = stub(monkeypatch, [("a", "int", 0, None)], ["name", "type", "is_nullable", "description"])
    server.describe_table("Datawarehouse.dbo.orders")
    server.describe_table("Datawarehouse.dbo.orders")
    assert len(cursor.executed) == 2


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
