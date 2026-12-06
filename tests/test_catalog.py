"""The catalog is the token-saving device, so it is tested for shape and cost."""

from __future__ import annotations

import pytest

from mcp_server_milan_datawarehouse import catalog as c

RAW = {
    "tables": {
        "Datawarehouse.fact_orders": {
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
        "Datawarehouse.dim_customers": {
            "purpose": "یک ردیف به ازای هر مشتری",
            "columns": {"customer_id": "شناسه مشتری"},
        },
    },
    "terms": {
        "درآمد": {"sql": "fact_orders.amount_irr WHERE status = 'paid'", "note": "بدون مالیات"},
        "نرخ ریزش": "نسبت مشتریان بدون سفارش در ۱۸۰ روز",
    },
}


@pytest.fixture
def cat() -> c.Catalog:
    return c.parse(RAW)


def test_parse_string_column(cat):
    assert cat.tables["Datawarehouse.fact_orders"].columns["order_id"].description


def test_parse_rich_column(cat):
    amount = cat.tables["Datawarehouse.fact_orders"].columns["amount_irr"]
    assert amount.unit == "ریال"
    assert "واحد: ریال" in amount.render()


def test_parse_values_and_pii(cat):
    cols = cat.tables["Datawarehouse.fact_orders"].columns
    assert cols["status"].values == ("paid", "refunded")
    assert cols["full_name"].pii is True
    assert "PII" in cols["full_name"].render()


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
    assert "dim_customers" in out


def test_lookup_by_column_name(cat):
    out = cat.lookup("amount")
    assert "fact_orders.amount_irr" in out


def test_lookup_no_match(cat):
    assert cat.lookup("zzz").startswith("no match")


def test_lookup_requires_term(cat):
    assert cat.lookup("  ").startswith("error:")


def test_lookup_respects_limit(cat):
    lines = cat.lookup("e", limit=1, columns=False).splitlines()
    assert len(lines) == 1


def test_lookup_appends_columns_for_single_table_match(cat):
    """Two model turns become one: lookup already returns what describe_table would."""
    out = cat.lookup("fact_orders")
    assert "# fact_orders columns" in out
    assert "amount_irr" in out
    assert "واحد: ریال" in out


def test_lookup_skips_columns_for_ambiguous_match():
    """Two tables match, so which columns to return is anyone's guess."""
    raw = {
        "tables": {
            "db.a.orders": {"purpose": "سفارش‌های جاری", "columns": {"x": "x"}},
            "db.b.orders": {"purpose": "سفارش‌های آرشیو", "columns": {"y": "y"}},
        }
    }
    out = c.parse(raw).lookup("سفارش")
    assert "# orders columns" not in out


def test_ambiguous_match_tells_the_model_what_to_do_next():
    raw = {
        "tables": {
            "db.a.orders": {"purpose": "سفارش‌های جاری", "columns": {"x": "x"}},
            "db.b.archive": {"purpose": "سفارش‌های آرشیو", "columns": {"y": "y"}},
        }
    }
    out = c.parse(raw).lookup("سفارش")
    assert "2 tables matched" in out
    assert 'lookup("<exact name>")' in out


def test_exact_name_lookup_returns_columns():
    raw = {
        "tables": {
            "db.a.orders": {"purpose": "سفارش‌های جاری", "columns": {"x": "شناسه"}},
            "db.b.archive": {"purpose": "سفارش‌های آرشیو", "columns": {"y": "y"}},
        }
    }
    assert "# orders columns" in c.parse(raw).lookup("orders")


def test_lookup_includes_example_when_present(cat):
    out = cat.lookup("fact_orders")
    assert "# example: SELECT 1" in out


def test_lookup_columns_can_be_disabled(cat):
    out = cat.lookup("fact_orders", columns=False)
    assert "# fact_orders columns" not in out


def test_table_matching_ignores_case(cat):
    assert cat.table("datawarehouse.FACT_ORDERS") is not None


def test_table_resolves_by_short_name(cat):
    assert cat.table("fact_orders") is not None


def test_table_unknown_returns_none(cat):
    assert cat.table("nope") is None


def test_column_matching_ignores_case(cat):
    table = cat.tables["Datawarehouse.fact_orders"]
    assert table.column("AMOUNT_IRR") is not None
    assert table.column("`amount_irr`") is not None
    assert table.column("missing") is None


def test_map_text_is_one_line_per_table(cat):
    lines = cat.map_text().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("fact_orders\t")


def test_map_text_reports_hidden_tables():
    raw = {"tables": {f"db.t{i}": {"purpose": "x"} for i in range(10)}}
    lines = c.parse(raw).map_text(limit=3).splitlines()
    assert lines[-1].startswith("+7")


def test_map_text_excludes_undocumented_tables():
    """Undocumented rows would render as "—" and waste instruction budget."""
    raw = {
        "tables": {
            "db.documented": {"purpose": "real"},
            "db.undocumented": {"purpose": ""},
        }
    }
    text = c.parse(raw).map_text()
    assert "documented" in text
    assert "db.undocumented\t" not in text


def test_map_text_qualifies_ambiguous_short_names():
    raw = {
        "tables": {
            "db.chq.VW_Chq": {"purpose": "current"},
            "db.chqt.VW_Chq": {"purpose": "old"},
        }
    }
    lines = c.parse(raw).map_text().splitlines()
    assert lines[0].startswith("chq.VW_Chq\t")
    assert lines[1].startswith("chqt.VW_Chq\t")


def test_map_text_keeps_unambiguous_names_short():
    raw = {"tables": {"db.chq.VW_Chq": {"purpose": "only one"}}}
    assert c.parse(raw).map_text().startswith("VW_Chq\t")


def test_map_text_puts_documented_tables_first():
    raw = {
        "tables": {
            "db.aaa_undocumented": {"purpose": ""},
            "db.bbb_undocumented": {"purpose": ""},
            "db.zzz_documented": {"purpose": "the important one"},
        }
    }
    lines = c.parse(raw).map_text(limit=2).splitlines()
    assert lines[0].startswith("zzz_documented")


def test_map_text_stays_small():
    raw = {"tables": {f"db.t{i}": {"purpose": "y" * 100} for i in range(100)}}
    assert len(c.parse(raw).map_text()) < 2500


def test_coverage_reports_gaps(cat):
    live = {
        "Datawarehouse.fact_orders": {"order_id", "new_column"},
        "Datawarehouse.new_table": {"a"},
    }
    report = c.coverage(cat, live)
    assert "tables: 1/2 described" in report
    assert "new_table" in report
    assert "new_column" in report


def test_coverage_ignores_tables_without_purpose():
    """--init writes a key for every table, so existence is not documentation."""
    skeleton = c.parse(
        {
            "tables": {
                "db.t": {"purpose": "", "columns": {"a": ""}},
                "db.u": {"purpose": "real", "columns": {"b": "real"}},
            }
        }
    )
    report = c.coverage(skeleton, {"db.t": {"a"}, "db.u": {"b"}})
    assert "tables: 1/2 described" in report
    assert "db.t" in report


def test_coverage_matches_case_insensitively(cat):
    live = {"Datawarehouse.FACT_ORDERS": {"ORDER_ID", "STATUS"}}
    report = c.coverage(cat, live)
    assert "tables: 1/1 described" in report
    assert "columns without description: 0" in report

def test_load_returns_empty_without_path(monkeypatch, tmp_path):
    monkeypatch.delenv("CATALOG_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    assert not c.load()


def test_load_reads_yaml(monkeypatch, tmp_path):
    pytest.importorskip("yaml")
    target = tmp_path / "cat.yaml"
    target.write_text("tables:\n  db.t:\n    purpose: hello\n", encoding="utf-8")
    monkeypatch.setenv("CATALOG_PATH", str(target))
    assert c.load().table("db.t") is not None
