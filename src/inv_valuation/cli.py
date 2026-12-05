"""Command line: value, cogs, compare, nrv, entries, demo."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .demo import demo_dataset, write_demo
from .html_report import render_html
from .loaders import load_csvs, load_project
from .model import METHODS, Dataset, ValuationError
from .pipeline import build, tables_for
from .render import to_csv, to_json, to_markdown, to_text

FORMATS = ("text", "csv", "json", "md", "html")
START_VIEW = {"value": "layers", "cogs": "entries", "compare": "compare", "nrv": "nrv", "entries": "entries", "demo": "overview"}


def _add_common(p: argparse.ArgumentParser, inputs: bool = True) -> None:
    if inputs:
        src = p.add_argument_group("input (a project TOML, or CSV files)")
        src.add_argument("--project", help="project TOML (policy, accounts, CSV paths or inline tables)")
        src.add_argument("--items", help="items CSV: sku, description, uom, category")
        src.add_argument("--movements", help="movements CSV")
        src.add_argument("--periods", help="periods CSV: name, start, end")
        src.add_argument("--nrv", help="NRV inputs CSV: period, sku, selling_price, cost_to_complete, cost_to_sell")
        src.add_argument("--landed", help="landed cost CSV: id, doc, amount, basis, kind")
    p.add_argument("--method", choices=METHODS, help="cost flow method (default: the project's, else fifo)")
    p.add_argument("--period", help="period to report (default: the last one)")
    p.add_argument("--format", choices=FORMATS, default="text")
    p.add_argument("-o", "--output", help="write to this file instead of stdout")
    pol = p.add_argument_group("policy overrides")
    pol.add_argument("--negative", choices=("reject", "allow"), help="negative inventory policy")
    pol.add_argument("--nrv-level", choices=("item", "category"))
    pol.add_argument("--nrv-reversal", choices=("reverse", "no_reversal"))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="inv-valuation", description="Inventory valuation engine: FIFO, LIFO, averages, specific ID, NRV, journal entries.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("value", help="ending inventory by SKU, location and layer")
    _add_common(p)
    p = sub.add_parser("cogs", help="cost of goods sold by period, gross margin, turnover")
    _add_common(p)
    p.add_argument("--audit", action="store_true", help="add the layer consumption audit trail")
    p = sub.add_parser("compare", help="every method side by side, perpetual vs periodic, LIFO reserve")
    _add_common(p)
    p = sub.add_parser("nrv", help="lower of cost and net realizable value")
    _add_common(p)
    p = sub.add_parser("entries", help="journal entries")
    _add_common(p)
    p.add_argument("--detail", action="store_true", help="one entry per movement instead of per period")
    p = sub.add_parser("demo", help="run the built-in synthetic dataset")
    _add_common(p, inputs=False)
    p.add_argument("--write-data", metavar="DIR", help="also write the demo CSV/TOML files to DIR")
    return ap


def load(args) -> Dataset:
    if args.command == "demo":
        return demo_dataset()
    if args.project:
        return load_project(args.project)
    if args.items and args.movements and args.periods:
        return load_csvs(args.items, args.movements, args.periods, args.nrv, args.landed)
    raise ValuationError("give --project, or --items, --movements and --periods")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        ds = load(args)
        for opt, attr in (("negative", "negative_inventory"), ("nrv_level", "nrv_level"), ("nrv_reversal", "nrv_reversal")):
            if getattr(args, opt):
                setattr(ds.policy, attr, getattr(args, opt))
        if args.command == "demo" and args.write_data:
            for path in write_demo(args.write_data):
                print(f"wrote {path}", file=sys.stderr)
        bundle = build(ds, args.method, detail=getattr(args, "detail", False))
        if args.format == "html":
            text = render_html(bundle, START_VIEW[args.command])
        else:
            tables = tables_for(args.command, bundle, args.period, audit=getattr(args, "audit", False))
            meta = {"company": ds.company, "method": bundle.method, "command": args.command,
                    "policy": {"negative_inventory": ds.policy.negative_inventory, "nrv_level": ds.policy.nrv_level,
                               "nrv_reversal": ds.policy.nrv_reversal}}
            text = {"text": to_text, "csv": to_csv, "md": to_markdown}.get(args.format, lambda t: to_json(t, meta))(tables)
    except ValuationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
