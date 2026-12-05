"""Journal entries for receipts, cost of goods sold, adjustments and NRV.

Entries are summarized per period and kind (or per movement with
`detail=True`). Every entry passes through `balance()`, which rounds each
line to cents and posts any leftover difference to the configured rounding
account. Engine amounts are already whole cents, so for engine output the
residue is zero; the rounding line only appears when a caller hands
`balance()` unrounded amounts.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .engine import Result
from .model import ZERO, Dataset, ValuationError, cents
from .nrv import NRVRow


@dataclass
class JELine:
    account: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    memo: str = ""


@dataclass
class Entry:
    id: str
    date: str
    period: str
    kind: str
    memo: str
    lines: list[JELine] = field(default_factory=list)

    @property
    def debits(self) -> Decimal:
        return sum((ln.debit for ln in self.lines), ZERO)

    @property
    def credits(self) -> Decimal:
        return sum((ln.credit for ln in self.lines), ZERO)

    @property
    def balanced(self) -> bool:
        return self.debits == self.credits


def balance(lines: list[tuple[str, Decimal]], rounding_account: str, tolerance: Decimal = Decimal("0.05")) -> list[JELine]:
    """Turn signed (account, amount) pairs into a balanced entry.

    Positive amounts are debits, negative are credits. Lines are rounded to
    cents; a residue up to `tolerance` goes to `rounding_account`. A bigger
    gap means the entry was built wrong, so it raises instead of hiding it.
    """
    out: list[JELine] = []
    net = ZERO
    for account, amount in lines:
        amt = cents(amount)
        if amt == 0:
            continue
        net += amt
        out.append(JELine(account, debit=amt) if amt > 0 else JELine(account, credit=-amt))
    if net:
        if abs(net) > tolerance:
            raise ValuationError(f"entry out of balance by {net}, more than the rounding tolerance {tolerance}")
        out.append(
            JELine(rounding_account, debit=-net, memo="rounding residue")
            if net < 0
            else JELine(rounding_account, credit=net, memo="rounding residue")
        )
    return out


SUMMARY_MEMO = {"receipts": "Receipts and returns to vendor", "cogs": "Cost of goods sold net of customer returns",
                "adjustments": "Inventory count adjustments"}


def build_entries(ds: Dataset, result: Result, nrv_rows: list[NRVRow] | None = None, detail: bool = False) -> list[Entry]:
    acct = ds.policy.accounts
    inv, ap, landed_acct = acct["inventory"], acct["ap"], acct["landed"]
    cogs, shrink, wd, allow = acct["cogs"], acct["shrink"], acct["writedown"], acct["allowance"]
    by_id = {m.id: m for m in ds.movements}
    ends = {p.name: p.end.isoformat() for p in ds.periods}

    # (group key) -> list of signed lines
    groups: dict[tuple, list[tuple[str, Decimal]]] = defaultdict(list)
    meta: dict[tuple, tuple[str, str, str]] = {}

    def post(ev, kind: str, lines: list[tuple[str, Decimal]], memo: str) -> None:
        key = (ev.period, kind, ev.movement_id if detail else "")
        groups[key].extend(lines)
        date = ev.date.isoformat() if detail else ends[ev.period]
        summary = f"{SUMMARY_MEMO[kind]}, {ev.period} summary"
        meta.setdefault(key, (date, memo if detail else summary, ev.period))

    for ev in result.events:
        c = ev.cost
        if ev.kind == "purchase":
            landed = by_id[ev.movement_id].landed
            post(ev, "receipts", [(inv, c), (ap, -(c - landed)), (landed_acct, -landed)], f"Receipt {ev.movement_id}")
        elif ev.kind == "rtv":
            post(ev, "receipts", [(ap, c), (inv, -c)], f"Return to vendor {ev.movement_id}")
        elif ev.kind in ("cogs", "trueup", "periodic_cogs"):
            post(ev, "cogs", [(cogs, c), (inv, -c)], f"Cost of goods sold {ev.movement_id}")
        elif ev.kind == "customer_return":
            post(ev, "cogs", [(inv, c), (cogs, -c)], f"Customer return {ev.movement_id}")
        elif ev.kind == "shrink":
            post(ev, "adjustments", [(shrink, c), (inv, -c)], f"Inventory adjustment {ev.movement_id}")
        elif ev.kind == "adj_in":
            post(ev, "adjustments", [(inv, c), (shrink, -c)], f"Inventory adjustment {ev.movement_id}")

    for r in nrv_rows or []:
        key = (r.period, "writedowns", "")
        meta.setdefault(key, (ends[r.period], f"Lower of cost and NRV, {r.period}", r.period))
        if r.writedown:
            groups[key] += [(wd, r.writedown), (allow, -r.writedown)]
        if r.reversal:
            groups[key] += [(allow, r.reversal), (wd, -r.reversal)]
        if r.released_to_cogs:
            groups[key] += [(allow, r.released_to_cogs), (cogs, -r.released_to_cogs)]

    order = {"receipts": 0, "cogs": 1, "adjustments": 2, "writedowns": 3}
    period_idx = {p.name: i for i, p in enumerate(ds.periods)}
    entries: list[Entry] = []
    for n, key in enumerate(sorted(groups, key=lambda k: (period_idx[k[0]], meta[k][0], order[k[1]], k[2])), start=1):
        period, kind, _ = key
        net: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for account, amount in groups[key]:
            net[account] += amount
        lines = balance(list(net.items()), ds.policy.rounding_account)
        if not lines:
            continue
        date, memo, _ = meta[key]
        entries.append(Entry(f"JE{n:04d}", date, period, kind, memo, lines))
    return entries


def trial_balance(entries: list[Entry]) -> dict[str, Decimal]:
    tb: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for e in entries:
        for ln in e.lines:
            tb[ln.account] += ln.debit - ln.credit
    return dict(sorted(tb.items()))
