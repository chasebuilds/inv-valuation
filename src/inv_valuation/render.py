"""Render report tables as text, CSV, JSON or Markdown."""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal

from .reports import Table


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def to_text(tables: list[Table]) -> str:
    out = []
    for t in tables:
        rows = [[cell(v) for v in r] for r in t.rows]
        widths = [max([len(c)] + [len(r[i]) for r in rows]) for i, c in enumerate(t.columns)]
        numeric = [all(_numeric(r[i]) for r in rows if r[i]) and any(r[i] for r in rows) for i in range(len(t.columns))]

        def line(vals, widths=widths, numeric=numeric):
            return "  ".join(v.rjust(w) if n else v.ljust(w) for v, w, n in zip(vals, widths, numeric, strict=True)).rstrip()

        out.append(t.title)
        out.append("=" * len(t.title))
        out.append(line(t.columns))
        out.append(line(["-" * w for w in widths]))
        out.extend(line(r) for r in rows)
        if t.note:
            out.append(f"Note: {t.note}")
        out.append("")
    return "\n".join(out)


def _numeric(s: str) -> bool:
    try:
        Decimal(s)
        return True
    except Exception:
        return False


def to_csv(tables: list[Table]) -> str:
    """One section per table: a title row, a header row, the data, a blank row."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for i, t in enumerate(tables):
        if len(tables) > 1:
            w.writerow([f"# {t.title}"])
        w.writerow(t.columns)
        w.writerows([[cell(v) for v in r] for r in t.rows])
        if i < len(tables) - 1:
            w.writerow([])
    return buf.getvalue()


def to_json(tables: list[Table], meta: dict | None = None) -> str:
    def conv(v):
        if isinstance(v, Decimal):
            return format(v, "f")
        return v

    doc = {
        "meta": meta or {},
        "tables": {
            t.key: {"title": t.title, "note": t.note, "rows": [{c: conv(v) for c, v in zip(t.columns, r, strict=True)} for r in t.rows]}
            for t in tables
        },
    }
    return json.dumps(doc, indent=2)


def to_markdown(tables: list[Table]) -> str:
    out = []
    for t in tables:
        out.append(f"## {t.title}\n")
        out.append("| " + " | ".join(t.columns) + " |")
        out.append("|" + "|".join("---" for _ in t.columns) + "|")
        for r in t.rows:
            out.append("| " + " | ".join(cell(v).replace("|", "\\|") for v in r) + " |")
        if t.note:
            out.append(f"\n{t.note}")
        out.append("")
    return "\n".join(out)
