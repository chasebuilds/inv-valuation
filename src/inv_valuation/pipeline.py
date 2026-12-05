"""Run everything once and hand the reports what they need."""

from __future__ import annotations

from dataclasses import dataclass

from . import reports as rp
from .engine import Result, run, run_all
from .journal import Entry, build_entries
from .landed import Allocation, allocate
from .model import METHODS, Dataset, ValuationError
from .nrv import NRVRow, nrv_test


@dataclass
class Bundle:
    ds: Dataset
    method: str
    result: Result
    results: dict[str, Result]
    nrv_rows: list[NRVRow]
    entries: list[Entry]
    allocations: list[Allocation]
    skipped: dict[str, str]

    @property
    def last_period(self) -> str:
        return self.result.periods[-1]


def build(ds: Dataset, method: str | None = None, compare: bool = True, detail: bool = False) -> Bundle:
    method = method or ds.method
    if method not in METHODS:
        raise ValuationError(f"unknown method {method!r}; choose from {', '.join(METHODS)}")
    result = run(ds, method)
    skipped: dict[str, str] = {}
    results = run_all(ds, skipped=skipped) if compare else {}
    results[method] = result
    results = {m: results[m] for m in METHODS if m in results}
    nrv_rows = nrv_test(ds, result)
    entries = build_entries(ds, result, nrv_rows, detail=detail)
    allocations = allocate(ds.movements, ds.landed)
    return Bundle(ds, method, result, results, nrv_rows, entries, allocations, skipped)


def tables_for(command: str, b: Bundle, period: str | None = None, audit: bool = False) -> list[rp.Table]:
    period = period or b.last_period
    if period not in b.result.periods:
        raise ValuationError(f"unknown period {period!r}; have {', '.join(b.result.periods)}")
    ds, r = b.ds, b.result
    if command == "value":
        out = [rp.ending_by_sku(ds, r, period), rp.ending_inventory(ds, r, period)]
        if b.allocations:
            out.append(rp.landed_table(b.allocations))
        return out
    if command == "cogs":
        out = [rp.cogs_by_period(r), rp.gross_margin(ds, r, period), rp.turnover(ds, r)]
        if audit:
            out.append(rp.consumption_audit(r))
        return out
    if command in ("compare", "demo"):
        out = [*(rp.method_comparison(b.results, p) for p in r.periods), rp.reconciliation(b.results), rp.lifo_reserve(b.results)]
        if b.skipped:
            out.append(rp.Table("skipped", "Methods left out of the comparison", ["method", "reason"],
                                [[rp.METHOD_LABELS[m], why] for m, why in b.skipped.items()]))
        return out
    if command == "nrv":
        return [rp.nrv_table(b.nrv_rows, ds)]
    if command == "entries":
        return [rp.entries_table(b.entries)]
    raise ValuationError(f"unknown command {command!r}")
