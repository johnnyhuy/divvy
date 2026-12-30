from decimal import Decimal
from pathlib import Path

from divvy_ui.csv_import import load_trades_from_csv_text
from divvy_ui.report import build_report

DEMO = Path(__file__).resolve().parent.parent / "samples" / "demo-trades.synthetic.csv"


def test_holdings_total_is_an_exact_decimal_sum():
    report = build_report(load_trades_from_csv_text(DEMO.read_text()), 2026)
    expected = sum(Decimal(h["cost_base"]) for h in report["holdings"])
    assert Decimal(report["holdings_cost_total"]) == expected
    assert report["holdings_cost_total_display"].startswith("$")
    assert report["parcel_total"] == sum(h["parcel_count"] for h in report["holdings"])


def test_losses_are_shown_with_the_sign_before_the_currency():
    report = build_report(load_trades_from_csv_text(DEMO.read_text()), 2026)
    losses = [row["losses_display"] for row in report["eofy"]["by_holding"]]
    assert "-$54.00" in losses
    assert not any("$-" in value for value in losses)
