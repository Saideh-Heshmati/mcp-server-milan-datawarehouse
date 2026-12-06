"""Output shape is a token-cost decision, so it is tested like one."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from mcp_server_milan_datawarehouse.format import rows_to_tsv


def test_header_then_rows() -> None:
    out = rows_to_tsv(["a", "b"], [(1, "x"), (2, "y")])
    assert out == "a\tb\n1\tx\n2\ty"


def test_null_becomes_empty_cell() -> None:
    # column "a" is null in one row but not all, so it is kept
    out = rows_to_tsv(["a", "b"], [(None, 5), (1, 6)])
    assert out.splitlines()[1] == "\t5"


def test_all_null_column_is_dropped() -> None:
    out = rows_to_tsv(["a", "b", "c"], [(1, None, 3), (2, None, 4)])
    assert out.splitlines()[0] == "a\tc"
    assert out.splitlines()[1] == "1\t3"


def test_float_has_no_trailing_zeros() -> None:
    out = rows_to_tsv(["x"], [(12500.0,), (8300.5,), (0.0,)])
    assert out.splitlines()[1:] == ["12500", "8300.5", "0"]


def test_decimal_is_normalised() -> None:
    out = rows_to_tsv(["x"], [(Decimal("12500.00"),), (Decimal("0.000001"),)])
    assert out.splitlines()[1:] == ["12500", "0.000001"]


def test_dates_are_iso() -> None:
    out = rows_to_tsv(["d", "t"], [(dt.date(2026, 3, 5), dt.datetime(2026, 3, 5, 14, 30))])
    assert out.splitlines()[1] == "2026-03-05\t2026-03-05 14:30:00"


def test_long_cell_is_truncated() -> None:
    out = rows_to_tsv(["x"], [("a" * 500,)])
    cell = out.splitlines()[1]
    assert len(cell) == 201
    assert cell.endswith("…")


def test_tabs_and_newlines_are_escaped() -> None:
    out = rows_to_tsv(["x"], [("a\tb\nc",)])
    body = out.splitlines()[1]
    assert body == "a b\\nc"


def test_note_is_appended() -> None:
    out = rows_to_tsv(["a"], [(1,)], note='# truncated at 1 rows; fetch_more(cursor_id="x")')
    assert out.splitlines()[-1].startswith("# truncated")


def test_output_budget_cuts_rows() -> None:
    rows = [("x" * 100,) for _ in range(500)]
    out = rows_to_tsv(["col"], rows, max_output_chars=1000)
    assert len(out) < 1400
    assert "# output cut at" in out


def test_no_columns() -> None:
    assert rows_to_tsv([], []) == "(no columns)"


def test_time_column_as_timedelta() -> None:
    import datetime as dt

    out = rows_to_tsv(["t"], [(dt.timedelta(hours=1, minutes=2, seconds=3),)])
    assert out.splitlines()[1] == "01:02:03"


def test_binary_column_is_not_dumped_raw() -> None:
    out = rows_to_tsv(["b"], [(b"\x00\x01\x02\xff",)])
    assert out.splitlines()[1] == "<binary 4 bytes>"


def test_utf8_blob_is_decoded() -> None:
    out = rows_to_tsv(["b"], [("سلام".encode(),)])
    assert out.splitlines()[1] == "سلام"
