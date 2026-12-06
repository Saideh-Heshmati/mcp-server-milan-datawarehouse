"""The team's data dictionary.

Loaded once at startup from ``CATALOG_PATH``. This is the reason a new teammate's
model does not have to crawl the system catalog: the catalog carries purpose,
grain, units, allowed values, gotchas, and business-term-to-SQL mappings that
SQL Server metadata cannot express.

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

    def column(self, name: str) -> Column | None:
        """Look a column up case-insensitively, keeping the stored spelling."""
        wanted = (name or "").strip().strip("`").lower()
        for key, column in self.columns.items():
            if key.lower() == wanted:
                return column
        return None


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
        """Resolve a table by full name or unambiguous short name, ignoring case.

        Matching is case-insensitive but the stored spelling is preserved for
        display, so the catalog can be written by hand in either case.
        """
        key = (name or "").strip().strip("`\"").lower()
        if not key:
            return None
        for table in self.tables.values():
            if table.name.lower() == key:
                return table
        short = key.rsplit(".", 1)[-1]
        matches = [t for t in self.tables.values() if t.short.lower() == short]
        return matches[0] if len(matches) == 1 else None

    def map_text(self, limit: int = MAP_LIMIT) -> str:
        """A capped, stable one-line-per-table map for the instructions block.

        Only documented tables appear. A 200-table catalog would otherwise fill the
        map with rows reading "—", which costs tokens and tells the model nothing.

        Tables whose short name is ambiguous (``chq.VW_Chq`` and ``chqt.VW_Chq``)
        are qualified with their schema, so the map never lists the same name twice.
        """
        documented = [t for t in self.tables.values() if t.purpose]
        if not documented:
            return ""

        name_counts: dict[str, int] = {}
        for table in self.tables.values():
            name_counts[table.short] = name_counts.get(table.short, 0) + 1

        lines: list[str] = []
        used = 0
        for table in documented[:limit]:
            label = table.short
            if name_counts[label] > 1:
                label = ".".join(table.name.split(".")[-2:])
            line = f"{label}\t{table.purpose}"
            if used + len(line) > MAX_MAP_CHARS:
                break
            lines.append(line)
            used += len(line) + 1

        hidden = len(self.tables) - len(lines)
        if hidden > 0:
            lines.append(f"+{hidden} جدول دیگر؛ با lookup بگرد")
        return "\n".join(lines)

    def lookup(self, term: str, limit: int = LOOKUP_LIMIT, columns: bool = True) -> str:
        """Match a business term, table purpose, or column name.

        When exactly one table matches and ``columns`` is true, its columns are
        appended. That collapses "lookup then describe_table" into a single model
        turn, which matters far more than the extra tokens: a turn costs seconds,
        a hundred tokens costs almost nothing.
        """
        needle = (term or "").strip().lower()
        if not needle:
            return "error: term is required"

        out: list[str] = []
        matched: dict[str, Table] = {}

        for name, t in self.terms.items():
            if needle in name.lower() or needle in t.sql.lower():
                line = f"#{name}\t{t.sql}"
                if t.note:
                    line += f"\t{t.note}"
                out.append(line)
                if len(out) >= limit:
                    return "\n".join(out)

        # An exact name wins outright. Without this, lookup("VW_Chq") also returns
        # VW_Chq_Return and VW_ChqItems, and the model has no way to prefer the one
        # it actually named.
        exact = [
            t for t in self.tables.values()
            if t.name.lower() == needle or t.short.lower() == needle
        ]
        if not exact:
            exact = [t for t in self.tables.values() if t.name.lower().endswith("." + needle)]

        if exact:
            for table in exact:
                label = table.short if len(exact) == 1 else ".".join(table.name.split(".")[-2:])
                out.append(f"{label}\t{table.purpose or '—'}")
                matched[table.name] = table
        else:
            for table in self.tables.values():
                # Undocumented tables would render as "—": noise, not information.
                if not table.purpose:
                    continue
                haystack = f"{table.short} {table.purpose} {' '.join(table.columns)}".lower()
                if needle in haystack:
                    out.append(f"{table.short}\t{table.purpose}")
                    matched[table.name] = table
                    if len(out) >= limit:
                        break

        if not out:
            for table in self.tables.values():
                for column in table.columns.values():
                    if needle in column.name.lower() or needle in column.description.lower():
                        out.append(f"{table.short}.{column.name}\t{column.render()}")
                        if len(out) >= limit:
                            return "\n".join(out)

        if not out:
            return f"no match for {term!r}; try search_schema for raw metadata"

        result = "\n".join(out)

        if columns and len(matched) == 1:
            table = next(iter(matched.values()))
            if table.columns:
                result += f"\n# {table.short} columns"
                for column in table.columns.values():
                    note = column.render() if column.description else ""
                    result += f"\n{column.name}\t{note}"
                if table.examples:
                    result += "\n# example: " + table.examples[0]
        elif columns and len(matched) > 1:
            names = ", ".join(
                ".".join(t.name.split(".")[-2:]) for t in list(matched.values())[:3]
            )
            result += (
                f"\n# {len(matched)} tables matched ({names}); "
                'call lookup("<schema.table>") to get one table\'s columns'
            )
        return result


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
            col_name: _column(col_name, col_body)
            for col_name, col_body in (body.get("columns") or {}).items()
        }
        catalog.tables[name] = Table(
            name=name,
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
    """Report which live tables and columns still have no description.

    A table counts as described only when it has a non-empty ``purpose``.
    ``build_catalog.py --init`` writes a skeleton with every table already present,
    so counting existence would report 100% on an untouched catalog.

    This is what keeps a catalog alive: run it in CI and the number is visible.
    """
    missing_tables: list[str] = []
    undocumented: list[str] = []
    total_columns = 0

    for name, columns in live.items():
        doc = catalog.table(name)
        if doc is None or not doc.purpose:
            missing_tables.append(name)
            continue
        for column in columns:
            total_columns += 1
            entry = doc.column(column)
            if entry is None or not entry.description:
                undocumented.append(f"{name}.{column}")

    total_tables = len(live) or 1
    described = total_tables - len(missing_tables)
    pct = 100 * described / total_tables

    lines = [f"tables: {described}/{total_tables} described ({pct:.0f}%)"]
    if missing_tables:
        lines.append("undescribed tables: " + ", ".join(sorted(missing_tables)[:15]))
        if len(missing_tables) > 15:
            lines.append(f"  ...and {len(missing_tables) - 15} more")
    lines.append(
        f"columns without description: {len(undocumented)} of {total_columns} "
        f"in described tables"
    )
    for item in sorted(undocumented)[:30]:
        lines.append(f"  - {item}")
    if len(undocumented) > 30:
        lines.append(f"  ...and {len(undocumented) - 30} more")
    return "\n".join(lines)
