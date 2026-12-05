"""Cost-flow engines.

Perpetual methods (FIFO, LIFO perpetual, moving average, specific ID) cost
every movement as it happens and keep an audit trail of which layers each
outflow drew from. Periodic methods (FIFO, LIFO and weighted average
periodic) value ending inventory at each period end and derive cost of goods
sold as goods available minus ending inventory.

Bucket identity checked by the tests for every method and period:

    beginning + purchases + adjustments_in == cogs + shrinkage + ending

`purchases` are receipts plus landed cost, net of returns to vendor. `cogs`
is sales net of customer returns plus negative-inventory true-ups. Periodic
methods cannot tell shrinkage from sales, so their `cogs` holds both and
`shrinkage` is zero.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal

from .landed import allocate
from .model import (
    METHODS,
    PERIODIC_METHODS,
    ZERO,
    Dataset,
    Movement,
    NegativeInventoryError,
    ValuationError,
    cents,
    share,
)


@dataclass
class Layer:
    id: str
    sku: str
    location: str
    date: dt.date
    source: str
    qty: Decimal
    cost: Decimal
    lot: str = ""
    pending: bool = False

    @property
    def unit_cost(self) -> Decimal:
        return self.cost / self.qty if self.qty else ZERO


@dataclass(frozen=True)
class Draw:
    layer_id: str
    source: str
    layer_date: dt.date
    qty: Decimal
    cost: Decimal
    lot: str = ""
    pending: bool = False


@dataclass
class Event:
    movement_id: str
    date: dt.date
    period: str
    sku: str
    location: str
    kind: str
    qty: Decimal
    cost: Decimal
    draws: list[Draw] = field(default_factory=list)
    revenue: Decimal = ZERO
    note: str = ""


@dataclass
class SkuPeriod:
    sku: str
    period: str
    beginning_qty: Decimal = ZERO
    beginning: Decimal = ZERO
    purchases_qty: Decimal = ZERO
    purchases: Decimal = ZERO
    adjustments_in: Decimal = ZERO
    cogs_qty: Decimal = ZERO
    cogs: Decimal = ZERO
    shrinkage: Decimal = ZERO
    ending_qty: Decimal = ZERO
    ending: Decimal = ZERO
    revenue: Decimal = ZERO

    @property
    def goods_available(self) -> Decimal:
        return self.beginning + self.purchases + self.adjustments_in

    @property
    def cost_out(self) -> Decimal:
        return self.cogs + self.shrinkage


@dataclass
class Result:
    method: str
    periods: list[str]
    summary: dict[tuple[str, str], SkuPeriod]
    ending_layers: dict[str, list[Layer]]
    events: list[Event]

    def period_total(self, period: str, attr: str) -> Decimal:
        return sum((getattr(s, attr) for (_, p), s in self.summary.items() if p == period), ZERO)

    def sku_rows(self, period: str) -> list[SkuPeriod]:
        return [s for (_, p), s in sorted(self.summary.items()) if p == period]


def ordered_movements(ds: Dataset) -> list[Movement]:
    return sorted(ds.movements, key=lambda m: (m.date, 0 if m.type == "opening" else 1, m.seq))


def revenue_of(ds: Dataset) -> dict[str, Decimal]:
    """Signed revenue per movement id (sales positive, customer returns negative)."""
    by_id = {m.id: m for m in ds.movements}
    out: dict[str, Decimal] = {}
    for m in ds.movements:
        if m.type == "issue" and m.unit_price is not None:
            out[m.id] = cents(m.qty * m.unit_price)
        elif m.type == "return_customer":
            price = m.unit_price
            if price is None and m.ref in by_id:
                price = by_id[m.ref].unit_price
            if price is not None:
                out[m.id] = -cents(m.qty * price)
    return out


class _Perpetual:
    def __init__(self, ds: Dataset, method: str):
        self.ds = ds
        self.method = method
        self.allow_negative = ds.policy.negative_inventory == "allow" and method != "specific_id"
        self.layers: dict[tuple[str, str], list[Layer]] = defaultdict(list)
        self.last_unit: dict[tuple[str, str], Decimal] = {}
        self.events: list[Event] = []
        self.issue_left: dict[str, list[Decimal]] = {}
        self.issue_lot: dict[str, str] = {}
        self.counter = 0
        self.revenue = revenue_of(ds)

    # layer helpers -------------------------------------------------
    def _new_id(self) -> str:
        self.counter += 1
        return f"L{self.counter}"

    def _event(self, m: Movement, kind: str, qty: Decimal, cost: Decimal, location: str | None = None, **kw) -> Event:
        ev = Event(m.id, m.date, self.ds.period_of(m.date).name, m.sku, location or m.location, kind, qty, cost, **kw)
        self.events.append(ev)
        return ev

    def _add(self, m: Movement, kind: str, qty: Decimal, cost: Decimal, *, lot: str = "", date: dt.date | None = None,
             source: str | None = None, location: str | None = None) -> None:
        """Put stock in: fill pending (negative) layers first, then add or merge a layer."""
        loc = location or m.location
        key = (m.sku, loc)
        stack = self.layers[key]
        left_qty, left_cost = qty, cost
        for lay in [x for x in stack if x.pending]:
            if left_qty <= 0:
                break
            fill = min(left_qty, -lay.qty)
            actual = share(left_cost, fill, left_qty)
            provisional = share(-lay.cost, fill, -lay.qty)
            lay.qty += fill
            lay.cost += provisional
            left_qty -= fill
            left_cost -= actual
            if actual != provisional:
                self._event(m, "trueup", fill, actual - provisional, location=loc,
                            note=f"true-up of pending layer {lay.id}: actual {actual} vs provisional {provisional}")
        self.layers[key] = stack = [x for x in stack if not (x.pending and x.qty == 0)]
        if qty:
            self.last_unit[key] = cost / qty
        if left_qty <= 0:
            return
        if self.method == "moving_average":
            pool = next((x for x in stack if not x.pending), None)
            if pool is not None:
                pool.qty += left_qty
                pool.cost += left_cost
                pool.date = m.date
                self.last_unit[key] = pool.unit_cost
                return
        layer = Layer(self._new_id(), m.sku, loc, date or m.date, source or m.id, left_qty, left_cost, lot=lot)
        stack.append(layer)
        stack.sort(key=lambda x: (x.pending, x.date, int(x.id[1:])))
        if self.method == "moving_average":
            self.last_unit[key] = layer.unit_cost

    def _draw(self, m: Movement, qty: Decimal, location: str | None = None, lot: str = "") -> list[Draw]:
        loc = location or m.location
        key = (m.sku, loc)
        stack = self.layers[key]
        live = [x for x in stack if not x.pending and x.qty > 0]
        if self.method == "specific_id":
            if not lot:
                raise ValuationError(f"movement {m.id}: specific identification needs a lot")
            live = [x for x in live if x.lot == lot]
        elif self.method == "lifo_perpetual":
            live = list(reversed(live))
        on_hand = sum((x.qty for x in live), ZERO)
        if on_hand < qty and not self.allow_negative:
            raise NegativeInventoryError(
                f"movement {m.id} on {m.date}: needs {qty} of {m.sku}{' lot ' + lot if self.method == 'specific_id' else ''} at {loc}, "
                f"only {on_hand} on hand (negative_inventory = reject)"
            )
        draws: list[Draw] = []
        need = qty
        for lay in live:
            if need <= 0:
                break
            take = min(need, lay.qty)
            cost = share(lay.cost, take, lay.qty)
            lay.qty -= take
            lay.cost -= cost
            need -= take
            draws.append(Draw(lay.id, lay.source, lay.date, take, cost, lay.lot))
        if need > 0:
            unit = self.last_unit.get(key, ZERO)
            provisional = cents(need * unit)
            pend = Layer(self._new_id(), m.sku, loc, m.date, m.id, -need, -provisional, pending=True)
            stack.append(pend)
            draws.append(Draw(pend.id, m.id, m.date, need, provisional, pending=True))
        self.layers[key] = [x for x in stack if x.pending or x.qty != 0]
        return draws

    # movement handlers ----------------------------------------------
    def run(self) -> None:
        for m in ordered_movements(self.ds):
            getattr(self, f"_on_{m.type}")(m)

    def _on_opening(self, m: Movement) -> None:
        self._event(m, "opening", m.qty, m.extended_cost)
        self._add(m, "opening", m.qty, m.extended_cost, lot=m.lot)

    def _on_receipt(self, m: Movement) -> None:
        note = f"includes landed cost {m.landed}" if m.landed else ""
        self._event(m, "purchase", m.qty, m.extended_cost, note=note)
        self._add(m, "purchase", m.qty, m.extended_cost, lot=m.lot)

    def _on_issue(self, m: Movement) -> None:
        draws = self._draw(m, m.qty, lot=m.lot)
        cost = sum((d.cost for d in draws), ZERO)
        self._event(m, "cogs", m.qty, cost, draws=draws, revenue=self.revenue.get(m.id, ZERO))
        self.issue_left[m.id] = [m.qty, cost]
        self.issue_lot[m.id] = m.lot or (draws[0].lot if draws else "")

    def _on_return_customer(self, m: Movement) -> None:
        if m.ref not in self.issue_left:
            raise ValuationError(f"customer return {m.id}: ref {m.ref!r} is not an earlier issue")
        left_qty, left_cost = self.issue_left[m.ref]
        if m.qty > left_qty:
            raise ValuationError(f"customer return {m.id}: returns {m.qty} but only {left_qty} left on issue {m.ref}")
        cost = share(left_cost, m.qty, left_qty)
        self.issue_left[m.ref] = [left_qty - m.qty, left_cost - cost]
        self._event(m, "customer_return", m.qty, cost, revenue=self.revenue.get(m.id, ZERO),
                    note=f"back at original issue cost of {m.ref}")
        self._add(m, "customer_return", m.qty, cost, lot=m.lot or self.issue_lot.get(m.ref, ""))

    def _on_return_vendor(self, m: Movement) -> None:
        key = (m.sku, m.location)
        receipt = next((x for x in self.ds.movements if x.id == m.ref and x.type == "receipt"), None)
        if receipt is None:
            raise ValuationError(f"vendor return {m.id}: ref {m.ref!r} is not a receipt")
        if self.method == "moving_average":
            pool = next((x for x in self.layers[key] if not x.pending), None)
            if pool is None or pool.qty < m.qty:
                raise ValuationError(f"vendor return {m.id}: not enough {m.sku} on hand at {m.location}")
            # out at the receipt's own unit cost, never more than the pool holds
            cost = pool.cost if m.qty == pool.qty else min(share(receipt.extended_cost, m.qty, receipt.qty), pool.cost)
            pool.qty -= m.qty
            pool.cost -= cost
            draws = [Draw(pool.id, pool.source, pool.date, m.qty, cost)]
        else:
            lay = next((x for x in self.layers[key] if x.source == m.ref and not x.pending), None)
            if lay is None or lay.qty < m.qty:
                raise ValuationError(
                    f"vendor return {m.id}: the layer from receipt {m.ref} at {m.location} no longer holds {m.qty} units"
                )
            cost = share(lay.cost, m.qty, lay.qty)
            lay.qty -= m.qty
            lay.cost -= cost
            draws = [Draw(lay.id, lay.source, lay.date, m.qty, cost, lay.lot)]
        self.layers[key] = [x for x in self.layers[key] if x.pending or x.qty != 0]
        self._event(m, "rtv", m.qty, cost, draws=draws)

    def _on_adjustment(self, m: Movement) -> None:
        if m.qty > 0:
            self._event(m, "adj_in", m.qty, m.extended_cost)
            self._add(m, "adj_in", m.qty, m.extended_cost, lot=m.lot)
        else:
            draws = self._draw(m, -m.qty, lot=m.lot)
            self._event(m, "shrink", -m.qty, sum((d.cost for d in draws), ZERO), draws=draws)

    def _on_transfer(self, m: Movement) -> None:
        draws = self._draw(m, m.qty, lot=m.lot)
        cost = sum((d.cost for d in draws), ZERO)
        self._event(m, "transfer_out", m.qty, cost, draws=draws, note=f"to {m.to_location}")
        self._event(m, "transfer_in", m.qty, cost, location=m.to_location, note=f"from {m.location}")
        for d in draws:
            keep_age = self.method in ("fifo", "lifo_perpetual", "specific_id") and not d.pending
            self._add(m, "transfer_in", d.qty, d.cost, lot=d.lot, date=d.layer_date if keep_age else m.date,
                      source=d.source, location=m.to_location)

    # summary -----------------------------------------------------------
    def snapshot(self) -> list[Layer]:
        return [replace(x) for stack in self.layers.values() for x in stack if x.qty != 0]


_KIND_FIELD = {
    "purchase": ("purchases", 1),
    "rtv": ("purchases", -1),
    "adj_in": ("adjustments_in", 1),
    "cogs": ("cogs", 1),
    "customer_return": ("cogs", -1),
    "trueup": ("cogs", 1),
    "shrink": ("shrinkage", 1),
}


def _perpetual(ds: Dataset, method: str) -> Result:
    eng = _Perpetual(ds, method)
    moves = ordered_movements(ds)
    snapshots: dict[str, list[Layer]] = {}
    i = 0
    for p in ds.periods:
        while i < len(moves) and moves[i].date <= p.end:
            getattr(eng, f"_on_{moves[i].type}")(moves[i])
            i += 1
        snapshots[p.name] = eng.snapshot()
    return _summarize(ds, method, eng.events, snapshots)


def _summarize(ds: Dataset, method: str, events: list[Event], snapshots: dict[str, list[Layer]]) -> Result:
    summary: dict[tuple[str, str], SkuPeriod] = {}
    prev: dict[str, tuple[Decimal, Decimal]] = {}
    for p in ds.periods:
        for sku in sorted(ds.items):
            s = SkuPeriod(sku, p.name)
            s.beginning_qty, s.beginning = prev.get(sku, (ZERO, ZERO))
            summary[(sku, p.name)] = s
        for ev in events:
            if ev.period != p.name:
                continue
            s = summary[(ev.sku, p.name)]
            if ev.kind == "opening":
                s.beginning_qty += ev.qty
                s.beginning += ev.cost
            elif ev.kind in _KIND_FIELD:
                attr, sign = _KIND_FIELD[ev.kind]
                setattr(s, attr, getattr(s, attr) + sign * ev.cost)
                if attr == "purchases":
                    s.purchases_qty += sign * ev.qty
                if ev.kind in ("cogs", "customer_return"):
                    s.cogs_qty += sign * ev.qty
                s.revenue += ev.revenue
        for lay in snapshots[p.name]:
            s = summary[(lay.sku, p.name)]
            s.ending_qty += lay.qty
            s.ending += lay.cost
        for sku in ds.items:
            s = summary[(sku, p.name)]
            prev[sku] = (s.ending_qty, s.ending)
    return Result(method, [p.name for p in ds.periods], summary, snapshots, events)


# periodic ----------------------------------------------------------------

def _periodic(ds: Dataset, method: str) -> Result:
    revenue = revenue_of(ds)
    receipts = {m.id: m for m in ds.movements if m.type == "receipt"}
    snapshots: dict[str, list[Layer]] = {p.name: [] for p in ds.periods}
    summary: dict[tuple[str, str], SkuPeriod] = {}
    events: list[Event] = []
    counter = 0
    by_sku: dict[str, list[Movement]] = defaultdict(list)
    for m in ordered_movements(ds):
        by_sku[m.sku].append(m)

    for sku in sorted(ds.items):
        carried: list[Layer] = []
        for p in ds.periods:
            s = SkuPeriod(sku, p.name)
            s.beginning_qty = sum((x.qty for x in carried), ZERO)
            s.beginning = sum((x.cost for x in carried), ZERO)
            avail = [replace(x) for x in carried]
            on_hand = s.beginning_qty
            for m in (x for x in by_sku[sku] if p.contains(x.date)):
                if m.type in ("opening", "receipt") or (m.type == "adjustment" and m.qty > 0):
                    counter += 1
                    avail.append(Layer(f"P{counter}", sku, "ALL", m.date, m.id, m.qty, m.extended_cost, lot=m.lot))
                    on_hand += m.qty
                    if m.type == "opening":
                        s.beginning_qty += m.qty
                        s.beginning += m.extended_cost
                    elif m.type == "receipt":
                        s.purchases_qty += m.qty
                        s.purchases += m.extended_cost
                        events.append(Event(m.id, m.date, p.name, sku, m.location, "purchase", m.qty, m.extended_cost))
                    else:
                        s.adjustments_in += m.extended_cost
                        events.append(Event(m.id, m.date, p.name, sku, m.location, "adj_in", m.qty, m.extended_cost))
                elif m.type == "return_vendor":
                    rec = receipts.get(m.ref)
                    if rec is None:
                        raise ValuationError(f"vendor return {m.id}: ref {m.ref!r} is not a receipt")
                    lay = next((x for x in avail if x.source == m.ref), None)
                    if lay is None and method == "weighted_average_periodic":
                        lay = next((x for x in avail if x.qty >= m.qty), None)
                    if lay is None or lay.qty < m.qty:
                        raise ValuationError(f"vendor return {m.id}: the layer from receipt {m.ref} no longer holds {m.qty} units")
                    cost = share(rec.extended_cost, m.qty, rec.qty) if lay.source != m.ref else share(lay.cost, m.qty, lay.qty)
                    lay.qty -= m.qty
                    lay.cost -= cost
                    on_hand -= m.qty
                    s.purchases_qty -= m.qty
                    s.purchases -= cost
                    events.append(Event(m.id, m.date, p.name, sku, m.location, "rtv", m.qty, cost))
                elif m.type == "issue":
                    on_hand -= m.qty
                    s.cogs_qty += m.qty
                    s.revenue += revenue.get(m.id, ZERO)
                elif m.type == "return_customer":
                    on_hand += m.qty
                    s.cogs_qty -= m.qty
                    s.revenue += revenue.get(m.id, ZERO)
                elif m.type == "adjustment":
                    on_hand += m.qty
                # transfers move stock between locations only; periodic runs at SKU level
            avail = [x for x in avail if x.qty > 0]
            total_qty = sum((x.qty for x in avail), ZERO)
            total_cost = sum((x.cost for x in avail), ZERO)
            if on_hand < 0:
                raise NegativeInventoryError(f"{sku}: ending quantity {on_hand} in {p.name} is negative; periodic methods cannot value it")
            if on_hand > total_qty:
                raise ValuationError(f"{sku}: ending quantity {on_hand} in {p.name} exceeds goods available {total_qty}")
            ending = _periodic_ending(method, avail, on_hand, total_qty, total_cost, p.end, sku)
            s.ending_qty = on_hand
            s.ending = sum((x.cost for x in ending), ZERO)
            s.cogs = s.goods_available - s.ending
            summary[(sku, p.name)] = s
            snapshots[p.name].extend(ending)
            events.append(Event(f"close:{p.name}", p.end, p.name, sku, "ALL", "periodic_cogs", s.cogs_qty, s.cogs,
                                note="goods available minus ending inventory"))
            carried = ending
    return Result(method, [p.name for p in ds.periods], summary, snapshots, events)


def _periodic_ending(method, avail, qty, total_qty, total_cost, end, sku) -> list[Layer]:
    if qty == 0:
        return []
    if method == "weighted_average_periodic":
        return [Layer(f"avg:{end}", sku, "ALL", end, f"average at {end}", qty, share(total_cost, qty, total_qty))]
    order = sorted(avail, key=lambda x: (x.date, x.id))
    if method == "fifo_periodic":
        order = list(reversed(order))
    kept: list[Layer] = []
    need = qty
    for lay in order:
        if need <= 0:
            break
        take = min(need, lay.qty)
        kept.append(replace(lay, qty=take, cost=share(lay.cost, take, lay.qty)))
        need -= take
    return sorted(kept, key=lambda x: (x.date, x.id))


def run(ds: Dataset, method: str) -> Result:
    if method not in METHODS:
        raise ValuationError(f"unknown method {method!r}; choose from {', '.join(METHODS)}")
    ds.policy.validate()
    allocate(ds.movements, ds.landed)
    if method in PERIODIC_METHODS:
        return _periodic(ds, method)
    return _perpetual(ds, method)


def run_all(ds: Dataset, methods: tuple[str, ...] = METHODS, skipped: dict[str, str] | None = None) -> dict[str, Result]:
    """Run every method the data supports.

    Specific ID needs a lot on every outflow. A method that cannot cost the
    data (for example a periodic method facing a negative period-end
    balance) is left out and its reason recorded in `skipped`.
    """
    out: dict[str, Result] = {}
    for method in methods:
        if method == "specific_id" and not _has_lots(ds):
            if skipped is not None:
                skipped[method] = "not every outflow names a lot"
            continue
        try:
            out[method] = run(ds, method)
        except ValuationError as exc:
            if skipped is None:
                raise
            skipped[method] = str(exc)
    return out


def _has_lots(ds: Dataset) -> bool:
    outflows = [m for m in ds.movements if m.type in ("issue", "transfer") or (m.type == "adjustment" and m.qty < 0)]
    return bool(outflows) and all(m.lot for m in outflows)
