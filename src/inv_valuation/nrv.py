"""Lower of cost and net realizable value (NRV) at each period end.

NRV per unit = estimated selling price - costs to complete - costs to sell.
The test runs per item or per category (`policy.nrv_level`). A write-down is
held in a valuation allowance (a contra-inventory account), so the cost
layers and their audit trail stay untouched.

Each period end, per key (SKU or category):

1. Carry the prior allowance forward in proportion to the units still on
   hand. The part for units that left is released against cost of goods
   sold, because the expense was already taken when the write-down was made.
2. Required allowance = max(0, cost - NRV).
3. Policy `reverse`: allowance becomes the required amount. A drop below the
   carried amount is a reversal, credited to the write-down account. It can
   never exceed what was written down, because the allowance never goes
   below zero.
   Policy `no_reversal`: allowance = max(carried, required). The written-down
   amount acts as the new cost basis and is only released when units leave.

Which policy applies depends on the reporting framework and on the cost
method. This tool does not decide that; see the README.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .engine import Result
from .model import ZERO, Dataset, cents


@dataclass
class NRVRow:
    period: str
    key: str
    qty: Decimal
    cost: Decimal
    nrv: Decimal | None
    required: Decimal
    carried: Decimal
    released_to_cogs: Decimal
    writedown: Decimal
    reversal: Decimal
    allowance: Decimal

    @property
    def carrying_value(self) -> Decimal:
        return self.cost - self.allowance


def nrv_test(ds: Dataset, result: Result) -> list[NRVRow]:
    level = ds.policy.nrv_level
    lookup = {(n.period, n.sku): n for n in ds.nrv}
    prior: dict[str, tuple[Decimal, Decimal]] = {}  # key -> (allowance, qty)
    rows: list[NRVRow] = []
    for period in result.periods:
        groups: dict[str, list] = defaultdict(list)
        for s in result.sku_rows(period):
            key = s.sku if level == "item" else ds.items[s.sku].category
            groups[key].append(s)
        for key in sorted(set(groups) | set(prior)):
            members = groups.get(key, [])
            qty = sum((s.ending_qty for s in members), ZERO)
            cost = sum((s.ending for s in members), ZERO)
            nrv_total = ZERO
            tested = False
            for s in members:
                inp = lookup.get((period, s.sku))
                if inp is None or s.ending_qty <= 0:
                    nrv_total += s.ending  # untested members count at cost
                else:
                    tested = True
                    nrv_total += cents(s.ending_qty * inp.unit_nrv)
            prev_allow, prev_qty = prior.get(key, (ZERO, ZERO))
            if prev_allow and prev_qty > 0:
                carried = prev_allow if qty >= prev_qty else cents(prev_allow * max(qty, ZERO) / prev_qty)
            else:
                carried = ZERO
            released = prev_allow - carried
            required = max(ZERO, cost - nrv_total) if tested and qty > 0 else ZERO
            allowance = required if ds.policy.nrv_reversal == "reverse" else max(carried, required)
            change = allowance - carried
            rows.append(
                NRVRow(
                    period=period,
                    key=key,
                    qty=qty,
                    cost=cost,
                    nrv=nrv_total if tested else None,
                    required=required,
                    carried=carried,
                    released_to_cogs=released,
                    writedown=max(change, ZERO),
                    reversal=max(-change, ZERO),
                    allowance=allowance,
                )
            )
            prior[key] = (allowance, qty)
    return rows


def period_totals(rows: list[NRVRow], period: str) -> dict[str, Decimal]:
    sel = [r for r in rows if r.period == period]
    return {
        "writedown": sum((r.writedown for r in sel), ZERO),
        "reversal": sum((r.reversal for r in sel), ZERO),
        "released_to_cogs": sum((r.released_to_cogs for r in sel), ZERO),
        "allowance": sum((r.allowance for r in sel), ZERO),
    }
