#!/usr/bin/env python
"""Generate and audit the team catalog.

    python scripts/build_catalog.py --init          # skeleton, refuses to overwrite
    python scripts/build_catalog.py --init --force  # overwrite (loses descriptions)
    python scripts/build_catalog.py --check         # coverage report, exit 1 if below bar

``--check`` is the mechanism that keeps the catalog alive: run it in CI and the
coverage number is visible on every pull request.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from mcp_server_milan_datawarehouse import catalog as catalog_mod
from mcp_server_milan_datawarehouse import snow

HEADER = """\
# کاتالوگ دادهٔ تیم
#
# هدف: مدل بدون گشتن در INFORMATION_SCHEMA بفهمد هر جدول چیست.
# هر چه اینجا دقیق‌تر باشد، توکن کمتری مصرف می‌شود و جواب‌ها درست‌ترند.
#
# purpose   : یک جمله. این جدول چه سؤالی را جواب می‌دهد؟
# grain     : هر ردیف نمایندهٔ چیست؟
# notes     : تله‌ها. کدام ردیف‌ها را باید فیلتر کرد؟
# columns   : توضیح انسانی، واحد، مقادیر مجاز، PII
# examples  : یک کوئری درست که معمولاً کار می‌کند
# terms     : نگاشت اصطلاح کسب‌وکار به SQL

version: 1

tables:
"""


def live_schema() -> dict[str, dict[str, str]]:
    """Read columns for every allowed schema, as {TABLE: {COLUMN: TYPE}}."""
    pairs = snow.allowed_schemas()
    if not pairs:
        raise SystemExit("ALLOWED_SCHEMAS is empty; set it before generating")

    found: dict[str, dict[str, str]] = {}
    conn = snow.connection()
    with conn.cursor() as cur:
        for database, schema in pairs:
            cur.execute(
                f"""
                SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE
                FROM {snow.qid(database)}.INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %(schema)s
                ORDER BY TABLE_NAME, ORDINAL_POSITION
                """,
                {"schema": schema.upper()},
            )
            for table_name, column_name, data_type in cur.fetchall():
                key = f"{database}.{schema}.{table_name}".upper()
                found.setdefault(key, {})[column_name.upper()] = data_type
    return found


def render_skeleton(live: dict[str, dict[str, str]]) -> str:
    lines = [HEADER]
    for table, columns in sorted(live.items()):
        lines.append(f"  {table}:\n")
        lines.append("    purpose: ''  # این جدول چه سؤالی را جواب می‌دهد؟\n")
        lines.append("    grain: ''    # هر ردیف نمایندهٔ چیست؟\n")
        lines.append("    # notes: ''\n")
        lines.append("    columns:\n")
        for column, data_type in columns.items():
            lines.append(f"      {column}: ''  # {data_type}\n")
        lines.append("    # examples:\n")
        lines.append("    #   - SELECT ...\n")
        lines.append("\n")
    lines.append("terms:\n")
    lines.append("  # \"درآمد\":\n")
    lines.append("  #   sql: FCT_ORDERS.amount_irr WHERE status = 'paid'\n")
    lines.append("  #   note: بدون مالیات\n")
    return "".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--init", action="store_true", help="write a skeleton catalog")
    group.add_argument("--check", action="store_true", help="report coverage")
    parser.add_argument("--force", action="store_true", help="overwrite an existing catalog")
    parser.add_argument("--path", default="catalog.yaml")
    parser.add_argument("--min-tables", type=int, default=0, help="fail --check below this %%")
    args = parser.parse_args(argv)

    target = Path(args.path)
    live = live_schema()

    if args.init:
        if target.exists() and not args.force:
            print(f"{target} exists; edit it, or pass --force to overwrite", file=sys.stderr)
            return 1
        target.write_text(render_skeleton(live), encoding="utf-8")
        print(f"wrote {target}: {len(live)} tables")
        return 0

    existing = catalog_mod.load()
    report = catalog_mod.coverage(existing, {k: set(v) for k, v in live.items()})
    print(report)

    if args.min_tables:
        described = sum(1 for name in live if existing.table(name))
        pct = 100 * described / (len(live) or 1)
        if pct < args.min_tables:
            print(f"\ncoverage {pct:.0f}% is below the {args.min_tables}% bar", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
