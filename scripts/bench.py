#!/usr/bin/env python
"""Attribute slowness to a layer instead of guessing.

    python scripts/bench.py
    python scripts/bench.py --repeat 5 --query "SELECT TOP 100 SaleDocumentID, QtySale FROM dbo.FactSale"

Three boundaries are timed separately, because they have different fixes:

1. **Network** — connect, and a trivial `SELECT 1`. If this is hundreds of
   milliseconds, every tool call pays it and the fix is fewer round trips.
2. **Catalog** — `lookup`, which never touches the database. If this is slow, the
   problem is in the server process, not SQL Server.
3. **Server-side query time** — if `describe_table` and the sample query are fast
   but your real query is slow, the index or the view is the problem, and no change
   in this repository will fix it.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time

from mcp_server_milan_datawarehouse import catalog as catalog_mod
from mcp_server_milan_datawarehouse import db, server


def timed(label: str, fn, repeat: int = 3) -> float:
    times: list[float] = []
    for _ in range(repeat):
        start = time.perf_counter()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - a broken step is a result too
            print(f"{label:<34} ERROR  {type(exc).__name__}: {str(exc).splitlines()[0][:90]}")
            return float("nan")
        times.append((time.perf_counter() - start) * 1000)
    best, median = min(times), statistics.median(times)
    print(f"{label:<34}{best:7.0f} ms   median {median:6.0f} ms")
    return best


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--table", default="dbo.FactSale")
    parser.add_argument("--query", default=None)
    parser.add_argument("--catalog", default=None)
    args = parser.parse_args(argv)

    n = max(1, args.repeat)

    print("=== network ===")
    db.close()
    timed("connect (cold)", db.connection, repeat=1)
    timed("SELECT 1 (warm connection)", lambda: server._execute("SELECT 1"), repeat=n)

    print("\n=== catalog (no database) ===")
    cat = catalog_mod.load()
    print(f"catalog tables: {len(cat.tables)}")
    timed("lookup('درآمد')", lambda: cat.lookup("درآمد"), repeat=n)
    timed("map_text()", cat.map_text, repeat=n)

    print("\n=== database reads ===")
    timed(f"describe_table({args.table})", lambda: server.describe_table(args.table), repeat=n)
    timed("search_schema('order')", lambda: server.search_schema("order"), repeat=n)

    query = args.query or f"SELECT TOP 100 SaleDocumentID, QtySale FROM {args.table}"
    print(f"\n=== query shape ===\n{query}")
    out = server.run_query(query, max_rows=100)
    first = out.splitlines()[0] if out else ""
    print(f"first line: {first[:100]}")
    timed("run_query (100 rows)", lambda: server.run_query(query, max_rows=100), repeat=n)

    print("\n=== in-process overhead ===")
    timed("format 100 rows (no I/O)", lambda: server.rows_to_tsv(["a", "b"], [(1, 2)] * 100), repeat=n)

    print()
    print("Read it like this:")
    print("  connect / SELECT 1 slow      -> network latency per round trip")
    print("  lookup slow                  -> the server process, not SQL Server")
    print("  describe_table slow          -> sys catalog scan or network")
    print("  run_query slow, the rest not -> the query itself; add an index")
    return 0


if __name__ == "__main__":
    sys.exit(main())
