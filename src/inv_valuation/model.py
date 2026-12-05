"""Core data types and Decimal helpers.

All money is Decimal. Extended costs (quantity times unit cost) are held in
cents; unit costs may carry more places. Quantities are Decimal so fractional
units of measure (kg, m) work.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0")

MOVEMENT_TYPES = (
    "opening",
    "receipt",
    "issue",
    "return_vendor",
    "return_customer",
    "adjustment",
    "transfer",
)

PERPETUAL_METHODS = ("fifo", "lifo_perpetual", "moving_average", "specific_id")
PERIODIC_METHODS = ("fifo_periodic", "lifo_periodic", "weighted_average_periodic")
METHODS = PERPETUAL_METHODS + PERIODIC_METHODS

METHOD_LABELS = {
    "fifo": "FIFO (perpetual)",
    "fifo_periodic": "FIFO (periodic)",
    "lifo_perpetual": "LIFO (perpetual)",
    "lifo_periodic": "LIFO (periodic)",
    "moving_average": "Moving average (perpetual)",
    "weighted_average_periodic": "Weighted average (periodic)",
    "specific_id": "Specific identification",
}


class ValuationError(ValueError):
    """Bad input or an operation the configured policy does not allow."""


class NegativeInventoryError(ValuationError):
    """An issue would take on-hand quantity below zero under the reject policy."""


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def dec(value, field_name: str = "value") -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None or (isinstance(value, str) and value.strip() == ""):
        raise ValuationError(f"missing {field_name}")
    try:
        return Decimal(str(value).strip().replace(",", ""))
    except Exception as exc:  # decimal.InvalidOperation
        raise ValuationError(f"bad number for {field_name}: {value!r}") from exc


def opt_dec(value, field_name: str = "value") -> Decimal | None:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    return dec(value, field_name)


def share(total: Decimal, part: Decimal, whole: Decimal) -> Decimal:
    """Cost of `part` units out of a lot of `whole` units costing `total`.

    Taking the whole lot returns the exact remaining cost, so repeated partial
    draws never leave a stray cent behind.
    """
    if part == whole:
        return total
    if whole == 0:
        return ZERO
    return cents(total * part / whole)


@dataclass(frozen=True)
class Item:
    sku: str
    description: str = ""
    uom: str = "ea"
    category: str = "general"


@dataclass(frozen=True)
class Period:
    name: str
    start: dt.date
    end: dt.date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def contains(self, day: dt.date) -> bool:
        return self.start <= day <= self.end


@dataclass
class Movement:
    id: str
    date: dt.date
    type: str
    sku: str
    qty: Decimal
    unit_cost: Decimal | None = None
    unit_price: Decimal | None = None
    location: str = "MAIN"
    to_location: str = ""
    ref: str = ""
    lot: str = ""
    doc: str = ""
    weight: Decimal | None = None
    seq: int = 0
    landed: Decimal = ZERO  # allocated freight/duty in cents, filled by landed.py

    @property
    def extended_cost(self) -> Decimal:
        if self.unit_cost is None:
            raise ValuationError(f"movement {self.id} needs unit_cost")
        return cents(self.qty * self.unit_cost) + self.landed


@dataclass(frozen=True)
class NRVInput:
    period: str
    sku: str
    selling_price: Decimal
    cost_to_complete: Decimal = ZERO
    cost_to_sell: Decimal = ZERO

    @property
    def unit_nrv(self) -> Decimal:
        return self.selling_price - self.cost_to_complete - self.cost_to_sell


@dataclass(frozen=True)
class LandedCharge:
    id: str
    doc: str
    amount: Decimal
    basis: str = "value"  # value | quantity | weight
    kind: str = "freight"


@dataclass
class Policy:
    negative_inventory: str = "reject"  # reject | allow
    nrv_level: str = "item"  # item | category
    nrv_reversal: str = "reverse"  # reverse | no_reversal
    rounding_account: str = "6990 Rounding differences"
    accounts: dict[str, str] = field(
        default_factory=lambda: {
            "inventory": "1300 Inventory",
            "allowance": "1310 Inventory valuation allowance",
            "ap": "2000 Accounts payable",
            "landed": "2050 Freight and duty accrued",
            "cogs": "5000 Cost of goods sold",
            "shrink": "5100 Inventory shrinkage and adjustments",
            "writedown": "5200 Inventory write-down to NRV",
        }
    )

    def validate(self) -> None:
        if self.negative_inventory not in ("reject", "allow"):
            raise ValuationError("negative_inventory must be 'reject' or 'allow'")
        if self.nrv_level not in ("item", "category"):
            raise ValuationError("nrv_level must be 'item' or 'category'")
        if self.nrv_reversal not in ("reverse", "no_reversal"):
            raise ValuationError("nrv_reversal must be 'reverse' or 'no_reversal'")


@dataclass
class Dataset:
    items: dict[str, Item]
    movements: list[Movement]
    periods: list[Period]
    nrv: list[NRVInput] = field(default_factory=list)
    landed: list[LandedCharge] = field(default_factory=list)
    policy: Policy = field(default_factory=Policy)
    company: str = "Example company"
    method: str = "fifo"

    def period_of(self, day: dt.date) -> Period:
        for p in self.periods:
            if p.contains(day):
                return p
        raise ValuationError(f"date {day} falls outside every period")
