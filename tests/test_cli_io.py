import csv
import io
import json
import re
from pathlib import Path

import pytest

from helpers import D
from inv_valuation.cli import main
from inv_valuation.demo import demo_dataset, write_demo
from inv_valuation.engine import run_all
from inv_valuation.html_report import render_html
from inv_valuation.loaders import load_csvs, load_project, parse_movements, parse_periods, parse_policy
from inv_valuation.model import ValuationError
from inv_valuation.pipeline import build, tables_for
from inv_valuation.render import to_csv, to_json, to_markdown, to_text

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "fernhollow" / "project.toml"


@pytest.fixture
def demo_dir(tmp_path):
    write_demo(tmp_path)
    return tmp_path


# loaders ------------------------------------------------------------------


def test_project_toml_matches_builtin_demo(demo_dir):
    a, b = load_project(demo_dir / "project.toml"), demo_dataset()
    assert len(a.movements) == len(b.movements) and a.company == b.company
    assert run_all(a)["fifo"].summary == run_all(b)["fifo"].summary


def test_shipped_example_matches_builtin_demo():
    from inv_valuation.demo import FILES

    for name, text in FILES.items():
        assert (PROJECT.parent / name).read_text(encoding="utf-8") == text, name


def test_load_csvs(demo_dir):
    ds = load_csvs(demo_dir / "items.csv", demo_dir / "movements.csv", demo_dir / "periods.csv", demo_dir / "nrv.csv",
                   demo_dir / "landed_costs.csv")
    assert len(ds.items) == 4 and len(ds.landed) == 4 and ds.policy.negative_inventory == "reject"


def test_inline_toml_tables(tmp_path):
    p = tmp_path / "p.toml"
    p.write_text("""method = "lifo_periodic"
[policy]
negative_inventory = "allow"
[[items]]
sku = "Z"
[[periods]]
name = "Q1"
start = 2026-01-01
end = 2026-03-31
[[movements]]
id = "R1"
date = 2026-01-05
type = "receipt"
sku = "Z"
qty = 3
unit_cost = "2.10"
""", encoding="utf-8")
    ds = load_project(p)
    assert ds.method == "lifo_periodic" and ds.policy.negative_inventory == "allow"
    assert ds.movements[0].unit_cost == D("2.10")


@pytest.mark.parametrize("row,msg", [
    ({"id": "X", "date": "2026-01-01", "type": "teleport", "sku": "A", "qty": "1"}, "unknown type"),
    ({"id": "X", "date": "2026-01-01", "type": "issue", "sku": "A", "qty": "-1"}, "positive"),
    ({"id": "X", "date": "2026-01-01", "type": "receipt", "sku": "A", "qty": "1"}, "needs unit_cost"),
    ({"id": "X", "date": "01/02/2026", "type": "issue", "sku": "A", "qty": "1"}, "bad date"),
    ({"id": "X", "date": "2026-01-01", "type": "transfer", "sku": "A", "qty": "1"}, "to_location"),
    ({"id": "X", "date": "2026-01-01", "type": "return_vendor", "sku": "A", "qty": "1"}, "needs ref"),
    ({"id": "X", "date": "2026-01-01", "type": "adjustment", "sku": "A", "qty": "0"}, "cannot be zero"),
    ({"id": "X", "date": "2026-01-01", "type": "adjustment", "sku": "A", "qty": "2"}, "positive adjustment"),
    ({"id": "X", "date": "2026-01-01", "type": "issue", "sku": "A", "qty": "abc"}, "bad number"),
])
def test_movement_validation(row, msg):
    with pytest.raises(ValuationError, match=msg):
        parse_movements([row])


def test_duplicate_ids_and_overlapping_periods():
    row = {"id": "X", "date": "2026-01-01", "type": "issue", "sku": "A", "qty": "1"}
    with pytest.raises(ValuationError, match="duplicate"):
        parse_movements([row, row])
    with pytest.raises(ValuationError, match="overlap"):
        parse_periods([{"name": "a", "start": "2026-01-01", "end": "2026-01-31"}, {"name": "b", "start": "2026-01-15", "end": "2026-02-15"}])


def test_bad_policy():
    with pytest.raises(ValuationError, match="negative_inventory"):
        parse_policy({"negative_inventory": "sometimes"})


def test_movement_outside_periods(demo_dir):
    text = (demo_dir / "movements.csv").read_text(encoding="utf-8") + "Z1,2027-01-01,issue,MUG-12,1,,,MAIN,,,,,\n"
    (demo_dir / "movements.csv").write_text(text, encoding="utf-8")
    with pytest.raises(ValuationError, match="outside every period"):
        load_project(demo_dir / "project.toml")


# renderers ----------------------------------------------------------------


@pytest.fixture(scope="module")
def bundle():
    return build(demo_dataset())


@pytest.mark.parametrize("command", ["value", "cogs", "compare", "nrv", "entries"])
def test_tables_render_in_every_format(bundle, command):
    tables = tables_for(command, bundle, audit=True)
    assert tables and all(t.rows for t in tables)
    assert to_text(tables).strip()
    assert to_markdown(tables).count("## ") == len(tables)
    doc = json.loads(to_json(tables))
    assert set(doc["tables"]) == {t.key for t in tables}
    rows = list(csv.reader(io.StringIO(to_csv(tables))))
    assert any(r == tables[0].columns for r in rows)


def test_unknown_period(bundle):
    with pytest.raises(ValuationError, match="unknown period"):
        tables_for("value", bundle, period="1999-01")


def test_compare_table_has_all_methods(bundle):
    t = tables_for("compare", bundle)[0]
    assert len(t.rows) == 7


def test_html_is_self_contained(bundle):
    page = render_html(bundle)
    assert page.startswith("<!doctype html>")
    assert not re.search(r"https?://", page)
    assert "<link" not in page and " src=" not in page and "@import" not in page
    assert page.count("<svg") >= 4
    assert "prefers-reduced-motion" in page and 'data-theme="dark"' in page and 'id="theme"' in page
    for view in ("overview", "compare", "layers", "nrv", "entries", "notes"):
        assert f'data-view="{view}"' in page


def test_html_escapes_company_name():
    ds = demo_dataset()
    ds.company = "<script>alert(1)</script>"
    page = render_html(build(ds))
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page


# CLI ----------------------------------------------------------------------


@pytest.mark.parametrize("command", ["value", "cogs", "compare", "nrv", "entries"])
@pytest.mark.parametrize("fmt", ["text", "csv", "json", "md"])
def test_cli_commands(command, fmt, capsys):
    assert main([command, "--project", str(PROJECT), "--format", fmt]) == 0
    out = capsys.readouterr().out
    assert out.strip()
    if fmt == "json":
        assert json.loads(out)["meta"]["command"] == command


def test_cli_demo_text(capsys):
    assert main(["demo"]) == 0
    assert "LIFO reserve" in capsys.readouterr().out


def test_cli_demo_writes_data_and_html(tmp_path, capsys):
    out = tmp_path / "r.html"
    assert main(["demo", "--write-data", str(tmp_path / "data"), "--format", "html", "-o", str(out)]) == 0
    assert (tmp_path / "data" / "project.toml").exists()
    assert "<svg" in out.read_text(encoding="utf-8")


def test_cli_csv_inputs_and_overrides(demo_dir, capsys):
    args = ["nrv", "--items", str(demo_dir / "items.csv"), "--movements", str(demo_dir / "movements.csv"),
            "--periods", str(demo_dir / "periods.csv"), "--nrv", str(demo_dir / "nrv.csv"),
            "--nrv-level", "category", "--nrv-reversal", "no_reversal", "--format", "json"]
    assert main(args) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["meta"]["policy"] == {"negative_inventory": "reject", "nrv_level": "category", "nrv_reversal": "no_reversal"}
    assert {r["key"] for r in doc["tables"]["nrv"]["rows"]} == {"drinkware", "lighting", "apparel", "gear"}


@pytest.mark.parametrize("method", ["fifo", "lifo_perpetual", "lifo_periodic", "moving_average", "weighted_average_periodic", "specific_id", "fifo_periodic"])
def test_cli_every_method(method, capsys):
    assert main(["value", "--project", str(PROJECT), "--method", method, "--format", "json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["meta"]["method"] == method


def test_cli_entries_detail_and_audit(capsys):
    assert main(["entries", "--project", str(PROJECT), "--detail"]) == 0
    assert "Receipt R1" in capsys.readouterr().out
    assert main(["cogs", "--project", str(PROJECT), "--audit"]) == 0
    assert "audit trail" in capsys.readouterr().out


def test_cli_errors_exit_2(tmp_path, capsys):
    assert main(["value"]) == 2
    assert "give --project" in capsys.readouterr().err
    assert main(["value", "--project", str(tmp_path / "missing.toml")]) == 2
    assert main(["value", "--project", str(PROJECT), "--period", "2030-01"]) == 2


def test_cli_negative_reject_message(tmp_path, capsys):
    write_demo(tmp_path)
    mv_path = tmp_path / "movements.csv"
    mv_path.write_text(mv_path.read_text(encoding="utf-8") + "X1,2026-03-30,issue,LANT-LED,500,,30,MAIN,,,LAN-C,,\n", encoding="utf-8")
    assert main(["value", "--project", str(tmp_path / "project.toml")]) == 2
    assert "negative_inventory = reject" in capsys.readouterr().err
    assert main(["value", "--project", str(tmp_path / "project.toml"), "--negative", "allow"]) == 0
    assert "pending true-up" in capsys.readouterr().out
    assert main(["compare", "--project", str(tmp_path / "project.toml"), "--negative", "allow"]) == 0
    out = capsys.readouterr().out
    assert "Methods left out" in out and "periodic methods cannot value it" in out


def test_cli_module_entry_point():
    import subprocess
    import sys

    res = subprocess.run([sys.executable, "-m", "inv_valuation", "--version"], capture_output=True, text=True,
                         cwd=ROOT, env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
    assert res.returncode == 0 and "0.1.0" in res.stdout
