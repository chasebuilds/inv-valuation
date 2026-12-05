"""Self-contained glass HTML report.

One file, no external fonts, scripts, styles or images. Charts are inline
SVG built here in Python, so the numbers are visible even with scripts off;
the small script only switches views, the theme and the `?` tooltips.
"""

from __future__ import annotations

import html
from decimal import Decimal

from . import reports as rp
from .model import METHOD_LABELS, ZERO
from .nrv import period_totals
from .pipeline import Bundle
from .render import cell

VIEWS = [("overview", "Overview"), ("compare", "Methods"), ("layers", "Layers"), ("nrv", "NRV"),
         ("entries", "Entries"), ("notes", "Notes")]


def esc(v) -> str:
    return html.escape(cell(v), quote=True)


def money(v: Decimal | None) -> str:
    if v is None or v == "":
        return ""
    return f"{Decimal(v):,.2f}"


def num_cell(v) -> str:
    if isinstance(v, Decimal):
        exp = v.as_tuple().exponent
        if exp >= 0:
            return f"{v:,}"
        return f"{v:,.2f}" if exp >= -2 else format(v, "f")
    return esc(v)


def table_html(t: rp.Table, limit: int | None = None) -> str:
    rows = t.rows if limit is None else t.rows[:limit]
    numeric = [any(isinstance(r[i], Decimal) for r in t.rows) for i in range(len(t.columns))]
    head = "".join(f'<th class="{"n" if n else ""}">{esc(c.replace("_", " "))}</th>' for c, n in zip(t.columns, numeric, strict=True))
    body = []
    for r in rows:
        cls = ' class="total"' if r and r[0] == "TOTAL" else ""
        tds = "".join(f'<td class="n num">{num_cell(v)}</td>' if n else f"<td>{esc(v)}</td>" for v, n in zip(r, numeric, strict=True))
        body.append(f"<tr{cls}>{tds}</tr>")
    more = f'<p class="hint">Showing {limit} of {len(t.rows)} rows. The CSV and JSON exports carry all of them.</p>' if limit and len(t.rows) > limit else ""
    note = f'<p class="hint">{esc(t.note)}</p>' if t.note else ""
    return (f'<section class="card panel-card solid-read"><h2>{esc(t.title)}</h2><div class="scroll"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>{note}{more}</section>')


# charts ---------------------------------------------------------------

def compare_chart(b: Bundle) -> str:
    """Grouped horizontal bars: ending inventory and quarter cost out per method."""
    rows = []
    for method, r in b.results.items():
        end = r.period_total(r.periods[-1], "ending")
        out = sum((r.period_total(p, "cogs") + r.period_total(p, "shrinkage") for p in r.periods), ZERO)
        rows.append((METHOD_LABELS[method], end, out))
    top = max([max(e, o) for _, e, o in rows] + [Decimal(1)])
    label_w, bar_w, row_h = 210, 470, 58
    h = 24 + row_h * len(rows)
    parts = [f'<svg class="chart" viewBox="0 0 {label_w + bar_w + 110} {h}" role="img" aria-labelledby="cmp-t">',
             '<title id="cmp-t">Ending inventory and cost of goods sold (including shrinkage) by method</title>']
    for i, (name, end, out) in enumerate(rows):
        y = 16 + i * row_h
        we, wo = float(end / top) * bar_w, float(out / top) * bar_w
        parts.append(f'<text x="0" y="{y + 20}" class="lbl">{esc(name)}</text>')
        parts.append(f'<rect x="{label_w}" y="{y + 4}" width="{we:.1f}" height="18" rx="4" class="s-end"><title>{esc(name)}: ending inventory {money(end)}</title></rect>')
        parts.append(f'<text x="{label_w + we + 6:.1f}" y="{y + 18}" class="val">{money(end)}</text>')
        parts.append(f'<rect x="{label_w}" y="{y + 26}" width="{wo:.1f}" height="18" rx="4" class="s-cogs"><title>{esc(name)}: cost of goods sold plus shrinkage, all periods {money(out)}</title></rect>')
        parts.append(f'<text x="{label_w + wo + 6:.1f}" y="{y + 40}" class="val">{money(out)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def waterfall(b: Bundle) -> str:
    """Cost waterfall across periods: beginning, +purchases, +adjustments, -COGS, -shrinkage, ending."""
    r = b.result
    steps: list[tuple[str, Decimal, str]] = []
    first = r.periods[0]
    steps.append((f"Open {first}", r.period_total(first, "beginning"), "total"))
    for p in r.periods:
        steps.append((f"Buy {p}", r.period_total(p, "purchases"), "up"))
        adj = r.period_total(p, "adjustments_in")
        if adj:
            steps.append((f"Found {p}", adj, "up"))
        steps.append((f"COGS {p}", -r.period_total(p, "cogs"), "down"))
        shr = r.period_total(p, "shrinkage")
        if shr:
            steps.append((f"Shrink {p}", -shr, "down"))
        steps.append((f"End {p}", r.period_total(p, "ending"), "total"))
    level = ZERO
    bars = []
    peak = ZERO
    for name, amt, kind in steps:
        if kind == "total":
            lo, hi, level = ZERO, amt, amt
        else:
            lo, hi = sorted((level, level + amt))
            level += amt
        peak = max(peak, hi)
        bars.append((name, amt, kind, lo, hi))
    peak = peak or Decimal(1)
    w, h, pad_l, pad_b = 860, 380, 70, 100
    bw = (w - pad_l - 10) / len(bars)
    scale = (h - pad_b - 20) / float(peak)
    parts = [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-labelledby="wf-t">',
             f'<title id="wf-t">Inventory cost waterfall, {esc(METHOD_LABELS[r.method])}</title>']
    for k in range(5):
        v = peak * k / 4
        y = h - pad_b - float(v) * scale
        parts.append(f'<line x1="{pad_l}" x2="{w - 10}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>'
                     f'<text x="{pad_l - 6}" y="{y + 4:.1f}" class="ax" text-anchor="end">{money(v)[:-3]}</text>')
    prev_top = None
    for i, (name, amt, kind, lo, hi) in enumerate(bars):
        x = pad_l + i * bw + bw * 0.15
        y = h - pad_b - float(hi) * scale
        bh = max(float(hi - lo) * scale, 1.0)
        cls = {"total": "s-end", "up": "s-up", "down": "s-cogs"}[kind]
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw * 0.7:.1f}" height="{bh:.1f}" rx="3" class="{cls}"><title>{esc(name)}: {money(amt)}</title></rect>')
        if prev_top is not None:
            parts.append(f'<line x1="{x - bw * 0.3:.1f}" x2="{x:.1f}" y1="{prev_top:.1f}" y2="{prev_top:.1f}" class="link"/>')
        after = lo if kind == "down" else hi
        prev_top = h - pad_b - float(after) * scale
        cx = x + bw * 0.35
        parts.append(f'<text transform="translate({cx:.1f},{h - pad_b + 10}) rotate(40)" class="ax">{esc(name)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def layer_bars(b: Bundle) -> str:
    """Stacked bar per SKU of ending inventory cost by layer, oldest layer first."""
    period = b.last_period
    layers = [x for x in b.result.ending_layers[period] if x.qty > 0]
    skus = sorted({x.sku for x in layers})
    totals = {s: sum((x.cost for x in layers if x.sku == s), ZERO) for s in skus}
    top = max([*list(totals.values()), Decimal(1)])
    label_w, bar_w, row_h = 110, 600, 40
    h = 10 + row_h * len(skus)
    parts = [f'<svg class="chart" viewBox="0 0 {label_w + bar_w + 100} {h}" role="img" aria-labelledby="ly-t">',
             f'<title id="ly-t">Ending inventory cost by layer, {esc(period)}</title>']
    for i, s in enumerate(skus):
        y = 8 + i * row_h
        x = float(label_w)
        parts.append(f'<text x="0" y="{y + 19}" class="lbl">{esc(s)}</text>')
        mine = sorted((lay for lay in layers if lay.sku == s), key=lambda q: (q.date, q.id))
        for j, lay in enumerate(mine):
            w = float(lay.cost / top) * bar_w
            op = 0.45 + 0.55 * (j + 1) / len(mine)
            parts.append(f'<rect x="{x:.1f}" y="{y + 4}" width="{max(w - 1.5, 0.5):.1f}" height="22" rx="3" class="s-layer" style="opacity:{op:.2f}">'
                         f'<title>{esc(s)} layer {esc(lay.id)} from {esc(lay.source)} dated {lay.date}: {esc(lay.qty)} at {lay.unit_cost:.4f} = {money(lay.cost)} ({esc(lay.location)})</title></rect>')
            x += w
        parts.append(f'<text x="{x + 6:.1f}" y="{y + 19}" class="val">{money(totals[s])}</text>')
    parts.append("</svg>")
    return "".join(parts)


# views ---------------------------------------------------------------

def tile(label: str, value: str, note: str, cls: str = "", tip: str = "") -> str:
    i = f' <span class="i" data-tip="{tip}" tabindex="0" aria-label="What does this mean?">?</span>' if tip else ""
    return f'<div class="card lift tile {cls}"><span class="lbl">{esc(label)}{i}</span><span class="big num">{value}</span><span class="note">{note}</span></div>'


def overview(b: Bundle) -> str:
    r, p = b.result, b.last_period
    end = r.period_total(p, "ending")
    cogs = sum((r.period_total(x, "cogs") for x in r.periods), ZERO)
    rev = sum((r.period_total(x, "revenue") for x in r.periods), ZERO)
    gm = rev - cogs
    reserve = ""
    if "fifo" in b.results and "lifo_periodic" in b.results:
        reserve = money(b.results["fifo"].period_total(p, "ending") - b.results["lifo_periodic"].period_total(p, "ending"))
    allowance = period_totals(b.nrv_rows, p)["allowance"]
    pct = f"{gm * 100 / rev:.1f}% of revenue" if rev else "no revenue"
    tiles = "".join([
        tile(f"Ending inventory, {p}", money(end), f"{money(allowance)} NRV allowance against it", "solid", "end"),
        tile("Cost of goods sold, all periods", money(cogs), esc(METHOD_LABELS[b.method]), "", "cogs"),
        tile("Gross margin, all periods", money(gm), pct, "", "gm"),
        tile(f"LIFO reserve, {p}", reserve or "n/a", "FIFO minus LIFO (periodic)", "", "reserve"),
    ])
    return (f'<div class="head"><div><h1>Inventory valuation, {esc(b.ds.company)}</h1>'
            f'<p class="sub">Same movements, every cost-flow method. The selected method is {esc(METHOD_LABELS[b.method])}; '
            f'the NRV test runs per {esc(b.ds.policy.nrv_level)} with the {esc(b.ds.policy.nrv_reversal)} policy.</p></div>'
            f'<span class="tag">{esc(r.periods[0])} to {esc(p)}</span></div>'
            f'<div class="tiles">{tiles}</div>'
            f'<section class="card panel-card"><div class="row-head"><h2>Method comparison <span class="i" data-tip="compare" tabindex="0" aria-label="What does this mean?">?</span></h2>'
            f'<div class="legend"><span><i class="sw" style="--c:var(--ink)"></i>Ending inventory, {esc(p)}</span>'
            f'<span><i class="sw" style="--c:var(--me)"></i>Cost out (COGS + shrinkage), all periods</span></div></div>{compare_chart(b)}'
            f'<p class="hint">Hover a bar for its value. Goods available is the same for every method; only the split between sold and on hand moves.</p></section>'
            f'<section class="card panel-card"><div class="row-head"><h2>Cost waterfall <span class="i" data-tip="waterfall" tabindex="0" aria-label="What does this mean?">?</span></h2>'
            f'<div class="legend"><span><i class="sw" style="--c:var(--ink)"></i>Balance</span><span><i class="sw" style="--c:var(--good)"></i>In</span>'
            f'<span><i class="sw" style="--c:var(--me)"></i>Out</span></div></div>{waterfall(b)}</section>')


def compare_view(b: Bundle) -> str:
    tabs = [rp.method_comparison(b.results, p) for p in b.result.periods]
    return (f'<div class="head"><div><h1>Methods side by side</h1><p class="sub">Each period run under every method from the same movements. '
            f'Perpetual and periodic twins are reconciled below.</p></div></div>'
            f'<section class="card panel-card">{compare_chart(b)}</section>'
            + "".join(table_html(t) for t in tabs)
            + table_html(rp.reconciliation(b.results)) + table_html(rp.lifo_reserve(b.results))
            + "".join(f'<p class="hint">{esc(METHOD_LABELS[m])} left out: {esc(why)}</p>' for m, why in b.skipped.items()))


def layers_view(b: Bundle) -> str:
    p = b.last_period
    return (f'<div class="head"><div><h1>Layers on hand, {esc(p)}</h1><p class="sub">{esc(METHOD_LABELS[b.method])}. '
            f'Darker segments are newer layers. Hover a segment for its source receipt and unit cost.</p></div></div>'
            f'<section class="card panel-card">{layer_bars(b)}</section>'
            + table_html(rp.ending_inventory(b.ds, b.result, p))
            + table_html(rp.consumption_audit(b.result), limit=40)
            + (table_html(rp.landed_table(b.allocations)) if b.allocations else ""))


def nrv_view(b: Bundle) -> str:
    return ('<div class="head"><div><h1>Lower of cost and NRV</h1><p class="sub">Write-downs sit in a valuation allowance; '
            'the layers keep their cost. Reversal behavior follows the configured policy.</p></div></div>'
            + table_html(rp.nrv_table(b.nrv_rows, b.ds)) + table_html(rp.turnover(b.ds, b.result)))


def entries_view(b: Bundle) -> str:
    return ('<div class="head"><div><h1>Journal entries</h1><p class="sub">Summarized per period and kind. Every entry balances; '
            'rounding residue, if any, goes to the configured rounding account.</p></div></div>'
            + table_html(rp.entries_table(b.entries)) + table_html(rp.cogs_by_period(b.result)) + table_html(rp.gross_margin(b.ds, b.result, b.last_period)))


def notes_view(b: Bundle) -> str:
    pol = b.ds.policy
    return f"""<div class="head"><div><h1>Notes and limits</h1><p class="sub">Read before relying on any number here.</p></div></div>
<div class="grid2">
<section class="card panel-card solid-read"><h2>Policies in this run</h2><ol class="steps">
<li>Negative inventory: <b>{esc(pol.negative_inventory)}</b>. With <i>allow</i>, an issue beyond stock on hand posts a pending layer at the last known unit cost; the next receipt fills it and posts the difference to cost of goods sold as a true-up.</li>
<li>NRV level: <b>{esc(pol.nrv_level)}</b>; reversal policy: <b>{esc(pol.nrv_reversal)}</b>. Frameworks differ on whether a write-down may be reversed. Check yours.</li>
<li>Rounding: extended costs are kept in cents; partial layer draws take a rounded share and the last unit takes whatever is left, so no cent is lost. Journal residue goes to <b>{esc(pol.rounding_account)}</b>.</li>
</ol></section>
<section class="card panel-card solid-read"><h2>Limits</h2><ol class="steps">
<li>Portfolio project. Not accounting or tax advice and not reviewed by an accountant.</li>
<li>Periodic methods run per SKU across all locations and fold shrinkage into cost of goods sold.</li>
<li>LIFO here is unit LIFO. Dollar-value LIFO, LIFO pools and tax conformity rules are not modeled.</li>
<li>Landed cost is applied when the receipt is posted, not when a late freight bill arrives.</li>
<li>All data on this page is synthetic.</li>
</ol></section></div>"""


TIPS = {
    "end": "Cost of everything still on hand at the last period end under the selected method, before the NRV allowance.",
    "cogs": "Cost of goods sold for every period, net of customer returns, including negative-inventory true-ups.",
    "gm": "Sales revenue minus cost of goods sold. Shrinkage is kept out of this number for perpetual methods.",
    "reserve": "How much lower inventory is under LIFO than under FIFO. When prices rise, LIFO leaves older, cheaper layers on hand.",
    "compare": "Every method costs the same movements. Goods available is identical, so a higher ending inventory always means a lower cost of goods sold.",
    "waterfall": "Starts at the opening balance, adds purchases and found stock, subtracts what was sold or lost, and lands on each period's ending balance.",
}

CSS = """
:root{--wall:#cdb9a3;--wall-2:#e9ddcf;--wood:#6b4a33;--wood-2:#8a6447;--floor:#b89a80;--glow:#fff6e6;--leaf:#6f7f52;--box:#c79a64;--box-2:#a97b47;
--ink:#2a2019;--ink-2:rgba(42,32,25,.62);--ink-3:rgba(42,32,25,.38);--glass:rgba(255,250,244,.20);--glass-edge:rgba(255,255,255,.55);--card:rgba(255,252,248,.52);
--card-hi:rgba(255,255,255,.78);--solidcard:rgba(255,252,248,.86);--shadow:rgba(70,40,20,.22);--me:#e2583a;--good:#1f9a72;--solid:#2a2019;--solid-fg:#fbf5ee;
--f-ui:"Segoe UI",system-ui,-apple-system,"Helvetica Neue",Arial,sans-serif;--f-num:ui-monospace,"Cascadia Mono","SF Mono",Consolas,monospace;--r-lg:28px;--r-md:18px;--r-pill:999px}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--wall:#2a1f19;--wall-2:#3b2c22;--wood:#1d140e;--wood-2:#33241a;--floor:#241a14;--glow:#ffb867;--leaf:#2f3a24;--box:#5a4330;--box-2:#46331f;
--ink:#f6ece2;--ink-2:rgba(246,236,226,.66);--ink-3:rgba(246,236,226,.38);--glass:rgba(34,24,18,.32);--glass-edge:rgba(255,255,255,.14);--card:rgba(48,36,28,.55);--card-hi:rgba(70,54,42,.75);
--solidcard:rgba(40,30,23,.9);--shadow:rgba(0,0,0,.45);--me:#ff7a55;--good:#4fd1a1;--solid:#f6ece2;--solid-fg:#2a2019;color-scheme:dark}}
:root[data-theme="dark"]{--wall:#2a1f19;--wall-2:#3b2c22;--wood:#1d140e;--wood-2:#33241a;--floor:#241a14;--glow:#ffb867;--leaf:#2f3a24;--box:#5a4330;--box-2:#46331f;
--ink:#f6ece2;--ink-2:rgba(246,236,226,.66);--ink-3:rgba(246,236,226,.38);--glass:rgba(34,24,18,.32);--glass-edge:rgba(255,255,255,.14);--card:rgba(48,36,28,.55);--card-hi:rgba(70,54,42,.75);
--solidcard:rgba(40,30,23,.9);--shadow:rgba(0,0,0,.45);--me:#ff7a55;--good:#4fd1a1;--solid:#f6ece2;--solid-fg:#2a2019;color-scheme:dark}
*{box-sizing:border-box}html,body{min-height:100%;margin:0}
body{background:var(--wall);color:var(--ink);font-family:var(--f-ui);font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased}
.num{font-family:var(--f-num);font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.room{position:fixed;inset:0;z-index:0;overflow:hidden;background:radial-gradient(60% 50% at 78% 18%,var(--glow),transparent 70%),linear-gradient(180deg,var(--wall-2) 0%,var(--wall) 62%,var(--floor) 62.2%,var(--floor) 100%)}
.room i{position:absolute;display:block}
.room .panel{left:0;top:0;width:13%;height:70%;background:repeating-linear-gradient(90deg,var(--wood) 0 18px,var(--wood-2) 18px 22px)}
.room .rack{right:5%;top:10%;width:34%;height:52%;background:linear-gradient(var(--wood-2),var(--wood-2)) 0 32%/100% 8px no-repeat,linear-gradient(var(--wood-2),var(--wood-2)) 0 66%/100% 8px no-repeat,linear-gradient(var(--wood-2),var(--wood-2)) 0 100%/100% 8px no-repeat,linear-gradient(90deg,var(--wood) 0 8px,transparent 8px calc(100% - 8px),var(--wood) calc(100% - 8px))}
.room .box{width:9%;height:11%;border-radius:3px;background:linear-gradient(180deg,var(--box),var(--box-2));box-shadow:inset 0 3px 0 rgba(255,255,255,.18)}
.room .b1{right:28%;top:18%}.room .b2{right:18%;top:18%}.room .b3{right:24%;top:35.5%}.room .b4{right:10%;top:35.5%}.room .b5{right:30%;top:53%}
.room .lamp{left:26%;top:18%;width:160px;height:160px;border-radius:50%;background:radial-gradient(circle,var(--glow) 0%,transparent 65%)}
.room .plant{left:3%;bottom:12%;width:120px;height:240px;border-radius:60px 60px 20px 20px;background:radial-gradient(ellipse at 50% 30%,var(--leaf),transparent 70%)}
.room .pallet{left:38%;bottom:5%;width:28%;height:8%;border-radius:4px;background:repeating-linear-gradient(90deg,var(--wood-2) 0 30px,var(--wood) 30px 38px)}
.glass{background:var(--glass);-webkit-backdrop-filter:blur(26px) saturate(150%);backdrop-filter:blur(26px) saturate(150%);border:1px solid var(--glass-edge);box-shadow:inset 0 1px 0 var(--glass-edge),0 24px 60px -20px var(--shadow)}
.card{background:var(--card);border:1px solid var(--glass-edge);border-radius:var(--r-md);box-shadow:inset 0 1px 0 var(--glass-edge);transition:transform .25s cubic-bezier(.2,.8,.2,1),background .25s}
.card.lift:hover{transform:translateY(-4px);background:var(--card-hi)}.card.solid-read{background:var(--solidcard)}
.app{position:relative;z-index:1;max-width:1180px;margin:0 auto;display:flex;flex-direction:column;gap:14px;padding:18px 16px 110px}
.bar{display:flex;align-items:center;gap:12px;padding:7px 8px;border-radius:var(--r-pill)}
.who{display:flex;align-items:center;gap:10px;font-weight:600;font-size:13px;white-space:nowrap}
.who b{width:30px;height:30px;border-radius:50%;display:grid;place-items:center;background:var(--solid);color:var(--solid-fg);font-size:11px;letter-spacing:.04em}
.mid{flex:1;min-width:0;display:flex;align-items:center;gap:8px;max-width:440px;margin:0 auto;padding:7px 14px;border-radius:var(--r-pill);background:var(--card);font-size:13px;color:var(--ink-2);overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.mid .orb{flex:none;width:14px;height:14px;border-radius:50%;background:radial-gradient(circle at 35% 35%,#fff,var(--me) 55%,#3f6532)}
.chip{font:inherit;font-size:12px;padding:6px 12px;border-radius:var(--r-pill);background:var(--card);white-space:nowrap;color:var(--ink-2);border:0;cursor:pointer}
.stage{border-radius:var(--r-lg);padding:clamp(18px,3vw,30px);min-height:60vh}
.head{display:flex;flex-wrap:wrap;align-items:flex-end;justify-content:space-between;gap:12px;margin-bottom:6px}
h1{margin:0;font-size:clamp(24px,3.4vw,32px);font-weight:600;letter-spacing:-.025em}
.sub{margin:4px 0 0;color:var(--ink-2);max-width:72ch}
.tag{font-family:var(--f-num);font-size:11px;padding:7px 12px;border-radius:var(--r-pill);background:var(--solid);color:var(--solid-fg);white-space:nowrap}
.view{display:flex;flex-direction:column;gap:14px}.view[hidden]{display:none}
.view.on{animation:unfrost .45s cubic-bezier(.2,.8,.2,1) both}
@keyframes unfrost{from{filter:blur(14px);opacity:.25;transform:scale(.985)}to{filter:none;opacity:1;transform:none}}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.tile{padding:16px 18px;display:flex;flex-direction:column;gap:6px;min-width:0}
.tile .lbl{font-size:12px;color:var(--ink-2);display:flex;align-items:center;gap:6px}
.tile .big{font-size:26px;font-weight:500}
.tile.solid{background:var(--solid);color:var(--solid-fg);border-color:transparent}.tile.solid .lbl,.tile.solid .note{color:inherit;opacity:.75}
.note{font-size:12px;color:var(--ink-2)}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:14px}
.panel-card{padding:18px 20px;min-width:0}
.panel-card h2{margin:0 0 8px;font-size:15px;font-weight:600;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.row-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:8px}.row-head h2{margin:0}
.legend{display:flex;gap:14px;font-size:12px;color:var(--ink-2);flex-wrap:wrap}.legend span{display:inline-flex;align-items:center;gap:6px}
.legend .sw{width:14px;height:8px;border-radius:3px;background:var(--c)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;font-weight:500;color:var(--ink-2);font-size:11.5px;padding:0 8px 8px;white-space:nowrap}
td{padding:7px 8px;border-top:1px solid var(--glass-edge);vertical-align:top}
tbody tr:hover td{background:var(--card)}td.n,th.n{text-align:right;white-space:nowrap}tr.total td{font-weight:600}
.scroll{overflow-x:auto}.scroll table{min-width:400px}
.steps{margin:0;padding-left:20px;display:flex;flex-direction:column;gap:8px;max-width:70ch}
.hint{font-size:11.5px;color:var(--ink-3);margin:10px 0 0}
svg.chart{width:100%;height:auto;display:block}
svg .lbl{font:13px var(--f-ui);fill:var(--ink)}svg .val,svg .ax{font:11px var(--f-num);fill:var(--ink-2)}
svg .s-end{fill:var(--ink)}svg .s-cogs{fill:var(--me)}svg .s-up{fill:var(--good)}svg .s-layer{fill:var(--me)}
svg .grid{stroke:var(--ink-3);stroke-opacity:.35}svg .link{stroke:var(--ink-3);stroke-dasharray:3 3}
svg rect:hover{filter:brightness(1.15)}
.i{flex:none;display:inline-grid;place-items:center;width:15px;height:15px;border-radius:50%;font-size:10px;font-weight:700;line-height:1;border:1px solid currentColor;opacity:.7;cursor:help}
.tip{position:fixed;z-index:30;left:0;top:0;max-width:min(300px,calc(100vw - 24px));padding:11px 13px;border-radius:14px;background:var(--solid);color:var(--solid-fg);font-size:12.5px;line-height:1.5;box-shadow:0 14px 34px -10px var(--shadow);pointer-events:none;opacity:0;transition:opacity .15s}
.tip.on{opacity:1}
.dock{position:fixed;z-index:5;left:50%;transform:translateX(-50%);bottom:16px;display:flex;gap:4px;padding:6px;border-radius:var(--r-pill);max-width:calc(100vw - 24px);overflow-x:auto}
.dock button{font:inherit;font-size:13px;font-weight:500;color:var(--ink-2);background:transparent;border:0;padding:9px 15px;border-radius:var(--r-pill);cursor:pointer;white-space:nowrap}
.dock button:hover{color:var(--ink)}.dock button[aria-current="page"]{background:var(--card-hi);color:var(--ink);box-shadow:0 4px 14px -6px var(--shadow)}
button:focus-visible,[tabindex]:focus-visible{outline:2px solid var(--me);outline-offset:2px}
@media (prefers-reduced-motion:reduce){.view.on{animation:none}.card,.tip{transition:none}.card.lift:hover{transform:none}}
@media (max-width:860px){.tiles{grid-template-columns:repeat(2,minmax(0,1fr))}.bar .mid{display:none}}
@media (max-width:520px){.who span{display:none}.tile .big{font-size:20px}.dock button{padding:9px 10px;font-size:12.5px}}
"""

JS = """
const TIPS=%s;
const tip=document.getElementById("tip");
function showTip(el){const h=TIPS[el.dataset.tip];if(!h)return;tip.textContent=h;tip.classList.add("on");
const r=el.getBoundingClientRect(),t=tip.getBoundingClientRect();let left=Math.max(12,Math.min(r.left+r.width/2-t.width/2,innerWidth-t.width-12));
let top=r.top-t.height-10;if(top<12)top=r.bottom+10;tip.style.left=left+"px";tip.style.top=top+"px"}
function hideTip(){tip.classList.remove("on")}
document.addEventListener("pointerover",e=>{const el=e.target.closest("[data-tip]");el?showTip(el):hideTip()});
document.addEventListener("focusin",e=>{const el=e.target.closest("[data-tip]");if(el)showTip(el)});
document.addEventListener("focusout",hideTip);document.addEventListener("keydown",e=>{if(e.key==="Escape")hideTip()});
addEventListener("scroll",hideTip,{passive:true});
const views=[...document.querySelectorAll(".view")],btns=[...document.querySelectorAll(".dock button")];
function show(name,keep){if(!views.some(v=>v.dataset.view===name))name=views[0].dataset.view;
views.forEach(v=>{const on=v.dataset.view===name;v.hidden=!on;v.classList.toggle("on",on)});
btns.forEach(b=>b.dataset.view===name?b.setAttribute("aria-current","page"):b.removeAttribute("aria-current"));
if(!keep){try{history.replaceState(null,"","#"+name)}catch(_){}scrollTo({top:0})}hideTip()}
btns.forEach(b=>b.addEventListener("click",()=>show(b.dataset.view)));
addEventListener("hashchange",()=>show(location.hash.slice(1),true));
const root=document.documentElement,themeBtn=document.getElementById("theme");
function setTheme(t){if(t)root.dataset.theme=t;else delete root.dataset.theme;themeBtn.textContent="Theme: "+(t||"auto");try{t?localStorage.setItem("iv-theme",t):localStorage.removeItem("iv-theme")}catch(_){}}
themeBtn.addEventListener("click",()=>{const cur=root.dataset.theme;setTheme(cur===undefined?"light":cur==="light"?"dark":null)});
const q=new URLSearchParams(location.search).get("theme");let saved=null;try{saved=localStorage.getItem("iv-theme")}catch(_){}
setTheme(q==="light"||q==="dark"?q:saved);
show(location.hash.slice(1)||%s,true);
"""


def render_html(b: Bundle, start_view: str = "overview") -> str:
    import json

    sections = {"overview": overview, "compare": compare_view, "layers": layers_view, "nrv": nrv_view,
                "entries": entries_view, "notes": notes_view}
    body = "".join(f'<div class="view" data-view="{k}"{"" if k == start_view else " hidden"}>{sections[k](b)}</div>' for k, _ in VIEWS)
    dock = "".join(f'<button type="button" data-view="{k}">{label}</button>' for k, label in VIEWS)
    room = '<i class="panel"></i><i class="rack"></i>' + "".join(f'<i class="box b{n}"></i>' for n in range(1, 6)) + \
        '<i class="lamp"></i><i class="plant"></i><i class="pallet"></i>'
    js = JS % (json.dumps(TIPS), json.dumps(start_view))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Inventory Valuation Report</title><style>{CSS}</style></head>
<body>
<div class="room" aria-hidden="true">{room}</div>
<div class="app">
<header class="bar glass"><div class="who"><b>IV</b><span>inv-valuation</span></div>
<div class="mid"><span class="orb" aria-hidden="true"></span>{esc(b.ds.company)}: {esc(METHOD_LABELS[b.method])}</div>
<button class="chip" id="theme" type="button" aria-label="Switch color theme">Theme: auto</button></header>
<main class="stage glass" id="stage">{body}</main>
</div>
<nav class="dock glass" aria-label="Views">{dock}</nav>
<div class="tip" id="tip" role="tooltip"></div>
<script>{js}</script>
</body></html>
"""
