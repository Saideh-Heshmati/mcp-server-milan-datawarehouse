"""The catalog is the token-saving device, so it is tested for shape and cost."""

from __future__ import annotations

import pytest

from mcp_server_milan_datawarehouse import catalog as c

RAW = {
    "tables": {
        "ANALYTICS.PUBLIC.FCT_ORDERS": {
            "purpose": "یک ردیف به ازای هر سفارش",
            "grain": "order_id",
            "notes": "سفارش تستی را حذف کن",
            "columns": {
                "order_id": "شناسه سفارش",
                "amount_irr": {
                    "description": "مبلغ بدون مالیات",
                    "unit": "ریال",
                },
                "status": {"description": "وضعیت", "values": ["paid", "refunded"]},
                "full_name": {"description": "نام", "pii": True},
            },
            "examples": ["SELECT 1"],
        },
        "ANALYTICS.PUBLIC.DIM_CUSTOMERS": {
            "purpose": "یک ردیف به ازای هر مشتری",
            "columns": {"customer_id": "شناسه مشتری"},
        },
    },
    "terms": {
        "درآمد": {"sql": "FCT_ORDERS.amount_irr WHERE status = 'paid'", "note": "بدون مالیات"},
        "نرخ ریزش": "نسبت مشتریان بدون سفارش در ۱۸۰ روز",
    },
}


@pytest.fixture
def cat() -> c.Catalog:
    return c.parse(RAW)


def test_parse_string_column(cat):
    assert cat.tables["ANALYTICS.PUBLIC.FCT_ORDERS"].columns["ORDER_ID"].description


def test_parse_rich_column(cat):
    amount = cat.tables["ANALYTICS.PUBLIC.FCT_ORDERS"].columns["AMOUNT_IRR"]
    assert amount.unit == "ریال"
    assert "واحد: ریال" in amount.render()


def test_parse_values_and_pii(cat):
    cols = cat.tables["ANALYTICS.PUBLIC.FCT_ORDERS"].columns
    assert cols["STATUS"].values == ("paid", "refunded")
    assert cols["FULL_NAME"].pii is True
    assert "PII" in cols["FULL_NAME"].render()


def test_term_as_plain_string(cat):
    assert cat.terms["نرخ ریزش"].sql.startswith("نسبت")


def test_empty_catalog_is_falsy():
    assert not c.Catalog()


def test_lookup_business_term(cat):
    out = cat.lookup("درآمد")
    assert out.startswith("#درآمد")
    assert "paid" in out


def test_lookup_by_table_purpose(cat):
    out = cat.lookup("مشتری")
    assert "DIM_CUSTOMERS" in out


def test_lookup_by_column_name(cat):
    out = cat.lookup("amount")
    assert "FCT_ORDERS.AMOUNT_IRR" in out


def test_lookup_no_match(cat):
    assert cat.lookup("zzz").startswith("no match")


def test_lookup_requires_term(cat):
    assert cat.lookup("  ").startswith("error:")


def test_lookup_respects_limit(cat):
    lines = cat.lookup("e", limit=1).splitlines()
    assert len(lines) == 1


def test_table_resolves_by_short_name(cat):
    assert cat.table("fct_orders") is not None


def test_table_unknown_returns_none(cat):
    assert cat.table("NOPE") is None


def test_map_text_is_one_line_per_table(cat):
    lines = cat.map_text().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("FCT_ORDERS\t")


def test_map_text_reports_hidden_tables():
    raw = {
        "tables": {
            f"DB.S.T{i}": {"purpose": "x"} for i in range(10)
        }
    }
    lines = c.parse(raw).map_text(limit=3).splitlines()
    assert lines[-1].startswith("+7")


def test_map_text_stays_small():
    raw = {"tables": {f"DB.S.T{i}": {"purpose": "y" * 100} for i in range(100)}}
    assert len(c.parse(raw).map_text()) < 2500


def test_coverage_reports_gaps(cat):
    live = {
        "ANALYTICS.PUBLIC.FCT_ORDERS": {"ORDER_ID", "NEW_COLUMN"},
        "ANALYTICS.PUBLIC.NEW_TABLE": {"A"},
    }
    report = c.coverage(cat, live)
    assert "tables: 1/2 described" in report
    assert "NEW_TABLE" in report
    assert "NEW_COLUMN" in report


def test_load_returns_empty_without_path(monkeypatch, tmp_path):
    monkeypatch.delenv("CATALOG_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    assert not c.load()


def test_load_reads_yaml(monkeypatch, tmp_path):
    pytest.importorskip("yaml")
    target = tmp_path / "cat.yaml"
    target.write_text(
        "tables:\n  DB.S.T:\n    purpose: hello\n", encoding="utf-8"
    )
    monkeypatch.setenv("CATALOG_PATH", str(target))
    assert c.load().table("DB.S.T") is not None
