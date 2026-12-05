"""Hand-checked worked examples.

Each expected number is computed here with plain arithmetic on the example's
own figures, never by calling the engine, so a bug in the engine cannot also
hide in the expected value.
"""

from decimal import ROUND_HALF_UP, Decimal

import pytest

from helpers import Q1, D, make_ds, mv
from inv_valuation.engine import run
from inv_valuation.landed import split_cents
from inv_valuation.nrv import nrv_test


def r2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# Example 1: beginning 100 @ 10, buy 200 @ 11, sell 150, buy 300 @ 12, sell 350, buy 100 @ 13.
GOODS_AVAILABLE = 100 * D(10) + 200 * D(11) + 300 * D(12) + 100 * D(13)  # 8,100 for 700 units


def ex1(textbook, method):
    s = run(textbook, method).sku_rows("Jan")[0]
    return s.cogs, s.ending, s.ending_qty


def test_ex1_goods_available_by_hand():
    assert D("8100") == GOODS_AVAILABLE


def test_ex1_fifo(textbook):
    ending = 100 * D(13) + 100 * D(12)  # newest 200 units
    assert ex1(textbook, "fifo") == (GOODS_AVAILABLE - ending, ending, 200)
    assert ending == D("2500")


def test_ex1_fifo_periodic_equals_perpetual(textbook):
    assert ex1(textbook, "fifo_periodic") == ex1(textbook, "fifo")


def test_ex1_lifo_periodic(textbook):
    ending = 100 * D(10) + 100 * D(11)  # oldest 200 units stay
    cogs = GOODS_AVAILABLE - ending
    assert ex1(textbook, "lifo_periodic") == (cogs, ending, 200)
    assert cogs == D("6000")


def test_ex1_lifo_perpetual(textbook):
    sale1 = 150 * D(11)  # newest layer on Jan 12 is the Jan 5 buy
    sale2 = 300 * D(12) + 50 * D(11)  # Jan 25: all of Jan 18, then 50 more of Jan 5
    ending = 100 * D(10) + 100 * D(13)
    assert ex1(textbook, "lifo_perpetual") == (sale1 + sale2, ending, 200)
    assert sale1 + sale2 + ending == GOODS_AVAILABLE
    assert sale1 + sale2 == D("5800")


def test_ex1_weighted_average_periodic(textbook):
    avg = GOODS_AVAILABLE / 700
    ending = r2(avg * 200)
    assert ending == D("2314.29")
    assert ex1(textbook, "weighted_average_periodic") == (GOODS_AVAILABLE - ending, ending, 200)


def test_ex1_moving_average(textbook):
    pool_qty, pool_cost = 300, 100 * D(10) + 200 * D(11)  # after Jan 5
    sale1 = r2(pool_cost * 150 / pool_qty)
    pool_qty, pool_cost = pool_qty - 150 + 300, pool_cost - sale1 + 300 * D(12)
    sale2 = r2(pool_cost * 350 / pool_qty)
    pool_qty, pool_cost = pool_qty - 350 + 100, pool_cost - sale2 + 100 * D(13)
    assert (sale1, sale2) == (D("1600.00"), D("4044.44"))
    assert ex1(textbook, "moving_average") == (sale1 + sale2, pool_cost, pool_qty)


def test_ex1_lifo_reserve(textbook):
    fifo_end = 100 * D(13) + 100 * D(12)
    assert run(textbook, "fifo").period_total("Jan", "ending") - run(textbook, "lifo_periodic").period_total("Jan", "ending") \
        == fifo_end - (100 * D(10) + 100 * D(11)) == D("400")


def test_ex1_revenue_same_for_all_methods(textbook):
    revenue = 500 * D(20)
    for m in ("fifo", "lifo_perpetual", "moving_average", "lifo_periodic", "weighted_average_periodic"):
        assert run(textbook, m).period_total("Jan", "revenue") == revenue


# Example 2: LIFO periodic across two periods keeps the old base layer.
def test_ex2_lifo_periodic_two_periods():
    ds = make_ds([
        mv("B", "2026-01-01", "opening", 100, unit_cost="10"),
        mv("P1", "2026-01-10", "receipt", 100, unit_cost="12"),
        mv("S1", "2026-01-20", "issue", 120),
        mv("P2", "2026-02-10", "receipt", 100, unit_cost="15"),
        mv("S2", "2026-02-20", "issue", 50),
    ], periods=Q1[:2])
    r = run(ds, "lifo_periodic")
    jan, feb = r.sku_rows("Jan")[0], r.sku_rows("Feb")[0]
    jan_end = 80 * D(10)
    assert (jan.ending, jan.cogs) == (jan_end, 100 * D(10) + 100 * D(12) - jan_end)
    feb_end = 80 * D(10) + 50 * D(15)  # base layer kept, 50 of the new layer added
    assert (feb.beginning, feb.ending, feb.cogs) == (jan_end, feb_end, 50 * D(15))


# Example 3: landed cost split by value, quantity and weight.
def test_ex3_landed_by_value():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="100", doc="PO1"),
                  mv("R2", "2026-01-02", "receipt", 30, unit_cost="100", doc="PO1")],
                 landed=[{"id": "F", "doc": "PO1", "amount": "100", "basis": "value"}])
    r = run(ds, "fifo")
    # 1,000 and 3,000 of goods: 25% and 75% of the freight
    assert [e.cost for e in r.events] == [D(1000) + 25, D(3000) + 75]


def test_ex3_landed_by_quantity_and_weight():
    rows = [mv("R1", "2026-01-02", "receipt", 10, unit_cost="1", doc="PO1", weight="2"),
            mv("R2", "2026-01-02", "receipt", 5, unit_cost="9", doc="PO1", weight="6")]
    qty = make_ds(rows, landed=[{"id": "F", "doc": "PO1", "amount": "100", "basis": "quantity"}])
    assert [e.cost - c for e, c in zip(run(qty, "fifo").events, (10, 45), strict=True)] == [D("66.67"), D("33.33")]
    wt = make_ds(rows, landed=[{"id": "F", "doc": "PO1", "amount": "50", "basis": "weight"}])
    # weights 10 x 2 = 20 and 5 x 6 = 30, so 20 and 30
    assert [e.cost - c for e, c in zip(run(wt, "fifo").events, (10, 45), strict=True)] == [D(20), D(30)]


def test_ex3_three_way_split_keeps_every_cent():
    assert split_cents(D("100.00"), [D(1), D(1), D(1)]) == [D("33.34"), D("33.33"), D("33.33")]


# Example 4: lower of cost and NRV, per item and per category.
def nrv_ds(level="item", reversal="reverse", feb_price="11"):
    items = [{"sku": "A", "category": "tools"}, {"sku": "B", "category": "tools"}]
    rows = [mv("A1", "2026-01-02", "receipt", 10, sku="A", unit_cost="12"),
            mv("B1", "2026-01-02", "receipt", 10, sku="B", unit_cost="5")]
    nrv = [{"period": "Jan", "sku": "A", "selling_price": "11", "cost_to_sell": "1.50"},
           {"period": "Jan", "sku": "B", "selling_price": "8"},
           {"period": "Feb", "sku": "A", "selling_price": feb_price, "cost_to_sell": "1.50"}]
    return make_ds(rows, items=items, periods=Q1[:2], nrv=nrv, nrv_level=level, nrv_reversal=reversal)


def test_ex4_item_writedown():
    ds = nrv_ds()
    rows = {(r.period, r.key): r for r in nrv_test(ds, run(ds, "fifo"))}
    cost, nrv = 10 * D(12), 10 * (D(11) - D("1.50"))
    assert rows[("Jan", "A")].writedown == cost - nrv == D(25)
    assert rows[("Jan", "B")].writedown == 0


def test_ex4_category_offsets():
    ds = nrv_ds(level="category")
    row = next(r for r in nrv_test(ds, run(ds, "fifo")) if r.period == "Jan")
    cost = 10 * D(12) + 10 * D(5)
    nrv = 10 * (D(11) - D("1.50")) + 10 * D(8)
    assert (row.cost, row.nrv, row.writedown) == (cost, nrv, max(D(0), cost - nrv))
    assert row.writedown == 0  # B's cushion of 30 covers A's shortfall of 25


def test_ex4_reversal_policies():
    rev = nrv_ds(reversal="reverse", feb_price="14")
    feb = {r.key: r for r in nrv_test(rev, run(rev, "fifo")) if r.period == "Feb"}
    assert (feb["A"].reversal, feb["A"].allowance) == (D(25), 0)
    keep = nrv_ds(reversal="no_reversal", feb_price="14")
    feb = {r.key: r for r in nrv_test(keep, run(keep, "fifo")) if r.period == "Feb"}
    assert (feb["A"].reversal, feb["A"].allowance) == (0, D(25))


# Example 5: negative inventory allowed, then trued up.
def test_ex5_negative_inventory_true_up():
    ds = make_ds([
        mv("R1", "2026-01-02", "receipt", 10, unit_cost="5"),
        mv("S1", "2026-01-03", "issue", 15),
        mv("R2", "2026-01-04", "receipt", 20, unit_cost="6"),
    ], negative_inventory="allow")
    r = run(ds, "fifo")
    provisional = 10 * D(5) + 5 * D(5)  # 5 short units costed at the last known 5.00
    true_up = 5 * D(6) - 5 * D(5)
    s = r.sku_rows("Jan")[0]
    assert s.cogs == provisional + true_up == D(80)
    assert (s.ending_qty, s.ending) == (15, 15 * D(6))
    assert next(e for e in r.events if e.kind == "trueup").cost == true_up


# Example 6: specific identification of serial-numbered units.
def test_ex6_specific_id_serials():
    ds = make_ds([
        mv("R1", "2026-01-02", "receipt", 1, unit_cost="1000", lot="SN1"),
        mv("R2", "2026-01-03", "receipt", 1, unit_cost="1100", lot="SN2"),
        mv("R3", "2026-01-04", "receipt", 1, unit_cost="1250", lot="SN3"),
        mv("S1", "2026-01-09", "issue", 1, lot="SN2", unit_price="1800"),
    ])
    s = run(ds, "specific_id").sku_rows("Jan")[0]
    assert (s.cogs, s.ending, s.revenue - s.cogs) == (D(1100), D(1000) + D(1250), D(1800) - D(1100))


# Example 7: moving average with a return to vendor and a customer return.
def test_ex7_moving_average_returns():
    ds = make_ds([
        mv("R1", "2026-01-02", "receipt", 100, unit_cost="2.00"),
        mv("R2", "2026-01-03", "receipt", 100, unit_cost="3.00"),
        mv("V1", "2026-01-04", "return_vendor", 20, ref="R2"),
        mv("S1", "2026-01-05", "issue", 90),
        mv("C1", "2026-01-06", "return_customer", 10, ref="S1"),
    ])
    pool_qty, pool_cost = 200, 100 * D(2) + 100 * D(3)
    pool_qty, pool_cost = pool_qty - 20, pool_cost - 20 * D(3)  # back to vendor at that receipt's own cost
    sale = r2(pool_cost * 90 / pool_qty)
    back = r2(sale * 10 / 90)
    s = run(ds, "moving_average").sku_rows("Jan")[0]
    assert s.purchases == 100 * D(2) + 100 * D(3) - 20 * D(3)
    assert s.cogs == sale - back
    assert s.ending == pool_cost - sale + back


@pytest.mark.parametrize("method", ["fifo", "lifo_perpetual"])
def test_ex8_layer_audit_trail(textbook, method):
    r = run(textbook, method)
    s2 = next(e for e in r.events if e.movement_id == "S2")
    expected = {"fifo": [("P1", 150), ("P2", 200)], "lifo_perpetual": [("P2", 300), ("P1", 50)]}[method]
    assert [(d.source, d.qty) for d in s2.draws] == expected
