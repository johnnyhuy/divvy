"""Independent synthetic arithmetic for the offline analytics API."""

import json
from datetime import date
from decimal import Decimal

import pytest

from divvy_ui.analytics import (
    drawdown,
    look_through,
    multi_period_returns,
    value_holdings,
)
from divvy_ui.performance import InMemoryMarketData, MarketDataError


def test_windows_reuse_history_and_income():
    trade = {
        "code": "SYN",
        "market": "ASX",
        "name": "Synthetic",
        "date": date(2023, 1, 1),
        "type": "Buy",
        "qty": Decimal(2),
        "price": Decimal(8),
        "currency": "AUD",
        "brokerage": Decimal(0),
        "brokerage_currency": "AUD",
        "fx": Decimal(1),
    }
    data = InMemoryMarketData(
        prices={
            ("ASX", "SYN"): {"2023-12-31": "10", "2024-12-31": "12", "2025-12-31": "9"}
        }
    )
    periods = {
        "both": ("2024-01-01", "2025-12-31"),
        "last": ("2025-01-01", "2025-12-31"),
    }
    income = {"code": "SYN", "market": "ASX", "date": "2025-03-01", "amount": "3"}
    result = multi_period_returns(
        iter([trade]), periods, market_data=data, income_events=iter([income])
    )
    json.dumps(result)
    # Two units. (18 - 20 + 3) / 20 and (18 - 24 + 3) / 24.
    assert Decimal(result["both"]["portfolio"]["total_return_pct"]) == Decimal(".05")
    assert Decimal(result["last"]["portfolio"]["total_return_pct"]) == Decimal("-.125")
    with pytest.raises(MarketDataError):
        multi_period_returns(
            [trade], periods, market_data=InMemoryMarketData(prices={})
        )


def test_deepest_decline_and_first_recovery():
    levels = {
        "2025-01-01": "100",
        "2025-01-02": "90",
        "2025-01-03": "120",
        "2025-01-04": "120",
        "2025-01-06": "90",
        "2025-01-09": "120",
        "2025-01-10": "108",
    }
    assert drawdown(dict(reversed(levels.items()))) == {
        "max_drawdown": "-0.25",
        "current_drawdown": "-0.1",
        "peak_date": "2025-01-04",
        "trough_date": "2025-01-06",
        "recovery_date": "2025-01-09",
        "days_to_recover": 3,
    }
    levels["2025-01-11"] = 0
    result = drawdown(levels)
    assert result["max_drawdown"] == "-1"
    assert result["recovery_date"] is result["days_to_recover"] is None
    assert drawdown({"2025-01-01": 1})["peak_date"] is None


def test_cross_rates_and_explicit_overlap():
    # 50 USD and 80 EUR each buy 100 AUD. Direct X adds 20 USD.
    snapshot = value_holdings(
        {"F": ("50", "USD"), "G": ("80", "EUR"), "X": ("40", "AUD")},
        {"USD": "0.5", "EUR": "0.8"},
        base="USD",
    )
    json.dumps(snapshot)
    assert snapshot["currency"] == "USD"
    assert Decimal(snapshot["total"]) == 120
    assert {k: Decimal(v) for k, v in snapshot["values"].items()} == {
        "F": 50,
        "G": 50,
        "X": 20,
    }
    rows = look_through(
        snapshot["values"],
        {
            "F": {"X": "0.2", "H": "0.8"},
            "H": {"X": "0.5", "Y": "0.5"},
            "G": {"X": "0.8", "Z": "0.2"},
        },
    )
    json.dumps(rows)
    # X gets 10 + 20 via F, 40 via G and 20 directly.
    assert Decimal(rows["X"]["value"]) == 90
    assert rows["X"]["weight"] == "0.75"
    assert {k: Decimal(v) for k, v in rows["X"]["sources"].items()} == {
        "F": 30,
        "G": 40,
        "X": 20,
    }
    assert rows["X"]["overlap"] and not rows["Y"]["overlap"]
    assert sum(Decimal(r["value"]) for r in rows.values()) == 120
    assert look_through({"F": 100}, {})["F"]["sources"] == {"F": "100"}


@pytest.mark.parametrize("bad", [None, 0, -1, "NaN", "Infinity", True, 0.5])
def test_no_unreliable_rates_or_initial_levels(bad):
    with pytest.raises((ValueError, TypeError)):
        value_holdings({"X": (1, "USD")}, {"USD": bad})
    with pytest.raises((ValueError, TypeError)):
        drawdown({"2025-01-01": bad})


@pytest.mark.parametrize(
    "members", [{"X": "0.99"}, {"X": "1.1"}, {"X": -1, "Y": 2}, {"F": 1}]
)
def test_no_inferred_or_circular_weights(members):
    with pytest.raises(ValueError):
        look_through({"F": 100}, {"F": members})


def test_missing_inputs():
    with pytest.raises(ValueError, match="Missing FX"):
        value_holdings({"X": (1, "USD")}, {})
    with pytest.raises(ValueError, match="Income event"):
        multi_period_returns(
            [],
            {"year": ("2025-01-01", "2025-12-31")},
            market_data=InMemoryMarketData(prices={}),
            income_events=[{"code": "X"}],
        )
