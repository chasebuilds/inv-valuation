from __future__ import annotations

import random
from decimal import Decimal

from inv_valuation.loaders import parse_items, parse_landed, parse_movements, parse_nrv, parse_periods, parse_policy, validate
from inv_valuation.model import Dataset

D = Decimal

JAN = [{"name": "Jan", "start": "2026-01-01", "end": "2026-01-31"}]
Q1 = [
    {"name": "Jan", "start": "2026-01-01", "end": "2026-01-31"},
    {"name": "Feb", "start": "2026-02-01", "end": "2026-02-28"},
    {"name": "Mar", "start": "2026-03-01", "end": "2026-03-31"},
]


def make_ds(movements, items=None, periods=None, nrv=None, landed=None, **policy) -> Dataset:
    items = items or [{"sku": "A", "category": "cat1"}]
    return validate(
        Dataset(
            items=parse_items(items),
            movements=parse_movements(movements),
            periods=parse_periods(periods or JAN),
            nrv=parse_nrv(nrv or []),
            landed=parse_landed(landed or []),
            policy=parse_policy(policy),
        )
    )


def mv(mid, date, mtype, qty, sku="A", **kw):
    row = {"id": mid, "date": date, "type": mtype, "sku": sku, "qty": str(qty)}
    row.update({k: str(v) for k, v in kw.items()})
    return row


def random_dataset(seed: int, negative: str = "reject") -> Dataset:
    """Feasible random movements: every outflow names a lot that holds enough stock at that location."""
    rng = random.Random(seed)
    skus = ["A", "B", "C"]
    locs = ["MAIN", "ANNEX"]
    lots: dict[tuple[str, str, str], int] = {}
    issues: list[tuple[str, str, str, int, int]] = []  # id, sku, loc, qty left, month
    rows = []
    n = 0

    def nid(prefix):
        nonlocal n
        n += 1
        return f"{prefix}{n}"

    for sku in skus:
        lot = f"{sku}-0"
        rows.append(mv(nid("O"), "2026-01-01", "opening", 50, sku=sku, unit_cost=f"{rng.randint(300, 900) / 100:.2f}", lot=lot, location="MAIN"))
        lots[(sku, "MAIN", lot)] = 50
    for month in (1, 2, 3):
        for day in range(2, 28, 2):
            date = f"2026-{month:02d}-{day:02d}"
            sku = rng.choice(skus)
            roll = rng.random()
            held = [(k, q) for k, q in lots.items() if k[0] == sku and q > 0]
            if roll < 0.35 or not held:
                loc = rng.choice(locs)
                lot = f"{sku}-{n}"
                qty = rng.randint(5, 60)
                rid = nid("R")
                rows.append(mv(rid, date, "receipt", qty, sku=sku, unit_cost=f"{rng.randint(300, 1200) / 100:.2f}", lot=lot,
                               location=loc, doc=f"PO{month}{day}", weight=f"{rng.randint(1, 9) / 4}"))
                lots[(sku, loc, lot)] = qty
                if rng.random() < 0.2:
                    back = rng.randint(1, qty - 1) if qty > 1 else 1
                    rows.append(mv(nid("V"), date, "return_vendor", back, sku=sku, ref=rid, lot=lot, location=loc))
                    lots[(sku, loc, lot)] -= back
                continue
            (s, loc, lot), q = rng.choice(held)
            if roll < 0.75:
                qty = rng.randint(1, q)
                iid = nid("S")
                rows.append(mv(iid, date, "issue", qty, sku=sku, lot=lot, location=loc, unit_price=f"{rng.randint(900, 2500) / 100:.2f}"))
                lots[(s, loc, lot)] -= qty
                issues.append((iid, sku, loc, qty, month))
            elif roll < 0.85:
                qty = rng.randint(1, q)
                to = "ANNEX" if loc == "MAIN" else "MAIN"
                rows.append(mv(nid("T"), date, "transfer", qty, sku=sku, lot=lot, location=loc, to_location=to))
                lots[(s, loc, lot)] -= qty
                lots[(s, to, lot)] = lots.get((s, to, lot), 0) + qty
            elif roll < 0.92:
                qty = rng.randint(1, max(1, q // 4))
                rows.append(mv(nid("A"), date, "adjustment", -qty, sku=sku, lot=lot, location=loc))
                lots[(s, loc, lot)] -= qty
            else:
                same = [x for x in issues if x[4] == month and x[3] > 0]
                if same:
                    iid, isku, iloc, left, _ = rng.choice(same)
                    back = rng.randint(1, left)
                    ilot = next(r["lot"] for r in rows if r["id"] == iid)
                    rows.append(mv(nid("C"), date, "return_customer", back, sku=isku, ref=iid, lot=ilot, location=iloc))
                    issues[issues.index((iid, isku, iloc, left, month))] = (iid, isku, iloc, left - back, month)
                    lots[(isku, iloc, ilot)] = lots.get((isku, iloc, ilot), 0) + back
                else:
                    rows.append(mv(nid("J"), date, "adjustment", 3, sku=sku, unit_cost="5.00", lot=lot, location=loc))
                    lots[(s, loc, lot)] += 3
    landed = [{"id": "LC1", "doc": rows_doc, "amount": "37.21", "basis": "weight"}
              for rows_doc in sorted({r["doc"] for r in rows if r.get("doc")})[:2]]
    for i, lc in enumerate(landed):
        lc["id"] = f"LC{i + 1}"
    items = [{"sku": s, "category": "even" if s != "B" else "odd"} for s in skus]
    nrv = [{"period": p["name"], "sku": s, "selling_price": f"{rng.randint(400, 1400) / 100:.2f}", "cost_to_sell": "0.50"}
           for p in Q1 for s in skus]
    return make_ds(rows, items=items, periods=Q1, nrv=nrv, landed=landed, negative_inventory=negative)
