"""The team's data dictionary.

Loaded once at startup from ``CATALOG_PATH``. This is the reason a new teammate's
model does not have to crawl INFORMATION_SCHEMA: the catalog carries purpose,
grain, units, allowed values, gotchas, and business-term-to-SQL mappings that
Snowflake metadata cannot express.

Design rules, both about token cost:

* Nothing here is injected into every request except a capped, stable map
  (``map_text``), which is safe to cache across turns of one conversation.
* ``lookup`` returns only the few lines that matched.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # YAML is only needed when a catalog actually exists
    import yaml
except ImportError:  # pragma: no cover - dependency is declared
    yaml = None  # type: ignore[assignment]

MAP_LIMIT = 40
MAX_MAP_CHARS = 2000
LOOKUP_LIMIT = 5


@dataclass(frozen=True)
class Column:
    name: str
    description: str = ""
    unit: str | None = None
    values: tuple[str, ...] = ()
    pii: bool = False

    def render(self) -> str:
        bits = [self.description or "—"]
        if self.unit:
            bits.append(f"واحد: {self.unit}")
        if self.values:
            bits.append("مقادیر: " + "/".join(self.values))
        if self.pii:
            bits.append("PII")
        return ", ".join(bits)


@dataclass(frozen=True)
class Table:
    name: str
    purpose: str = ""
    grain: str | None = None
    notes: str | None = None
    columns: dict[str, Column] = field(default_factory=dict)
    examples: tuple[str, ...] = ()

    @property
    def short(self) -> str:
        return self.name.rsplit(".", 1)[-1]


@dataclass(frozen=True)
class Term:
    name: str
    sql: str
    note: str | None = None


@dataclass
class Catalog:
    tables: dict[str, Table] = field(default_factory=dict)
    terms: dict[str, Term] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.tables or self.terms)

    def table(self, name: str) -> Table | None:
        key = name.upper().strip('"')
        if key in self.tables:
            return self.tables[key]
        short = key.rsplit(".", 1)[-1]
        matches = [t for t in self.tables.values() if t.short == short]
        return matches[0] if len(matches) == 1 else None

    def map_text(self, limit: int = MAP_LIMIT) -> str:
        """A capped, stable one-line-per-table map for the instructions block."""
        if not self.tables:
            return ""
        lines: list[str] = []
        used = 0
        for table in list(self.tables.values())[:limit]:
            line = f"{table.short}\t{table.purpose or '—'}"
            if used + len(line) > MAX_MAP_CHARS:
                break
            lines.append(line)
            used += len(line) + 1
        hidden = len(self.tables) - len(lines)
        if hidden > 0:
            lines.append(f"+{hidden} جدول دیگر؛ با lookup بگرد")
        return "\n".join(lines)

    def lookup(self, term: str, limit: int = LOOKUP_LIMIT) -> str:
        """Match a business term, table purpose, or column name."""
        needle = (term or "").strip().lower()
        if not needle:
            return "error: term is required"

        out: list[str] = []

        for name, t in self.terms.items():
            if needle in name.lower() or needle in t.sql.lower():
                line = f"#{name}\t{t.sql}"
                if t.note:
                    line += f"\t{t.note}"
                out.append(line)
                if len(out) >= limit:
                    return "\n".join(out)

        for table in self.tables.values():
            haystack = f"{table.short} {table.purpose} {' '.join(table.columns)}".lower()
            if needle in haystack:
                out.append(f"{table.short}\t{table.purpose or '—'}")
                if len(out) >= limit:
                    return "\n".join(out)

        for table in self.tables.values():
            for column in table.columns.values():
                if needle in column.name.lower() or needle in column.description.lower():
                    out.append(f"{table.short}.{column.name}\t{column.render()}")
                    if len(out) >= limit:
                        return "\n".join(out)

        if not out:
            return f"no match for {term!r}; try search_schema for raw metadata"
        return "\n".join(out)


def _column(name: str, raw: Any) -> Column:
    if isinstance(raw, str):
        return Column(name=name, description=raw)
    if not isinstance(raw, dict):
        return Column(name=name)
    values = raw.get("values") or ()
    if isinstance(values, str):
        values = (values,)
    return Column(
        name=name,
        description=str(raw.get("description") or ""),
        unit=raw.get("unit"),
        values=tuple(str(v) for v in values),
        pii=bool(raw.get("pii", False)),
    )


def parse(raw: dict[str, Any]) -> Catalog:
    catalog = Catalog()

    for name, body in (raw.get("tables") or {}).items():
        body = body or {}
        columns = {
            col_name.upper(): _column(col_name.upper(), col_body)
            for col_name, col_body in (body.get("columns") or {}).items()
        }
        catalog.tables[name.upper()] = Table(
            name=name.upper(),
            purpose=str(body.get("purpose") or ""),
            grain=body.get("grain"),
            notes=body.get("notes"),
            columns=columns,
            examples=tuple(str(e) for e in (body.get("examples") or ())),
        )

    for name, body in (raw.get("terms") or {}).items():
        if isinstance(body, str):
            catalog.terms[name] = Term(name=name, sql=body)
        else:
            catalog.terms[name] = Term(
                name=name,
                sql=str(body.get("sql") or ""),
                note=body.get("note"),
            )

    return catalog


def path() -> Path | None:
    raw = os.environ.get("CATALOG_PATH")
    if raw and raw.strip():
        return Path(raw.strip())
    for candidate in ("catalog.yaml", "catalog.yml"):
        if Path(candidate).is_file():
            return Path(candidate)
    return None


def load() -> Catalog:
    """Load the catalog, or return an empty one when none is configured.

    A missing catalog is not an error: the server still works from live metadata,
    it just loses the team knowledge that makes it cheap to use.
    """
    target = path()
    if target is None or not target.is_file():
        return Catalog()
    if yaml is None:
        raise RuntimeError("pyyaml is required to read the catalog; pip install pyyaml")
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{target}: expected a mapping at the top level")
    return parse(raw)


def coverage(catalog: Catalog, live: dict[str, set[str]]) -> str:
    """Report which live tables and columns have no description yet.

    This is what keeps a catalog alive: run it in CI and the number is visible.
    """
    missing_tables = [name for name in live if catalog.table(name) is None]
    undocumented: list[str] = []
    for name, columns in live.items():
        doc = catalog.table(name)
        if doc is None:
            continue
        for column in columns:
            entry = doc.columns.get(column.upper())
            if entry is None or not entry.description:
                undocumented.append(f"{name}.{column}")

    total_tables = len(live) or 1
    documented = total_tables - len(missing_tables)
    lines = [f"tables: {documented}/{total_tables} described"]
    if missing_tables:
        lines.append("missing tables: " + ", ".join(sorted(missing_tables)[:20]))
    lines.append(f"columns without description: {len(undocumented)}")
    for item in sorted(undocumented)[:30]:
        lines.append(f"  - {item}")
    return "\n".join(lines)
