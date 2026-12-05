import pytest

from helpers import make_ds, mv


@pytest.fixture
def textbook():
    """Beginning inventory plus three purchases and two sales (hand-checked in test_examples)."""
    return make_ds([
        mv("BEG", "2026-01-01", "opening", 100, unit_cost="10.00"),
        mv("P1", "2026-01-05", "receipt", 200, unit_cost="11.00"),
        mv("S1", "2026-01-12", "issue", 150, unit_price="20.00"),
        mv("P2", "2026-01-18", "receipt", 300, unit_cost="12.00"),
        mv("S2", "2026-01-25", "issue", 350, unit_price="20.00"),
        mv("P3", "2026-01-28", "receipt", 100, unit_cost="13.00"),
    ])
