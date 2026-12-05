# inv-valuation

Inventory valuation engine for small businesses and bookkeepers. It reads items and stock movements from CSV or TOML, costs them under every common cost-flow method, tests ending inventory against net realizable value, and exports journal entries and reports. Python standard library only at run time.

> **Portfolio project.** This is not accounting, tax or audit advice. It has not been reviewed by an accountant. It is not affiliated with any ERP or accounting software vendor. Check every policy choice against the reporting framework and tax rules you actually follow.

![Overview, light theme](docs/overview-light.png)

| Dark theme | Method comparison |
|---|---|
| ![Overview, dark theme](docs/overview-dark.png) | ![Method comparison view](docs/method-comparison.png) |

The report in the screenshots is [`docs/example-report.html`](docs/example-report.html): one self-contained file (no external fonts, scripts or images), light and dark themes with a toggle, and no animation when the system asks for reduced motion. All data in it is synthetic (Fernhollow Trading Co. is made up).

## What it does

- **Inputs:** items (SKU, unit of measure, category), movements (opening balances, receipts with unit cost, issues and sales, returns to vendor, customer returns, count adjustments, transfers between locations), periods, NRV inputs per SKU per period end (selling price, costs to complete, costs to sell), and landed-cost charges.
- **Cost-flow methods:** FIFO (perpetual and periodic), LIFO (perpetual and periodic), moving weighted average (perpetual), weighted average (periodic), specific identification by lot or serial number.
- **Layer audit trail:** every issue, transfer, shrinkage adjustment and return to vendor records which layers it drew from, how many units and at what cost.
- **Negative inventory:** configurable, `reject` or `allow` (see policies below).
- **Landed cost:** freight, duty and other charges split across the receipt lines of one document by value, quantity or weight, to the cent.
- **Lower of cost and NRV:** per item or per category, with a configurable reversal policy.
- **Reports:** ending inventory by SKU, location and layer; cost of goods sold by period; gross margin by SKU; the same movements under every method side by side; perpetual vs periodic reconciliation; turnover and days on hand; LIFO reserve (FIFO minus LIFO).
- **Journal entries:** receipts, cost of goods sold, count adjustments and NRV write-downs, balanced, in Decimal cents, with any rounding residue posted to a configured account.
- **Output:** text, CSV, JSON, Markdown, and the glass HTML report (method comparison chart, cost waterfall and layer bars as inline SVG).

## Install and run

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip
inv-valuation demo                        # built-in synthetic data, method comparison
inv-valuation demo --write-data examples/mine --format html -o report.html
```

The PyPI name `inv-valuation` returned 404 when checked on 2026-12-05 (https://pypi.org/pypi/inv-valuation/json), so the distribution name is unsuffixed. Nothing has been published there.

### Commands

| Command | Shows |
|---|---|
| `value` | ending inventory by SKU, then by location and layer, plus landed-cost allocations |
| `cogs` | cost of goods sold by period with an identity check, gross margin by SKU, turnover; `--audit` adds the layer trail |
| `compare` | every method side by side per period, perpetual vs periodic reconciliation, LIFO reserve |
| `nrv` | lower of cost and NRV per period with carried, released, written-down and reversed amounts |
| `entries` | journal entries per period and kind; `--detail` gives one entry per movement |
| `demo` | runs the built-in dataset; `--write-data DIR` writes its CSV and TOML files |

Common options: `--project file.toml` or `--items/--movements/--periods [--nrv --landed]` CSV files, `--method`, `--period`, `--format text|csv|json|md|html`, `-o FILE`, and policy overrides `--negative`, `--nrv-level`, `--nrv-reversal`. Bad input exits with code 2 and a one-line message.

```bash
inv-valuation compare --project examples/fernhollow/project.toml
inv-valuation value   --project examples/fernhollow/project.toml --method lifo_perpetual --format csv
inv-valuation nrv     --project examples/fernhollow/project.toml --nrv-level category --nrv-reversal no_reversal
inv-valuation entries --project examples/fernhollow/project.toml --format json -o entries.json
```

## Input format

`movements.csv` columns: `id, date, type, sku, qty, unit_cost, unit_price, location, to_location, ref, lot, doc, weight`.

| type | needs | effect |
|---|---|---|
| `opening` | `unit_cost` | beginning balance of the period it falls in |
| `receipt` | `unit_cost`; `doc` and `weight` if landed cost uses them | new layer (or added to the average pool) |
| `issue` | `unit_price` for margin reports; `lot` for specific ID | cost of goods sold |
| `return_vendor` | `ref` = the receipt id | removes units at that receipt's cost; purchases go down |
| `return_customer` | `ref` = the issue id | units come back at the original issue's cost; cost of goods sold goes down |
| `adjustment` | signed `qty`; `unit_cost` when positive | negative = shrinkage, positive = found stock |
| `transfer` | `to_location` | moves layers between locations, keeping their age under FIFO, LIFO and specific ID |

A project TOML holds `company`, `method`, `[policy]`, `[accounts]`, and either `[files]` (CSV paths relative to the TOML) or inline `[[items]]`, `[[movements]]`, `[[periods]]`, `[[nrv]]`, `[[landed_costs]]` tables. See `examples/fernhollow/`.

## Policies

**Rounding.** Unit costs keep full precision; extended costs are cents. A partial draw from a layer takes `round_half_up(layer_cost * units / layer_units)` and a draw that empties a layer takes exactly what is left, so no cent is created or lost. Because of that, `beginning + purchases + adjustments_in = cogs + shrinkage + ending` holds exactly for every method, SKU and period (the `cogs` report prints the check). Landed costs and other splits use the largest-remainder method. Journal entries pass through `balance()`, which rounds each line to cents and posts any residue (up to 0.05) to `rounding_account`; anything larger raises instead of being hidden. Engine amounts are already cents, so in practice the residue line only appears when a caller feeds `balance()` unrounded numbers.

**Negative inventory** (`negative_inventory`):

- `reject` (default): an outflow larger than stock on hand at that location stops the run with the movement id, date, quantity needed and quantity on hand.
- `allow`: the shortfall becomes a *pending layer* with negative quantity, costed provisionally at the last known unit cost for that SKU and location (zero if there is none). The next receipt or found-stock adjustment fills pending layers first; the difference between the actual cost of those units and the provisional cost is posted to cost of goods sold as a `trueup` event and appears in the audit trail. Specific identification never allows it (a lot you do not have cannot be issued), and periodic methods stop if a period ends with a negative balance; in a comparison run those methods are listed as left out with the reason.

**Lower of cost and NRV** (`nrv_level`, `nrv_reversal`). NRV per unit is selling price minus costs to complete minus costs to sell. The test runs per item or per category (a category's cushion on one SKU can offset a shortfall on another). Write-downs go to a valuation allowance (contra-inventory), so the cost layers and audit trail stay as they were. Each period end the prior allowance is carried forward in proportion to the units still on hand; the part for units that left is released against cost of goods sold, because its expense was already taken. Then:

- `reverse`: the allowance becomes whatever the current test requires, so a recovery reverses earlier write-downs, never below zero (so never more than was written down).
- `no_reversal`: the allowance can only grow or be released as units leave; a later recovery does not write it back.

Reporting frameworks treat reversals differently, and some also handle LIFO or retail-method inventory under a different measurement rule. This tool applies the same NRV test to every method and does not pick the policy for you. One fetched source, the Wikipedia article on lower of cost or market, says ASU 2015-11 moved FIFO and average-cost inventory under US GAAP to "lower of cost and net realizable value" and that companies using LIFO or the retail method are not affected by that update. The IRS publication 538 page says its lower-of-cost-or-market method does not apply to goods accounted for under LIFO, for tax. Neither source was used to decide reversal rules; check your framework.

**LIFO and IFRS.** The IFRS Foundation's IAS 2 page (fetched for this project) lists specific identification, FIFO and weighted average cost as the cost formulas and does not list LIFO. That page is a summary, not the standard, so this README does not state the rule itself: if you report under IFRS, check whether LIFO is allowed before using it. LIFO is here for US-style books, tax comparisons and the LIFO reserve.

## Hand-checked examples

`tests/test_examples.py` works these out with separate arithmetic in the test itself, never by calling the engine for the expected value.

**Example 1** (classic textbook shape): beginning 100 units at 10.00, buy 200 at 11.00, sell 150, buy 300 at 12.00, sell 350, buy 100 at 13.00. Goods available 700 units, 8,100.00. 500 sold, 200 on hand.

| Method | Ending inventory | Cost of goods sold | How |
|---|---:|---:|---|
| FIFO (perpetual and periodic) | 2,500.00 | 5,600.00 | 100 at 13 + 100 at 12 |
| LIFO periodic | 2,100.00 | 6,000.00 | 100 at 10 + 100 at 11 |
| LIFO perpetual | 2,300.00 | 5,800.00 | sale 1: 150 at 11 = 1,650; sale 2: 300 at 12 + 50 at 11 = 4,150; left 100 at 10 + 100 at 13 |
| Weighted average periodic | 2,314.29 | 5,785.71 | 8,100 / 700 = 11.5714...; 200 units rounded to cents |
| Moving average | 2,455.56 | 5,644.44 | sale 1: 3,200 x 150/300 = 1,600.00; sale 2: 5,200 x 350/450 = 4,044.44 |

LIFO reserve: 400.00 against periodic LIFO, 200.00 against perpetual LIFO.

**Example 2** (LIFO periodic over two periods): beginning 100 at 10, buy 100 at 12, sell 120; January ending 80 at 10 = 800, cost of goods sold 1,400. February buy 100 at 15, sell 50: ending keeps the 80 at 10 and adds 50 at 15 = 1,550; cost of goods sold 750.

**Example 3** (landed cost): 100.00 of freight on lines worth 1,000 and 3,000 splits 25.00 / 75.00 by value; on 10 and 5 units it splits 66.67 / 33.33 by quantity; 50.00 on weights 20 and 30 splits 20.00 / 30.00; 100.00 over three equal lines gives 33.34 / 33.33 / 33.33.

**Example 4** (NRV): 10 units costing 12.00, selling price 11.00, cost to sell 1.50: NRV 95.00, write-down 25.00. Add a second SKU in the same category (10 units costing 5.00, NRV 8.00): category cost 170.00 vs NRV 175.00, no write-down. Next period the price recovers to 14.00: `reverse` writes back 25.00, `no_reversal` keeps the 25.00 allowance.

**Example 5** (negative inventory, `allow`): receive 10 at 5.00, sell 15, receive 20 at 6.00. Provisional cost of goods sold 75.00, true-up 5 x (6.00 - 5.00) = 5.00, final 80.00; ending 15 at 6.00 = 90.00.

**Example 6** (specific ID): serials at 1,000, 1,100 and 1,250; sell SN2 for 1,800: cost of goods sold 1,100, ending 2,250, margin 700.

**Example 7** (moving average with returns): receive 100 at 2.00 and 100 at 3.00, return 20 of the second receipt to the vendor at 3.00, sell 90, take back 10 from the customer at the sale's own cost.

## Tests

```bash
pytest -q
ruff check .
```

The suite covers the hand-checked examples above; property tests over 12 random but feasible movement histories (three SKUs, two locations, every movement type, landed cost) checking the dollar identity for every method, SKU and period, unit conservation across methods, period chaining, layers never negative under `reject`, layer totals matching summaries, identical purchases and revenue across methods, balanced journal entries, and the inventory and allowance accounts tying to the reports; negative-inventory policies; specific ID; transfers; vendor and customer returns; landed-cost splits; NRV levels and reversal policies; loaders and validation errors; every CLI command and format; the HTML report's self-containment and escaping; and a repo scan that fails on any em dash character.

CI (`.github/workflows/ci.yml`) runs ruff and pytest on Ubuntu and Windows with Python 3.11 and 3.14, with read-only repository permissions.

## Evaluation and limits

What was checked: the hand-worked examples above match the engine to the cent; the identities above hold on every random history tried; the demo produces balanced entries that tie to the reports. What was not checked: no accountant has reviewed the policies or output, and nothing was compared against a commercial inventory system.

Known limits:

- **Unit LIFO only.** Dollar-value LIFO, LIFO pools, index methods, LIFO liquidation reporting and tax conformity rules are not modeled.
- **Periodic methods run per SKU across all locations** and cannot separate shrinkage from sales, so their cost of goods sold includes shrinkage. Location detail is only available for perpetual methods.
- **Perpetual FIFO can differ from periodic FIFO** when stock sits in more than one location, when customers return goods (they re-enter at the original issue cost), and by a cent or so from rounding split layers. The reconciliation report shows and explains the gap rather than forcing them equal.
- **Returns to vendor** must find the original receipt's layer still holding the units at that location (under FIFO, LIFO and specific ID); otherwise the run stops. Under moving average they leave at the receipt's own unit cost, capped at the pool's cost.
- **Landed cost** is applied when the receipt is posted. Late freight bills for goods already sold are not spread between inventory and cost of goods sold.
- **NRV carry-forward** releases the prior allowance in proportion to units still on hand, not by tracking which specific units were written down.
- **Standard costing, retail method, manufacturing (WIP, overhead absorption), multi-currency, and serial-level warranty or expiry tracking** are out of scope.
- Movements are processed in date order, openings first on a date, then file order. Same-day timing within a file therefore matters.

## Sources

Only pages actually fetched for this project:

- IFRS Foundation, IAS 2 Inventories summary page: https://www.ifrs.org/issued-standards/list-of-standards/ias-2-inventories/
- IRS, Publication 538, Accounting Periods and Methods: https://www.irs.gov/publications/p538
- Wikipedia, Lower of cost or market: https://en.wikipedia.org/wiki/Lower_of_cost_or_market
- Wikipedia, FIFO and LIFO accounting (definition of the LIFO reserve): https://en.wikipedia.org/wiki/FIFO_and_LIFO_accounting
- PyPI JSON API for the name check: https://pypi.org/pypi/inv-valuation/json

## Related projects

- [cycle-count](https://github.com/chasebuilds/cycle-count): inventory cycle counts and variance
- [gl-close](https://github.com/chasebuilds/gl-close): month-end close engine
- [bom-cost](https://github.com/chasebuilds/bom-cost): bill of materials cost rollup

## License

MIT, copyright chasebuilds. See `LICENSE`.
