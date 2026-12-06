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
import os
import sys
from pathlib import Path

from mcp_server_milan_datawarehouse import catalog as catalog_mod
from mcp_server_milan_datawarehouse import db

HEADER = """\
# کاتالوگ دادهٔ تیم
#
# هدف: مدل بدون گشتن در sys.columns بفهمد هر جدول چیست.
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
    """Read columns for every allowed database, as {db.schema.table: {column: type}}."""
    databases = db.allowed_databases()
    if not databases:
        raise SystemExit("MSSQL_ALLOWED_DATABASES is empty; set it before generating")

    host = os.environ.get("MSSQL_HOST", "?")
    port = os.environ.get("MSSQL_PORT", "1433")
    print(f"connecting to {host}:{port} ...", file=sys.stderr, flush=True)

    found: dict[str, dict[str, str]] = {}
    conn = db.connection()
    print("connected", file=sys.stderr, flush=True)

    with conn.cursor() as cur:
        for database in databases:
            print(f"reading {database} ...", file=sys.stderr, flush=True)
            prefix = db.quote(database)
            cur.execute(
                f"""
                SELECT s.name, o.name, c.name, t.name
                FROM {prefix}.sys.columns AS c
                JOIN {prefix}.sys.objects AS o ON c.object_id = o.object_id
                JOIN {prefix}.sys.schemas AS s ON o.schema_id = s.schema_id
                JOIN {prefix}.sys.types AS t ON c.user_type_id = t.user_type_id
                WHERE o.type IN ('U', 'V')
                ORDER BY s.name, o.name, c.column_id
                """
            )
            rows = cur.fetchall()
            if not rows:
                print(
                    f"  no columns found in {database!r}. Check the database name, and "
                    f"that this login is mapped into it (it needs db_datareader).",
                    file=sys.stderr,
                    flush=True,
                )
            for schema_name, table_name, column_name, type_name in rows:
                key = f"{database}.{schema_name}.{table_name}"
                found.setdefault(key, {})[column_name] = type_name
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
    lines.append("  #   sql: dbo.fact_orders.amount_irr WHERE status = 'paid'\n")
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
