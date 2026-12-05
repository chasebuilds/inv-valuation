"""Invariants checked over many random but feasible movement histories."""

from collections import defaultdict

import pytest

from helpers import random_dataset
from inv_valuation.engine import run, run_all
from inv_valuation.journal import build_entries, trial_balance
from inv_valuation.model import METHODS, ZERO
from inv_valuation.nrv import nrv_test

SEEDS = range(12)


@pytest.fixture(scope="module", params=SEEDS)
def all_results(request):
    ds = random_dataset(request.param)
    return ds, run_all(ds)


def test_every_method_runs_on_lot_tracked_data(all_results):
    _, results = all_results
    assert set(results) == set(METHODS)


def test_dollar_identity_every_method_sku_period(all_results):
    _, results = all_results
    for r in results.values():
        for s in r.summary.values():
            assert s.beginning + s.purchases + s.adjustments_in == s.cogs + s.shrinkage + s.ending, (r.method, s)


def test_period_chain(all_results):
    _, results = all_results
    for r in results.values():
        for a, b in zip(r.periods, r.periods[1:], strict=False):
            for sku in {k[0] for k in r.summary}:
                assert r.summary[(sku, b)].beginning == r.summary[(sku, a)].ending
                assert r.summary[(sku, b)].beginning_qty == r.summary[(sku, a)].ending_qty


def test_units_conserved_and_equal_across_methods(all_results):
    ds, results = all_results
    expected = defaultdict(lambda: ZERO)
    for m in ds.movements:
        sign = {"opening": 1, "receipt": 1, "return_customer": 1, "issue": -1, "return_vendor": -1, "transfer": 0}.get(m.type)
        expected[m.sku] += m.qty if m.type == "adjustment" else sign * m.qty
    last = ds.periods[-1].name
    for r in results.values():
        assert {sku: r.summary[(sku, last)].ending_qty for sku in ds.items} == {sku: expected[sku] for sku in ds.items}
        assert sum((x.qty for x in r.ending_layers[last]), ZERO) == sum(expected.values(), ZERO)


def test_layers_never_negative_under_reject(all_results):
    _, results = all_results
    for r in results.values():
        for layers in r.ending_layers.values():
            assert all(x.qty > 0 and x.cost >= 0 and not x.pending for x in layers)


def test_layer_totals_match_summary(all_results):
    _, results = all_results
    for r in results.values():
        for p in r.periods:
            assert sum((x.cost for x in r.ending_layers[p]), ZERO) == r.period_total(p, "ending")


def test_purchases_identical_across_methods(all_results):
    _, results = all_results
    for p in results["fifo"].periods:
        vals = {m: r.period_total(p, "purchases") + r.period_total(p, "adjustments_in") for m, r in results.items()}
        assert len(set(vals.values())) == 1, vals


def test_revenue_identical_across_methods(all_results):
    _, results = all_results
    for p in results["fifo"].periods:
        assert len({r.period_total(p, "revenue") for r in results.values()}) == 1


def test_journal_entries_balance_every_method(all_results):
    ds, results = all_results
    for r in results.values():
        entries = build_entries(ds, r, nrv_test(ds, r))
        assert entries and all(e.balanced for e in entries)
        assert all(ln.debit >= 0 and ln.credit >= 0 for e in entries for ln in e.lines)


def test_inventory_account_ties_to_ending(all_results):
    ds, results = all_results
    acct = ds.policy.accounts
    first, last = ds.periods[0].name, ds.periods[-1].name
    for r in results.values():
        rows = nrv_test(ds, r)
        tb = trial_balance(build_entries(ds, r, rows))
        opening = r.period_total(first, "beginning")
        assert tb.get(acct["inventory"], ZERO) == r.period_total(last, "ending") - opening
        final_allowance = sum((x.allowance for x in rows if x.period == last), ZERO)
        assert -tb.get(acct["allowance"], ZERO) == final_allowance


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("policy", ["reverse", "no_reversal"])
def test_nrv_allowance_never_negative_or_above_cost(seed, policy):
    ds = random_dataset(seed)
    ds.policy.nrv_reversal = policy
    for row in nrv_test(ds, run(ds, "fifo")):
        assert ZERO <= row.allowance <= max(row.cost, ZERO)
        assert row.carrying_value <= row.cost


@pytest.mark.parametrize("seed", range(6))
def test_allow_policy_gives_same_answer_when_never_negative(seed):
    ds_reject, ds_allow = random_dataset(seed, "reject"), random_dataset(seed, "allow")
    for m in ("fifo", "lifo_perpetual", "moving_average"):
        a, b = run(ds_reject, m), run(ds_allow, m)
        assert {k: (s.cogs, s.ending) for k, s in a.summary.items()} == {k: (s.cogs, s.ending) for k, s in b.summary.items()}
