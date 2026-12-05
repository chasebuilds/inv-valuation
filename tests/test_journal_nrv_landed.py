from decimal import Decimal

import pytest

from helpers import Q1, D, make_ds, mv
from inv_valuation.demo import demo_dataset
from inv_valuation.engine import run
from inv_valuation.journal import balance, build_entries, trial_balance
from inv_valuation.landed import allocate, split_cents
from inv_valuation.model import LandedCharge, ValuationError
from inv_valuation.nrv import nrv_test, period_totals

# journal ------------------------------------------------------------------


def test_balance_posts_rounding_residue():
    # 10.005 rounds to 10.01 twice: 20.02 of debits against 20.00 of credits
    lines = balance([("COGS", D("10.005")), ("COGS2", D("10.005")), ("Inventory", D("-20.00"))], "Rounding")
    assert sum(ln.debit for ln in lines) == sum(ln.credit for ln in lines) == D("20.02")
    (rounding,) = [ln for ln in lines if ln.account == "Rounding"]
    assert (rounding.credit, rounding.memo) == (D("0.02"), "rounding residue")


def test_balance_residue_side():
    lines = balance([("A", D("1.005")), ("B", D("-1.004"))], "R")  # 1.01 vs 1.00
    r = next(ln for ln in lines if ln.account == "R")
    assert r.credit == D("0.01")


def test_balance_refuses_real_imbalance():
    with pytest.raises(ValuationError, match="out of balance"):
        balance([("A", D(10)), ("B", D(-9))], "R")


def test_balance_drops_zero_lines():
    assert balance([("A", D(0)), ("B", D("0.001"))], "R") == []


def test_demo_entries_balance_and_tie_out():
    ds = demo_dataset()
    r = run(ds, "fifo")
    rows = nrv_test(ds, r)
    entries = build_entries(ds, r, rows)
    assert all(e.balanced for e in entries)
    tb = trial_balance(entries)
    acct = ds.policy.accounts
    assert tb[acct["inventory"]] == r.period_total("2026-03", "ending") - r.period_total("2026-01", "beginning")
    assert -tb[acct["ap"]] - tb[acct["landed"]] == sum(r.period_total(p, "purchases") for p in r.periods)
    assert -tb[acct["landed"]] == D("186.00") + D("312.40") + D("140.00") + D("95.00")
    assert tb[acct["cogs"]] == sum(r.period_total(p, "cogs") for p in r.periods) - sum(x.released_to_cogs for x in rows)


def test_detail_entries_one_per_movement():
    ds = demo_dataset()
    entries = build_entries(ds, run(ds, "fifo"), detail=True)
    ids = {e.memo.split()[-1] for e in entries if e.kind == "receipts"}
    assert {"R1", "R2", "RV1"} <= ids
    assert all(e.balanced for e in entries)


def test_periodic_entries_post_one_cogs_line_per_sku_period():
    ds = demo_dataset()
    r = run(ds, "lifo_periodic")
    entries = build_entries(ds, r)
    cogs = [e for e in entries if e.kind == "cogs"]
    assert len(cogs) == 3
    assert sum(e.debits for e in cogs) == sum(r.period_total(p, "cogs") for p in r.periods)


def test_custom_accounts_and_rounding_account():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 1, unit_cost="2")], accounts={"inventory": "14000 Stock"})
    (entry,) = build_entries(ds, run(ds, "fifo"))
    assert entry.lines[0].account == "14000 Stock"


# NRV ----------------------------------------------------------------------


def test_nrv_no_input_means_no_writedown():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 1, unit_cost="2")])
    (row,) = nrv_test(ds, run(ds, "fifo"))
    assert row.nrv is None and row.writedown == 0


def test_nrv_uses_costs_to_complete():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 4, unit_cost="10")],
                 nrv=[{"period": "Jan", "sku": "A", "selling_price": "12", "cost_to_complete": "2.50", "cost_to_sell": "1"}])
    (row,) = nrv_test(ds, run(ds, "fifo"))
    assert row.writedown == 4 * D(10) - 4 * (D(12) - D("2.50") - D(1))


def nrv_sale_ds(policy):
    rows = [mv("R1", "2026-01-02", "receipt", 10, unit_cost="10"), mv("S1", "2026-02-10", "issue", 6)]
    nrv = [{"period": "Jan", "sku": "A", "selling_price": "8"}, {"period": "Feb", "sku": "A", "selling_price": "8"}]
    return make_ds(rows, periods=Q1[:2], nrv=nrv, nrv_reversal=policy)


@pytest.mark.parametrize("policy", ["reverse", "no_reversal"])
def test_nrv_release_on_sale(policy):
    ds = nrv_sale_ds(policy)
    jan, feb = nrv_test(ds, run(ds, "fifo"))
    assert jan.writedown == D(20)
    # 6 of 10 units left, so 60% of the allowance is released against cost of goods sold
    assert feb.released_to_cogs == D(12) and feb.carried == D(8)
    assert feb.allowance == D(8) and feb.writedown == 0 and feb.reversal == 0


def test_nrv_period_totals():
    ds = demo_dataset()
    rows = nrv_test(ds, run(ds, "fifo"))
    assert period_totals(rows, "2026-02")["writedown"] > 0
    assert period_totals(rows, "2026-03")["reversal"] > 0


def test_nrv_demo_no_reversal_keeps_allowance():
    ds = demo_dataset(nrv_reversal="no_reversal")
    rows = nrv_test(ds, run(ds, "fifo"))
    assert period_totals(rows, "2026-03")["reversal"] == 0


def test_nrv_category_level_on_demo():
    ds = demo_dataset(nrv_level="category")
    keys = {r.key for r in nrv_test(ds, run(ds, "fifo"))}
    assert keys == {"drinkware", "lighting", "apparel", "gear"}


# landed -------------------------------------------------------------------


@pytest.mark.parametrize("amount,weights", [("0.05", [1, 1, 1]), ("1000.01", [3, 7]), ("-12.34", [1, 2, 3]), ("9.99", [1])])
def test_split_cents_sums_exactly(amount, weights):
    parts = split_cents(D(amount), [D(w) for w in weights])
    assert sum(parts) == D(amount)
    assert all(p.as_tuple().exponent >= -2 for p in parts)


def test_split_cents_zero_basis():
    with pytest.raises(ValuationError):
        split_cents(D(1), [D(0)])


def test_landed_missing_doc_and_weight():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 1, unit_cost="2", doc="PO1")])
    with pytest.raises(ValuationError, match="no receipt lines"):
        allocate(ds.movements, [LandedCharge("X", "PO9", D(5))])
    with pytest.raises(ValuationError, match="no weight"):
        allocate(ds.movements, [LandedCharge("X", "PO1", D(5), basis="weight")])


def test_landed_allocation_is_idempotent():
    ds = demo_dataset()
    a = allocate(ds.movements, ds.landed)
    b = allocate(ds.movements, ds.landed)
    assert a == b
    assert sum(x.amount for x in a) == sum(c.amount for c in ds.landed)


def test_landed_flows_to_unit_cost():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 4, unit_cost="10", doc="PO1")],
                 landed=[{"id": "D", "doc": "PO1", "amount": "2.00", "basis": "quantity", "kind": "duty"}])
    (layer,) = run(ds, "fifo").ending_layers["Jan"]
    assert layer.unit_cost == Decimal("10.50")
