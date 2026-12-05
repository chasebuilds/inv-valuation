"""Allocate freight, duty and other landed costs to receipt lines.

Each charge names a receipt document (`doc`). Its amount is split across the
receipt lines on that document by extended value, quantity or total weight,
in cents, with the largest-remainder method so the pieces always add back to
the charge exactly.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

from .model import CENT, ZERO, LandedCharge, Movement, ValuationError, cents


@dataclass(frozen=True)
class Allocation:
    charge_id: str
    movement_id: str
    basis: str
    weight: Decimal
    amount: Decimal


def split_cents(amount: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Split `amount` (cents) in proportion to `weights`, summing exactly."""
    amount = cents(amount)
    total = sum(weights, ZERO)
    if total <= 0:
        raise ValuationError("cannot allocate against a zero total basis")
    sign = Decimal(-1) if amount < 0 else Decimal(1)
    units = int((abs(amount) / CENT).to_integral_value())
    raw = [Decimal(units) * w / total for w in weights]
    floors = [int(r.to_integral_value(rounding=ROUND_FLOOR)) for r in raw]
    left = units - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: (-(raw[i] - floors[i]), i))
    for i in order[:left]:
        floors[i] += 1
    return [sign * Decimal(f) * CENT for f in floors]


def basis_value(m: Movement, basis: str) -> Decimal:
    if basis == "value":
        return cents(m.qty * (m.unit_cost or ZERO))
    if basis == "quantity":
        return m.qty
    if m.weight is None:
        raise ValuationError(f"receipt {m.id} has no weight for a weight-basis landed cost")
    return m.qty * m.weight


def allocate(movements: list[Movement], charges: list[LandedCharge]) -> list[Allocation]:
    """Reset and fill `Movement.landed`; return the allocation audit rows."""
    for m in movements:
        m.landed = ZERO
    out: list[Allocation] = []
    for ch in charges:
        lines = [m for m in movements if m.type == "receipt" and m.doc == ch.doc]
        if not lines:
            raise ValuationError(f"landed cost {ch.id}: no receipt lines on document {ch.doc!r}")
        weights = [basis_value(m, ch.basis) for m in lines]
        for m, w, amt in zip(lines, weights, split_cents(ch.amount, weights), strict=True):
            m.landed += amt
            out.append(Allocation(ch.id, m.id, ch.basis, w, amt))
    return out
