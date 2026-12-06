"""Compact result formatting.

Every byte here is sent to the model on every tool call, so the rules are
deliberate: TSV instead of JSON (keys are not repeated per row), all-null
columns dropped, long cells truncated, no envelope, no echoed SQL.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

MAX_CELL_CHARS = 200
MAX_OUTPUT_CHARS = 8000
MAX_DECIMALS = 6


def _cell(value: Any, max_chars: int = MAX_CELL_CHARS) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"
    if isinstance(value, float):
        text = f"{value:.{MAX_DECIMALS}f}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        # Some drivers return TIME as timedelta, which str() renders as "1 day, 2:03".
        total = int(value.total_seconds())
        sign = "-" if total < 0 else ""
        total = abs(total)
        return f"{sign}{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"
    if isinstance(value, (bytes, bytearray, memoryview)):
        # BLOB / BINARY. Never dump raw bytes into the model's context.
        raw = bytes(value)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return f"<binary {len(raw)} bytes>"
        return _cell(text, max_chars)
    text = str(value)
    for bad, good in (("\t", " "), ("\r", " "), ("\n", "\\n")):
        text = text.replace(bad, good)
    if len(text) > max_chars:
        text = text[:max_chars] + "…"
    return text


def _kept_columns(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[int]:
    if not rows:
        return list(range(len(columns)))
    keep = [i for i in range(len(columns)) if any(row[i] is not None for row in rows)]
    return keep or list(range(len(columns)))


def rows_to_tsv(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    note: str | None = None,
    max_output_chars: int = MAX_OUTPUT_CHARS,
    max_cell_chars: int = MAX_CELL_CHARS,
) -> str:
    """Render rows as TSV: a header line, then one line per row.

    ``note`` is appended as a final ``#`` comment line when present.
    """
    if not columns:
        return note or "(no columns)"

    keep = _kept_columns(columns, rows)
    header = "\t".join(_cell(columns[i], max_cell_chars) for i in keep)
    lines = [header]
    budget = max_output_chars - len(header)
    rendered = 0

    for row in rows:
        line = "\t".join(_cell(row[i], max_cell_chars) for i in keep)
        if len(line) + 1 > budget:
            lines.append(f"# output cut at {rendered} rows to stay within budget")
            break
        lines.append(line)
        budget -= len(line) + 1
        rendered += 1

    if note:
        lines.append(note)
    return "\n".join(lines)
