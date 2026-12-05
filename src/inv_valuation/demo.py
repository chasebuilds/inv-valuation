"""Synthetic demo data: Fernhollow Trading Co., a made-up outdoor-goods shop.

Every name, SKU and number here is invented. Prices rise over the quarter
for most items (so LIFO and FIFO drift apart) and the LED lantern's selling
price drops in February (so the NRV test writes it down, then partly
recovers in March).
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from .loaders import parse_items, parse_landed, parse_movements, parse_nrv, parse_periods, parse_policy, validate
from .model import Dataset

COMPANY = "Fernhollow Trading Co. (fictional)"

ITEMS = """sku,description,uom,category
MUG-12,Enamel camp mug 12 oz,ea,drinkware
LANT-LED,Rechargeable LED lantern,ea,lighting
SOCK-WL,Merino hiking socks,pair,apparel
ROPE-50,Accessory cord 5 mm,m,gear
"""

PERIODS = """name,start,end
2026-01,2026-01-01,2026-01-31
2026-02,2026-02-01,2026-02-28
2026-03,2026-03-01,2026-03-31
"""

MOVEMENTS = """id,date,type,sku,qty,unit_cost,unit_price,location,to_location,ref,lot,doc,weight
O1,2026-01-01,opening,MUG-12,400,4.10,,MAIN,,,MUG-A,,
O2,2026-01-01,opening,LANT-LED,120,18.50,,MAIN,,,LAN-A,,
O3,2026-01-01,opening,SOCK-WL,300,6.25,,MAIN,,,SOK-A,,
O4,2026-01-01,opening,ROPE-50,500,1.20,,MAIN,,,RP-A,,
R1,2026-01-06,receipt,MUG-12,600,4.30,,MAIN,,,MUG-B,PO-101,0.35
R2,2026-01-06,receipt,LANT-LED,200,19.40,,MAIN,,,LAN-B,PO-101,1.10
S1,2026-01-09,issue,MUG-12,350,,9.00,MAIN,,,MUG-A,,
S2,2026-01-12,issue,LANT-LED,100,,34.00,MAIN,,,LAN-A,,
S3,2026-01-15,issue,SOCK-WL,180,,14.00,MAIN,,,SOK-A,,
T1,2026-01-18,transfer,MUG-12,200,,,MAIN,ANNEX,,MUG-B,,
S4,2026-01-22,issue,ROPE-50,320,,2.80,MAIN,,,RP-A,,
CR1,2026-01-26,return_customer,MUG-12,20,,,MAIN,,S1,,,
R3,2026-01-28,receipt,SOCK-WL,400,6.60,,MAIN,,,SOK-B,PO-102,0.12
S5,2026-01-30,issue,LANT-LED,120,,34.00,MAIN,,,LAN-B,,
R4,2026-02-03,receipt,ROPE-50,1000,1.32,,MAIN,,,RP-B,PO-103,0.08
R5,2026-02-03,receipt,MUG-12,500,4.55,,MAIN,,,MUG-C,PO-103,0.35
RV1,2026-02-05,return_vendor,MUG-12,40,,,MAIN,,R5,MUG-C,,
S6,2026-02-08,issue,MUG-12,150,,9.00,ANNEX,,,MUG-B,,
S7,2026-02-10,issue,SOCK-WL,350,,14.00,MAIN,,,SOK-B,,
S8,2026-02-14,issue,ROPE-50,600,,2.80,MAIN,,,RP-B,,
S9,2026-02-18,issue,LANT-LED,40,,29.00,MAIN,,,LAN-B,,
A1,2026-02-25,adjustment,MUG-12,-12,,,MAIN,,,MUG-A,,
S10,2026-02-27,issue,MUG-12,300,,9.25,MAIN,,,MUG-C,,
R6,2026-03-04,receipt,LANT-LED,150,17.20,,MAIN,,,LAN-C,PO-104,1.10
R7,2026-03-04,receipt,SOCK-WL,200,6.90,,MAIN,,,SOK-C,PO-104,0.12
S11,2026-03-08,issue,SOCK-WL,180,,14.50,MAIN,,,SOK-C,,
S12,2026-03-12,issue,MUG-12,380,,9.25,MAIN,,,MUG-B,,
A2,2026-03-15,adjustment,ROPE-50,15,1.32,,MAIN,,,RP-B,,
S13,2026-03-20,issue,LANT-LED,140,,27.00,MAIN,,,LAN-C,,
T2,2026-03-24,transfer,SOCK-WL,60,,,MAIN,ANNEX,,SOK-A,,
S14,2026-03-29,issue,ROPE-50,400,,2.90,MAIN,,,RP-B,,
"""

LANDED = """id,doc,amount,basis,kind
LC1,PO-101,186.00,weight,freight
LC2,PO-101,312.40,value,duty
LC3,PO-103,140.00,quantity,freight
LC4,PO-104,95.00,weight,freight
"""

NRV = """period,sku,selling_price,cost_to_complete,cost_to_sell
2026-01,MUG-12,9.00,0,0.90
2026-01,LANT-LED,34.00,0,2.50
2026-01,SOCK-WL,14.00,0,1.10
2026-01,ROPE-50,2.80,0,0.20
2026-02,MUG-12,9.25,0,0.90
2026-02,LANT-LED,21.00,0,2.40
2026-02,SOCK-WL,14.00,0,1.10
2026-02,ROPE-50,2.80,0,0.20
2026-03,MUG-12,9.25,0,0.90
2026-03,LANT-LED,24.00,0,2.40
2026-03,SOCK-WL,14.50,0,1.10
2026-03,ROPE-50,1.40,0,0.15
"""

PROJECT = f"""# inv-valuation demo project ({COMPANY})
company = "{COMPANY}"
method = "fifo"

[files]
items = "items.csv"
movements = "movements.csv"
periods = "periods.csv"
nrv = "nrv.csv"
landed_costs = "landed_costs.csv"

[policy]
negative_inventory = "reject"   # or "allow": pending-cost layer, trued up on the next receipt
nrv_level = "item"              # or "category"
nrv_reversal = "reverse"        # or "no_reversal"; check your reporting framework
rounding_account = "6990 Rounding differences"

[accounts]
inventory = "1300 Inventory"
allowance = "1310 Inventory valuation allowance"
ap = "2000 Accounts payable"
landed = "2050 Freight and duty accrued"
cogs = "5000 Cost of goods sold"
shrink = "5100 Inventory shrinkage and adjustments"
writedown = "5200 Inventory write-down to NRV"
"""

FILES = {
    "items.csv": ITEMS,
    "periods.csv": PERIODS,
    "movements.csv": MOVEMENTS,
    "landed_costs.csv": LANDED,
    "nrv.csv": NRV,
    "project.toml": PROJECT,
}


def _rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def demo_dataset(**policy) -> Dataset:
    ds = Dataset(
        items=parse_items(_rows(ITEMS)),
        movements=parse_movements(_rows(MOVEMENTS)),
        periods=parse_periods(_rows(PERIODS)),
        nrv=parse_nrv(_rows(NRV)),
        landed=parse_landed(_rows(LANDED)),
        policy=parse_policy(policy),
        company=COMPANY,
    )
    return validate(ds)


def write_demo(folder: str | Path) -> list[Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, text in FILES.items():
        path = folder / name
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(path)
    return out
