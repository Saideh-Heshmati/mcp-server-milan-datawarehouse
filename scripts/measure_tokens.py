#!/usr/bin/env python
"""Measure the per-request token cost of this server's tool definitions.

tools/list is re-sent to the model on every single request, whether or not a tool
is called, so it is the quietest and largest fixed cost. This script makes it
visible and exits non-zero when the budget is exceeded.

    python scripts/measure_tokens.py
"""

from __future__ import annotations

import asyncio
import json
import sys

BUDGET = 1200


def main() -> int:
    try:
        import tiktoken
    except ImportError:
        print("install the dev extras first: pip install -e '.[dev]'", file=sys.stderr)
        return 1

    from mcp_server_milan_datawarehouse.server import mcp

    tools = asyncio.run(mcp.list_tools())
    encoding = tiktoken.get_encoding("o200k_base")

    total = 0
    print(f"{'tool':<20}{'tokens':>8}")
    print("-" * 28)
    for tool in tools:
        payload = json.dumps(
            {
                "name": tool.name,
                "description": tool.description,
                "inputSchema": tool.inputSchema,
            },
            ensure_ascii=False,
        )
        count = len(encoding.encode(payload))
        total += count
        print(f"{tool.name:<20}{count:>8}")

    print("-" * 28)
    print(f"{'total':<20}{total:>8}  (budget {BUDGET})")

    if total > BUDGET:
        print(f"\nover budget by {total - BUDGET} tokens", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
