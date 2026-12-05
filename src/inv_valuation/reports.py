"""Report tables built from engine results.

Every report is a `Table` (title, columns, rows) so one set of renderers can
print it as text, CSV, JSON, Markdown or HTML.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from .engine import Result
from .journal import Entry
from .landed import Allocation
from .model import METHOD_LABELS, ZERO, Dataset, cents
from .nrv import NRVRow

PCT = Decimal("0.1")


@dataclass
class Table:
    key: str
    title: str
    columns: list[str]
    rows: list[list] = field(default_factory=list)
    note: str = ""


def _ratio(a: Decimal, b: Decimal, q: Decimal = Decimal("0.01")) -> Decimal | None:
    return (a / b).quantize(q) if b else None


def ending_inventory(ds: Dataset, result: Result, period: str) -> Table:
    t = Table("ending", f"Ending inventory by SKU, location and layer, {period} ({METHOD_LABELS[result.method]})",
              ["sku", "category", "location", "layer", "source", "layer_date", "lot", "qty", "unit_cost", "cost", "status"])
    layers = sorted(result.ending_layers[period], key=lambda x: (x.sku, x.location, x.date, x.id))
    for lay in layers:
        t.rows.append([lay.sku, ds.items[lay.sku].category, lay.location, lay.id, lay.source, lay.date.isoformat(),
                       lay.lot, lay.qty, lay.unit_cost.quantize(Decimal("0.0001")), lay.cost,
                       "pending true-up" if lay.pending else ""])
    t.rows.append(["TOTAL", "", "", "", "", "", "", sum((x.qty for x in layers), ZERO), "", sum((x.cost for x in layers), ZERO), ""])
    return t


def ending_by_sku(ds: Dataset, result: Result, period: str) -> Table:
    t = Table("ending_sku", f"Ending inventory by SKU, {period} ({METHOD_LABELS[result.method]})",
              ["sku", "description", "uom", "category", "qty", "cost", "avg_unit_cost"])
    for s in result.sku_rows(period):
        it = ds.items[s.sku]
        t.rows.append([s.sku, it.description, it.uom, it.category, s.ending_qty, s.ending,
                       _ratio(s.ending, s.ending_qty, Decimal("0.0001"))])
    t.rows.append(["TOTAL", "", "", "", "", result.period_total(period, "ending"), ""])
    return t


def cogs_by_period(result: Result) -> Table:
    t = Table("cogs", f"Cost of goods sold by period ({METHOD_LABELS[result.method]})",
              ["period", "beginning", "purchases", "adjustments_in", "cogs", "shrinkage", "ending", "identity_check"],
              note="identity_check = beginning + purchases + adjustments_in - cogs - shrinkage - ending (always 0.00)")
    for p in result.periods:
        v = {a: result.period_total(p, a) for a in ("beginning", "purchases", "adjustments_in", "cogs", "shrinkage", "ending")}
        check = v["beginning"] + v["purchases"] + v["adjustments_in"] - v["cogs"] - v["shrinkage"] - v["ending"]
        t.rows.append([p, *v.values(), check])
    return t


def gross_margin(ds: Dataset, result: Result, period: str) -> Table:
    t = Table("margin", f"Gross margin by SKU, {period} ({METHOD_LABELS[result.method]})",
              ["sku", "category", "units_sold", "revenue", "cogs", "gross_margin", "margin_pct"])
    tr = tc = ZERO
    for s in result.sku_rows(period):
        if not s.cogs_qty and not s.revenue:
            continue
        gm = s.revenue - s.cogs
        tr += s.revenue
        tc += s.cogs
        t.rows.append([s.sku, ds.items[s.sku].category, s.cogs_qty, s.revenue, s.cogs, gm,
                       _ratio(gm * 100, s.revenue, PCT)])
    t.rows.append(["TOTAL", "", "", tr, tc, tr - tc, _ratio((tr - tc) * 100, tr, PCT)])
    return t


def method_comparison(results: dict[str, Result], period: str) -> Table:
    t = Table("compare", f"Method comparison, {period} (same movements under each method)",
              ["method", "ending_inventory", "cogs", "shrinkage", "revenue", "gross_margin", "ending_vs_fifo"],
              note="Periodic methods cannot separate shrinkage from sales, so their cogs includes it.")
    base = results["fifo"].period_total(period, "ending") if "fifo" in results else None
    for method, r in results.items():
        end, cogs = r.period_total(period, "ending"), r.period_total(period, "cogs")
        rev = r.period_total(period, "revenue")
        t.rows.append([METHOD_LABELS[method], end, cogs, r.period_total(period, "shrinkage"), rev, rev - cogs,
                       end - base if base is not None else ""])
    return t


RECON_PAIRS = (("fifo", "fifo_periodic"), ("lifo_perpetual", "lifo_periodic"), ("moving_average", "weighted_average_periodic"))
RECON_WHY = {
    "fifo": "FIFO matches period-end FIFO for one location with no returns. Gaps come from per-location layers, customer returns re-entering at their original cost, and cent rounding on split layers.",
    "lifo_perpetual": "Perpetual LIFO takes the newest layer at the moment of each sale; periodic LIFO takes the newest layers of the whole period, including ones bought after the sale.",
    "moving_average": "The moving average is recomputed at every receipt; the periodic average pools the whole period.",
}


def reconciliation(results: dict[str, Result]) -> Table:
    t = Table("recon", "Perpetual vs periodic reconciliation",
              ["pair", "period", "perpetual_cost_out", "periodic_cost_out", "difference", "perpetual_ending", "periodic_ending",
               "ending_difference", "inflows_match", "why"],
              note="cost_out = cogs + shrinkage. Purchases and adjustments in are the same on both sides, so within a period the cost-out difference equals the change in the ending difference.")
    for perp, peri in RECON_PAIRS:
        if perp not in results or peri not in results:
            continue
        a, b = results[perp], results[peri]
        for p in a.periods:
            ca = a.period_total(p, "cogs") + a.period_total(p, "shrinkage")
            cb = b.period_total(p, "cogs")
            ea, eb = a.period_total(p, "ending"), b.period_total(p, "ending")
            ga = sum((s.purchases + s.adjustments_in for s in a.sku_rows(p)), ZERO)
            gb = sum((s.purchases + s.adjustments_in for s in b.sku_rows(p)), ZERO)
            t.rows.append([f"{METHOD_LABELS[perp]} vs {METHOD_LABELS[peri]}", p, ca, cb, ca - cb, ea, eb, ea - eb,
                           "yes" if ga == gb else f"no ({ga - gb})", RECON_WHY[perp]])
    return t


def turnover(ds: Dataset, result: Result) -> Table:
    t = Table("turnover", f"Inventory turnover and days on hand ({METHOD_LABELS[result.method]})",
              ["period", "sku", "cost_out", "avg_inventory", "turnover", "days_on_hand"],
              note="turnover = (cogs + shrinkage) / ((beginning + ending) / 2); days on hand = days in period / turnover.")
    days = {p.name: p.days for p in ds.periods}
    for p in result.periods:
        rows = result.sku_rows(p)
        for label, sel in [*[(s.sku, [s]) for s in rows], ("ALL", rows)]:
            out = sum((s.cost_out for s in sel), ZERO)
            avg = cents(sum((s.beginning + s.ending for s in sel), ZERO) / 2)
            turn = _ratio(out, avg)
            dsoh = (Decimal(days[p]) / turn).quantize(PCT) if turn else None
            t.rows.append([p, label, out, avg, turn, dsoh])
    return t


def lifo_reserve(results: dict[str, Result]) -> Table:
    t = Table("lifo_reserve", "LIFO reserve (FIFO ending inventory minus LIFO ending inventory)",
              ["period", "fifo_ending", "lifo_perpetual_ending", "reserve_perpetual", "lifo_periodic_ending",
               "reserve_periodic", "change_in_periodic_reserve"])
    if "fifo" not in results:
        return t
    prev = ZERO
    for p in results["fifo"].periods:
        f = results["fifo"].period_total(p, "ending")
        lp = results["lifo_perpetual"].period_total(p, "ending") if "lifo_perpetual" in results else None
        lq = results["lifo_periodic"].period_total(p, "ending") if "lifo_periodic" in results else None
        rq = f - lq if lq is not None else None
        t.rows.append([p, f, lp, f - lp if lp is not None else None, lq, rq, rq - prev if rq is not None else None])
        prev = rq or ZERO
    return t


def nrv_table(rows: list[NRVRow], ds: Dataset) -> Table:
    pol = ds.policy
    t = Table("nrv", f"Lower of cost and NRV (level: {pol.nrv_level}, reversal policy: {pol.nrv_reversal})",
              ["period", "key", "qty", "cost", "nrv", "required", "carried", "released_to_cogs", "writedown", "reversal",
               "allowance", "carrying_value"],
              note="nrv is blank where no NRV input was given; untested stock is carried at cost.")
    for r in rows:
        t.rows.append([r.period, r.key, r.qty, r.cost, r.nrv, r.required, r.carried, r.released_to_cogs, r.writedown,
                       r.reversal, r.allowance, r.carrying_value])
    return t


def consumption_audit(result: Result) -> Table:
    t = Table("audit", f"Layer consumption audit trail ({METHOD_LABELS[result.method]})",
              ["movement", "date", "kind", "sku", "location", "layer", "layer_source", "layer_date", "lot", "qty", "cost", "note"])
    for ev in result.events:
        if ev.draws:
            for d in ev.draws:
                t.rows.append([ev.movement_id, ev.date.isoformat(), ev.kind, ev.sku, ev.location, d.layer_id, d.source,
                               d.layer_date.isoformat(), d.lot, d.qty, d.cost, "pending, provisional cost" if d.pending else ev.note])
        elif ev.kind in ("trueup", "customer_return", "periodic_cogs"):
            t.rows.append([ev.movement_id, ev.date.isoformat(), ev.kind, ev.sku, ev.location, "", "", "", "", ev.qty, ev.cost, ev.note])
    return t


def landed_table(allocs: list[Allocation]) -> Table:
    t = Table("landed", "Landed cost allocation", ["charge", "receipt_line", "basis", "basis_amount", "allocated"])
    for a in allocs:
        t.rows.append([a.charge_id, a.movement_id, a.basis, a.weight, a.amount])
    return t


def entries_table(entries: list[Entry]) -> Table:
    t = Table("entries", "Journal entries", ["entry", "date", "period", "kind", "account", "debit", "credit", "memo"])
    for e in entries:
        for ln in e.lines:
            t.rows.append([e.id, e.date, e.period, e.kind, ln.account, ln.debit or "", ln.credit or "", ln.memo or e.memo])
    td = sum((e.debits for e in entries), ZERO)
    tc = sum((e.credits for e in entries), ZERO)
    t.rows.append(["TOTAL", "", "", "", "", td, tc, "balanced" if td == tc else "OUT OF BALANCE"])
    return t
