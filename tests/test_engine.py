from decimal import Decimal

import pytest

from helpers import Q1, D, make_ds, mv
from inv_valuation.engine import run, run_all
from inv_valuation.model import NegativeInventoryError, ValuationError


def short_sale(**policy):
    return make_ds([
        mv("R1", "2026-01-02", "receipt", 10, unit_cost="5"),
        mv("S1", "2026-01-03", "issue", 15),
    ], **policy)


@pytest.mark.parametrize("method", ["fifo", "lifo_perpetual", "moving_average"])
def test_reject_policy_raises(method):
    with pytest.raises(NegativeInventoryError, match="only 10 on hand"):
        run(short_sale(), method)


@pytest.mark.parametrize("method", ["fifo", "lifo_perpetual", "moving_average"])
def test_allow_policy_leaves_pending_layer(method):
    r = run(short_sale(negative_inventory="allow"), method)
    (layer,) = r.ending_layers["Jan"]
    assert layer.pending and layer.qty == -5 and layer.cost == D(-25)
    s = r.sku_rows("Jan")[0]
    assert (s.ending_qty, s.ending, s.cogs) == (-5, D(-25), D(75))


def test_allow_policy_with_no_cost_history_uses_zero_then_trues_up():
    ds = make_ds([mv("S1", "2026-01-02", "issue", 4), mv("R1", "2026-01-03", "receipt", 10, unit_cost="3")],
                 negative_inventory="allow")
    r = run(ds, "fifo")
    s = r.sku_rows("Jan")[0]
    assert s.cogs == 4 * D(3)
    assert (s.ending_qty, s.ending) == (6, 6 * D(3))
    assert [e.kind for e in r.events] == ["cogs", "purchase", "trueup"]


def test_partial_fill_of_pending_layer():
    ds = make_ds([
        mv("R1", "2026-01-02", "receipt", 2, unit_cost="10"),
        mv("S1", "2026-01-03", "issue", 10),
        mv("R2", "2026-01-04", "receipt", 3, unit_cost="12"),
    ], negative_inventory="allow")
    r = run(ds, "fifo")
    (layer,) = r.ending_layers["Jan"]
    assert layer.pending and layer.qty == -5 and layer.cost == D(-50)
    assert r.sku_rows("Jan")[0].cogs == 2 * D(10) + 8 * D(10) + 3 * (D(12) - D(10))


def test_specific_id_never_goes_negative_even_when_allowed():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 1, unit_cost="5", lot="X"),
                  mv("S1", "2026-01-03", "issue", 2, lot="X")], negative_inventory="allow")
    with pytest.raises(NegativeInventoryError):
        run(ds, "specific_id")


def test_specific_id_requires_lot():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 1, unit_cost="5", lot="X"), mv("S1", "2026-01-03", "issue", 1)])
    with pytest.raises(ValuationError, match="needs a lot"):
        run(ds, "specific_id")


def test_run_all_skips_specific_id_without_lots(textbook):
    assert "specific_id" not in run_all(textbook)


def test_specific_id_wrong_lot_rejected():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 5, unit_cost="5", lot="X"),
                  mv("S1", "2026-01-03", "issue", 1, lot="Y")])
    with pytest.raises(NegativeInventoryError, match="lot Y"):
        run(ds, "specific_id")


def test_transfer_keeps_layer_age_under_fifo():
    ds = make_ds([
        mv("R1", "2026-01-02", "receipt", 10, unit_cost="1"),
        mv("R2", "2026-01-03", "receipt", 10, unit_cost="2"),
        mv("T1", "2026-01-04", "transfer", 15, to_location="ANNEX"),
        mv("R3", "2026-01-05", "receipt", 10, unit_cost="3", location="ANNEX"),
        mv("S1", "2026-01-06", "issue", 12, location="ANNEX"),
    ])
    r = run(ds, "fifo")
    s1 = next(e for e in r.events if e.movement_id == "S1")
    assert [(d.source, d.qty) for d in s1.draws] == [("R1", 10), ("R2", 2)]
    by_loc = {}
    for lay in r.ending_layers["Jan"]:
        by_loc[lay.location] = by_loc.get(lay.location, 0) + lay.qty
    assert by_loc == {"MAIN": 5, "ANNEX": 13}


def test_transfer_is_cost_neutral_for_the_sku():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="1.37"),
                  mv("T1", "2026-01-04", "transfer", 3, to_location="ANNEX")])
    for m in ("fifo", "lifo_perpetual", "moving_average"):
        assert run(ds, m).sku_rows("Jan")[0].ending == 10 * D("1.37")


def test_moving_average_by_location():
    ds = make_ds([
        mv("R1", "2026-01-02", "receipt", 10, unit_cost="1"),
        mv("T1", "2026-01-03", "transfer", 5, to_location="B"),
        mv("R2", "2026-01-04", "receipt", 5, unit_cost="3", location="B"),
    ])
    layers = {x.location: x for x in run(ds, "moving_average").ending_layers["Jan"]}
    assert layers["B"].qty == 10 and layers["B"].cost == 5 * D(1) + 5 * D(3)
    assert layers["MAIN"].cost == 5 * D(1)


def test_return_vendor_after_layer_consumed_is_rejected():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="1"),
                  mv("S1", "2026-01-03", "issue", 10),
                  mv("V1", "2026-01-04", "return_vendor", 1, ref="R1")])
    with pytest.raises(ValuationError, match="no longer holds"):
        run(ds, "fifo")


def test_return_vendor_ref_must_be_receipt(textbook):
    textbook.movements.append(textbook.movements[0].__class__(
        id="V9", date=textbook.movements[-1].date, type="return_vendor", sku="A", qty=D(1), ref="S1", seq=99))
    with pytest.raises(ValuationError, match="not a receipt"):
        run(textbook, "fifo")


def test_customer_return_cannot_exceed_issue():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="1"),
                  mv("S1", "2026-01-03", "issue", 4),
                  mv("C1", "2026-01-04", "return_customer", 3, ref="S1"),
                  mv("C2", "2026-01-05", "return_customer", 2, ref="S1")])
    with pytest.raises(ValuationError, match="only 1 left"):
        run(ds, "fifo")


def test_customer_return_reenters_at_issue_cost_under_lifo():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="1"),
                  mv("R2", "2026-01-03", "receipt", 10, unit_cost="2"),
                  mv("S1", "2026-01-04", "issue", 12),
                  mv("C1", "2026-01-05", "return_customer", 6, ref="S1")])
    s = run(ds, "lifo_perpetual").sku_rows("Jan")[0]
    issue_cost = 10 * D(2) + 2 * D(1)
    assert s.cogs == issue_cost - (issue_cost * 6 / 12)
    assert s.ending == 8 * D(1) + issue_cost * 6 / 12


def test_shrinkage_and_found_stock():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="2"),
                  mv("A1", "2026-01-03", "adjustment", -3),
                  mv("A2", "2026-01-04", "adjustment", 1, unit_cost="2.50")])
    s = run(ds, "fifo").sku_rows("Jan")[0]
    assert (s.shrinkage, s.adjustments_in, s.ending) == (3 * D(2), D("2.50"), 7 * D(2) + D("2.50"))


def test_periodic_folds_shrinkage_into_cogs():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 10, unit_cost="2"), mv("A1", "2026-01-03", "adjustment", -3)])
    s = run(ds, "fifo_periodic").sku_rows("Jan")[0]
    assert (s.cogs, s.shrinkage, s.ending) == (3 * D(2), 0, 7 * D(2))


def test_periodic_negative_ending_raises():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 1, unit_cost="2"), mv("S1", "2026-01-03", "issue", 2)],
                 negative_inventory="allow")
    with pytest.raises(NegativeInventoryError, match="periodic"):
        run(ds, "lifo_periodic")


def test_weighted_average_periodic_carries_single_layer():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 3, unit_cost="1"),
                  mv("R2", "2026-01-03", "receipt", 3, unit_cost="2"),
                  mv("S1", "2026-01-04", "issue", 2),
                  mv("R3", "2026-02-02", "receipt", 4, unit_cost="4")], periods=Q1[:2])
    r = run(ds, "weighted_average_periodic")
    jan_end = (D(9) * 4 / 6).quantize(Decimal("0.01"))
    assert r.sku_rows("Jan")[0].ending == jan_end
    assert r.sku_rows("Feb")[0].ending == jan_end + 4 * D(4)


def test_unknown_method():
    with pytest.raises(ValuationError, match="unknown method"):
        run(short_sale(), "hifo")


def test_partial_draws_never_lose_a_cent():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", 3, unit_cost="0.01"),
                  *[mv(f"S{i}", "2026-01-03", "issue", 1) for i in range(3)]])
    s = run(ds, "fifo").sku_rows("Jan")[0]
    assert (s.cogs, s.ending) == (D("0.03"), 0)


def test_fractional_quantities():
    ds = make_ds([mv("R1", "2026-01-02", "receipt", "12.5", unit_cost="3.20"),
                  mv("S1", "2026-01-03", "issue", "2.25")], items=[{"sku": "A", "uom": "kg"}])
    s = run(ds, "fifo").sku_rows("Jan")[0]
    assert s.cogs == D("7.20") and s.ending_qty == D("10.25") and s.ending == D("40.00") - D("7.20")
