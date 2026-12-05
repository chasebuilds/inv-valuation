"""Read items, movements, periods, NRV inputs and landed-cost charges.

Two shapes are accepted:

* a project TOML file with `[policy]`, `[accounts]`, optional `[files]`
  (CSV paths relative to the TOML file) and optional inline tables
  `[[items]]`, `[[movements]]`, `[[periods]]`, `[[nrv]]`, `[[landed_costs]]`;
* plain CSV files passed one by one.
"""

from __future__ import annotations

import csv
import datetime as dt
import itertools
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path

from .model import (
    MOVEMENT_TYPES,
    Dataset,
    Item,
    LandedCharge,
    Movement,
    NRVInput,
    Period,
    Policy,
    ValuationError,
    dec,
    opt_dec,
)


def _s(row: Mapping, key: str, default: str = "") -> str:
    value = row.get(key)
    return default if value is None else str(value).strip() or default


def _date(value, what: str) -> dt.date:
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValuationError(f"bad date for {what}: {value!r} (use YYYY-MM-DD)") from exc


def read_csv(path: str | Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def parse_items(rows: Iterable[Mapping]) -> dict[str, Item]:
    items: dict[str, Item] = {}
    for row in rows:
        sku = _s(row, "sku")
        if not sku:
            raise ValuationError("item row without sku")
        if sku in items:
            raise ValuationError(f"duplicate item {sku}")
        items[sku] = Item(sku, _s(row, "description"), _s(row, "uom", "ea"), _s(row, "category", "general"))
    return items


def parse_movements(rows: Iterable[Mapping]) -> list[Movement]:
    out: list[Movement] = []
    seen: set[str] = set()
    for seq, row in enumerate(rows):
        mid = _s(row, "id") or f"M{seq + 1}"
        if mid in seen:
            raise ValuationError(f"duplicate movement id {mid}")
        seen.add(mid)
        mtype = _s(row, "type").lower()
        if mtype not in MOVEMENT_TYPES:
            raise ValuationError(f"movement {mid}: unknown type {mtype!r}")
        qty = dec(row.get("qty"), f"qty of {mid}")
        if mtype != "adjustment" and qty <= 0:
            raise ValuationError(f"movement {mid}: qty must be positive (adjustments may be negative)")
        if mtype == "adjustment" and qty == 0:
            raise ValuationError(f"movement {mid}: adjustment qty cannot be zero")
        m = Movement(
            id=mid,
            date=_date(row.get("date"), f"movement {mid}"),
            type=mtype,
            sku=_s(row, "sku"),
            qty=qty,
            unit_cost=opt_dec(row.get("unit_cost"), f"unit_cost of {mid}"),
            unit_price=opt_dec(row.get("unit_price"), f"unit_price of {mid}"),
            location=_s(row, "location", "MAIN"),
            to_location=_s(row, "to_location"),
            ref=_s(row, "ref"),
            lot=_s(row, "lot"),
            doc=_s(row, "doc"),
            weight=opt_dec(row.get("weight"), f"weight of {mid}"),
            seq=seq,
        )
        if mtype in ("opening", "receipt") and m.unit_cost is None:
            raise ValuationError(f"movement {mid}: {mtype} needs unit_cost")
        if mtype == "adjustment" and qty > 0 and m.unit_cost is None:
            raise ValuationError(f"movement {mid}: a positive adjustment needs unit_cost")
        if mtype == "transfer" and not m.to_location:
            raise ValuationError(f"movement {mid}: transfer needs to_location")
        if mtype in ("return_vendor", "return_customer") and not m.ref:
            raise ValuationError(f"movement {mid}: {mtype} needs ref (the original receipt or issue id)")
        out.append(m)
    return out


def parse_periods(rows: Iterable[Mapping]) -> list[Period]:
    periods = [
        Period(_s(r, "name"), _date(r.get("start"), "period start"), _date(r.get("end"), "period end")) for r in rows
    ]
    periods.sort(key=lambda p: p.start)
    for p in periods:
        if p.end < p.start:
            raise ValuationError(f"period {p.name} ends before it starts")
    for a, b in itertools.pairwise(periods):
        if b.start <= a.end:
            raise ValuationError(f"periods {a.name} and {b.name} overlap")
    if len({p.name for p in periods}) != len(periods):
        raise ValuationError("period names must be unique")
    return periods


def parse_nrv(rows: Iterable[Mapping]) -> list[NRVInput]:
    return [
        NRVInput(
            period=_s(r, "period"),
            sku=_s(r, "sku"),
            selling_price=dec(r.get("selling_price"), "selling_price"),
            cost_to_complete=opt_dec(r.get("cost_to_complete"), "cost_to_complete") or dec("0"),
            cost_to_sell=opt_dec(r.get("cost_to_sell"), "cost_to_sell") or dec("0"),
        )
        for r in rows
    ]


def parse_landed(rows: Iterable[Mapping]) -> list[LandedCharge]:
    out = []
    for i, r in enumerate(rows):
        basis = _s(r, "basis", "value").lower()
        if basis not in ("value", "quantity", "weight"):
            raise ValuationError(f"landed cost basis must be value, quantity or weight, got {basis!r}")
        out.append(
            LandedCharge(
                id=_s(r, "id") or f"LC{i + 1}",
                doc=_s(r, "doc"),
                amount=dec(r.get("amount"), "landed cost amount"),
                basis=basis,
                kind=_s(r, "kind", "freight"),
            )
        )
    return out


def parse_policy(data: Mapping | None) -> Policy:
    data = dict(data or {})
    policy = Policy()
    for key in ("negative_inventory", "nrv_level", "nrv_reversal", "rounding_account"):
        if key in data:
            setattr(policy, key, str(data[key]))
    if "accounts" in data:
        policy.accounts.update({k: str(v) for k, v in data["accounts"].items()})
    policy.validate()
    return policy


def validate(ds: Dataset) -> Dataset:
    for m in ds.movements:
        if m.sku not in ds.items:
            raise ValuationError(f"movement {m.id}: unknown sku {m.sku!r}")
        ds.period_of(m.date)
    names = {p.name for p in ds.periods}
    for n in ds.nrv:
        if n.period not in names:
            raise ValuationError(f"NRV row for {n.sku}: unknown period {n.period!r}")
        if n.sku not in ds.items:
            raise ValuationError(f"NRV row: unknown sku {n.sku!r}")
    if not ds.periods:
        raise ValuationError("at least one period is required")
    return ds


def load_project(path: str | Path) -> Dataset:
    path = Path(path)
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    base = path.parent
    files = data.get("files", {})

    def rows(key: str, file_key: str) -> list[Mapping]:
        found = list(data.get(key, []))
        if file_key in files:
            found += read_csv(base / files[file_key])
        return found

    policy_data = dict(data.get("policy", {}))
    if "accounts" in data:
        policy_data["accounts"] = data["accounts"]
    ds = Dataset(
        items=parse_items(rows("items", "items")),
        movements=parse_movements(rows("movements", "movements")),
        periods=parse_periods(rows("periods", "periods")),
        nrv=parse_nrv(rows("nrv", "nrv")),
        landed=parse_landed(rows("landed_costs", "landed_costs")),
        policy=parse_policy(policy_data),
        company=str(data.get("company", "Example company")),
        method=str(data.get("method", "fifo")),
    )
    return validate(ds)


def load_csvs(
    items: str | Path,
    movements: str | Path,
    periods: str | Path,
    nrv: str | Path | None = None,
    landed: str | Path | None = None,
    policy: Policy | None = None,
) -> Dataset:
    ds = Dataset(
        items=parse_items(read_csv(items)),
        movements=parse_movements(read_csv(movements)),
        periods=parse_periods(read_csv(periods)),
        nrv=parse_nrv(read_csv(nrv)) if nrv else [],
        landed=parse_landed(read_csv(landed)) if landed else [],
        policy=policy or Policy(),
    )
    return validate(ds)
