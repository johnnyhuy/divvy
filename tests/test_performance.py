"""Hand-verified synthetic tests for portfolio performance and FX contribution."""
from __future__ import annotations

import csv
import io
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from cgt import D, TradeError, fy_summary, load_trades, run
from divvy_ui.performance import (
    CallableMarketData,
    InMemoryMarketData,
    MarketDataError,
    MarketDataProvider,
    PerformanceError,
    annualise_return,
    calculate_performance,
    export_performance_csv,
    format_performance_table,
    load_income_register_events,
    main,
    synthetic_demo_income,
    synthetic_demo_market_data,
)

ROOT = Path(__file__).resolve().parent.parent
DEMO_CSV = ROOT / "samples" / "demo-trades.synthetic.csv"
TOL = Decimal("1e-22")


def make_trade(
    code: str,
    day: str,
    typ: str,
    qty: str,
    price: str | None = "0",
    *,
    market: str = "ASX",
    name: str = "SYNTHETIC Holding",
    currency: str = "AUD",
    brokerage: str = "0",
    brokerage_currency: str = "AUD",
    fx: str | None = "1",
) -> dict[str, object]:
    return {
        "code": code,
        "market": market,
        "name": name,
        "date": date.fromisoformat(day),
        "type": typ,
        "qty": D(qty),
        "price": None if price is None else D(price),
        "currency": currency,
        "brokerage": D(brokerage),
        "brokerage_currency": brokerage_currency,
        "fx": None if fx is None else D(fx),
    }


def assert_close(
    actual: str | Decimal, expected: str | Decimal, tol: Decimal = TOL
) -> None:
    diff = abs(D(actual) - D(expected))
    assert diff <= tol, f"expected {expected}, got {actual} (diff {diff})"


def test_aud_buy_and_hold_with_income_franking_and_benchmark():
    trades = [make_trade("SYNA", "2024-01-15", "Buy", "100", "9.50", brokerage="10")]
    market_data = InMemoryMarketData(
        prices={("ASX", "SYNA"): {"2025-06-30": "10.00", "2026-06-30": "11.00"}},
        benchmarks={"SYN_ASX200": {"2025-06-30": "100.00", "2026-06-30": "112.00"}},
    )
    income = [
        {
            "code": "SYNA",
            "market": "ASX",
            "date": date(2025, 10, 15),
            "amount": Decimal("50.00"),
            "currency": "AUD",
            "franking_credit": Decimal("21.43"),
        }
    ]

    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=market_data,
        income_events=income,
        benchmark="SYN_ASX200",
    )
    assert report["period"] == {
        "start_date": "2025-07-01",
        "end_date": "2026-06-30",
        "opening_as_of": "2025-06-30",
        "closing_as_of": "2026-06-30",
        "period_days": 365,
        "active_days": 365,
        "is_sub_year": False,
    }
    p = report["portfolio"]
    # Opening $1,000, closing $1,100, cash dividend $50, zero period fees, zero FX.
    assert_close(p["opening_value_aud"], Decimal(1000))
    assert_close(p["closing_value_aud"], Decimal(1100))
    assert_close(p["average_capital_aud"], Decimal(1000))
    assert_close(p["capital_gain_aud"], Decimal(100))
    assert_close(p["income_aud"], Decimal(50))
    assert_close(p["franking_credits_aud"], Decimal("21.43"))
    assert_close(p["currency_gain_aud"], Decimal(0))
    assert_close(p["fees_aud"], Decimal(0))
    assert_close(p["net_return_aud"], Decimal(150))
    assert_close(p["total_return_pct"], Decimal("0.15"))
    assert_close(p["annualised_return_pct"], Decimal("0.15"))
    assert p["total_return_pct_display"] == "+15.00%"
    assert p["annualised_return_pct_display"] == "+15.00%"

    bench = report["benchmark"]
    assert bench["name"] == "SYN_ASX200"
    assert_close(bench["total_return_pct"], Decimal("0.12"))
    assert_close(bench["annualised_return_pct"], Decimal("0.12"))
    assert_close(bench["excess_total_return_pct"], Decimal("0.03"))
    assert_close(bench["excess_annualised_return_pct"], Decimal("0.03"))

    grossed = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=market_data,
        income_events=income,
        benchmark="SYN_ASX200",
        include_franking_credits=True,
    )
    gp = grossed["portfolio"]
    assert_close(gp["income_aud"], Decimal("71.43"))
    assert_close(gp["net_return_aud"], Decimal("171.43"))
    assert_close(gp["total_return_pct"], Decimal("0.17143"))
    assert_close(grossed["benchmark"]["excess_total_return_pct"], Decimal("0.05143"))


@pytest.mark.parametrize(
    "p0,p1,fx0,fx1,exp_cap,exp_fx,exp_net",
    [
        # Both local price (+20%) and USD strengthen (AUD/USD 0.80 -> 0.64):
        # V0 = 1000/0.80 = 1250; V1 = 1200/0.64 = 1875; net = +625
        # capital = (1200-1000)/0.64 = 312.50; fx = 1000*(1/0.64 - 1/0.80) = 312.50
        ("100", "120", "0.80", "0.64", "312.50", "312.50", "625.00"),
        # Pure FX gain (AUD weakens, local price flat):
        ("100", "100", "0.80", "0.64", "0", "312.50", "312.50"),
        # Pure FX loss (AUD strengthens 0.64 -> 0.80, local price flat):
        ("100", "100", "0.64", "0.80", "0", "-312.50", "-312.50"),
        # Pure local capital gain (FX flat at 0.80):
        ("100", "120", "0.80", "0.80", "250.00", "0", "250.00"),
    ],
)
def test_usd_currency_contribution_hand_calculations(
    p0, p1, fx0, fx1, exp_cap, exp_fx, exp_net
):
    trades = [
        make_trade(
            "SYNC",
            "2025-01-10",
            "Buy",
            "10",
            "95",
            market="NASDAQ",
            currency="USD",
            fx="0.75",
        )
    ]
    market_data = InMemoryMarketData(
        prices={("NASDAQ", "SYNC"): {"2025-06-30": p0, "2026-06-30": p1}},
        fx_rates={"USD": {"2025-06-30": fx0, "2026-06-30": fx1}},
    )
    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=market_data,
    )
    p = report["portfolio"]
    assert_close(p["capital_gain_aud"], Decimal(exp_cap))
    assert_close(p["currency_gain_aud"], Decimal(exp_fx))
    assert_close(p["net_return_aud"], Decimal(exp_net))
    assert_close(
        D(p["capital_gain_aud"]) + D(p["currency_gain_aud"]),
        D(p["closing_value_aud"]) - D(p["opening_value_aud"]),
    )


def test_intraperiod_usd_buy_partial_sell_fees_dividend_and_cash_conservation():
    """Exact hand calculation of multi-date cash flows, FX moves, and weighted capital."""
    trades = [
        make_trade(
            "SYNC",
            "2025-09-01",
            "Buy",
            "10",
            "50.00",
            market="NASDAQ",
            currency="USD",
            brokerage="5",
            brokerage_currency="USD",
            fx="0.65",
        ),
        make_trade(
            "SYNC",
            "2026-03-15",
            "Sell",
            "-4",
            "70.00",
            market="NASDAQ",
            currency="USD",
            brokerage="5",
            brokerage_currency="USD",
            fx="0.60",
        ),
    ]
    market_data = InMemoryMarketData(
        prices={("NASDAQ", "SYNC"): {"2026-06-30": "80.00"}},
        fx_rates={"USD": {"2026-05-01": "0.625", "2026-06-30": "0.70"}},
    )
    income = [
        {
            "code": "SYNC",
            "market": "NASDAQ",
            "date": "2026-05-01",
            "amount": "15.00",
            "currency": "USD",
            # fx_rate omitted intentionally -> resolved via market_data.get_fx_rate
        }
    ]

    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=market_data,
        income_events=income,
    )
    p = report["portfolio"]

    # Independent hand calculations:
    buy_principal_aud = Decimal(500) / Decimal("0.65")
    buy_fee_aud = Decimal(5) / Decimal("0.65")
    buy_cash_out = buy_principal_aud + buy_fee_aud

    sell_gross_aud = Decimal(280) / Decimal("0.60")
    sell_fee_aud = Decimal(5) / Decimal("0.60")
    sell_cash_in = sell_gross_aud - sell_fee_aud

    close_val_aud = Decimal(480) / Decimal("0.70")
    div_aud = Decimal(15) / Decimal("0.625")  # 24.00

    # Realised 4 shares (basis $200 USD @ 0.65, sold $280 USD @ 0.60):
    cap_realised = Decimal(80) / Decimal("0.60")
    fx_realised = Decimal(200) * (Decimal(1) / Decimal("0.60") - Decimal(1) / Decimal("0.65"))

    # Unrealised 6 shares (basis $300 USD @ 0.65, closing $480 USD @ 0.70):
    cap_unrealised = Decimal(180) / Decimal("0.70")
    fx_unrealised = Decimal(300) * (Decimal(1) / Decimal("0.70") - Decimal(1) / Decimal("0.65"))

    exp_cap = cap_realised + cap_unrealised
    exp_fx = fx_realised + fx_unrealised
    exp_fees = buy_fee_aud + sell_fee_aud
    exp_net = exp_cap + div_aud + exp_fx - exp_fees

    # Cash conservation identity: V1 + net_sells + income - total_buys == net_return
    assert_close(close_val_aud + sell_cash_in + div_aud - buy_cash_out, exp_net)

    assert_close(p["opening_value_aud"], Decimal(0))
    assert_close(p["closing_value_aud"], close_val_aud)
    assert_close(p["capital_gain_aud"], exp_cap)
    assert_close(p["income_aud"], div_aud)
    assert_close(p["currency_gain_aud"], exp_fx)
    assert_close(p["fees_aud"], exp_fees)
    assert_close(p["net_return_aud"], exp_net)

    # Active days: 2025-09-01..2026-03-15 inclusive = 196 days at buy_cash_out;
    # 2026-03-16..2026-06-30 inclusive = 107 days at 60% of buy_cash_out.
    days_before_sell = (date(2026, 3, 15) - date(2025, 9, 1)).days + 1
    days_after_sell = (date(2026, 6, 30) - date(2026, 3, 16)).days + 1
    assert days_before_sell == 196
    assert days_after_sell == 107
    exp_active_days = 303
    exp_avg_cap = (
        buy_cash_out * Decimal(196) + (buy_cash_out * Decimal("0.6")) * Decimal(107)
    ) / Decimal(exp_active_days)
    assert report["period"]["active_days"] == exp_active_days
    assert report["period"]["is_sub_year"] is True
    assert_close(p["average_capital_aud"], exp_avg_cap)

    exp_total_pct = exp_net / exp_avg_cap
    exp_ann_pct = annualise_return(exp_total_pct, exp_active_days)
    assert_close(p["total_return_pct"], exp_total_pct)
    assert_close(p["annualised_return_pct"], exp_ann_pct)
    # Additive reconciliation of both period % and annualised % components:
    assert_close(
        D(p["capital_return_pct"])
        + D(p["income_return_pct"])
        + D(p["currency_return_pct"])
        - D(p["fees_return_pct"]),
        D(p["total_return_pct"]),
    )
    assert_close(
        D(p["annualised_capital_pct"])
        + D(p["annualised_income_pct"])
        + D(p["annualised_currency_pct"])
        - D(p["annualised_fees_pct"]),
        D(p["annualised_return_pct"]),
    )


def test_early_full_exit_keeps_capital_positive_and_needs_no_closing_price():
    trades = [
        make_trade("SYNA", "2025-01-01", "Buy", "100", "100"),
        make_trade("SYNA", "2025-07-10", "Sell", "-100", "200"),
    ]
    # Note: no closing price on 2026-06-30 needed because position is closed.
    market_data = InMemoryMarketData(
        prices={("ASX", "SYNA"): {"2025-06-30": "100.00"}}
    )
    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=market_data,
    )
    p = report["portfolio"]
    assert report["period"]["active_days"] == 10
    assert_close(p["average_capital_aud"], Decimal(10000))
    assert_close(p["net_return_aud"], Decimal(10000))
    assert_close(p["total_return_pct"], Decimal(1))


def test_multi_year_sub_year_zero_return_and_single_day_annualisation():
    # 2-year exact (730 days): 2024-07-01..2026-06-30, +21% total -> +10% p.a.
    trades = [make_trade("SYNA", "2024-06-30", "Buy", "100", "100")]
    md = InMemoryMarketData(
        prices={
            ("ASX", "SYNA"): {
                "2024-06-30": "100",
                "2024-12-31": "105",
                "2026-06-30": "121",
            }
        },
        benchmarks={
            "SYN_IDX": {
                "2024-06-30": "100",
                "2026-06-30": "144",  # +44% over 2y -> +20% p.a.
            }
        },
    )
    two_year = calculate_performance(
        trades,
        start_date="2024-07-01",
        end_date="2026-06-30",
        market_data=md,
        benchmark="SYN_IDX",
    )
    assert two_year["period"]["period_days"] == 730
    assert_close(two_year["portfolio"]["total_return_pct"], Decimal("0.21"))
    assert_close(two_year["portfolio"]["annualised_return_pct"], Decimal("0.10"))
    assert_close(two_year["benchmark"]["annualised_return_pct"], Decimal("0.20"))
    assert_close(
        two_year["benchmark"]["excess_annualised_return_pct"], Decimal("-0.10")
    )

    # Sub-year (184 days): 2024-07-01..2024-12-31, +5% -> (1.05)^(365/184) - 1
    sub_year = calculate_performance(
        trades, start_date="2024-07-01", end_date="2024-12-31", market_data=md
    )
    assert sub_year["period"]["period_days"] == 184
    assert sub_year["period"]["is_sub_year"] is True
    exp_sub_ann = (Decimal("1.05").ln() * Decimal(365) / Decimal(184)).exp() - Decimal(1)
    assert_close(sub_year["portfolio"]["annualised_return_pct"], exp_sub_ann)

    # Zero net return with offsetting capital (+20%) and FX (-20%) over 730 days:
    # Buy 10 shares @ $100 USD (FX=1.00 -> $1000 AUD). End @ $120 USD (FX=1.20 -> $1000 AUD).
    # capital = (1200-1000)/1.20 = +166.666... AUD (+1/6); fx = 1000*(1/1.20 - 1) = -166.666... (-1/6).
    fx_trades = [
        make_trade(
            "SYNC",
            "2024-06-30",
            "Buy",
            "10",
            "100",
            market="NASDAQ",
            currency="USD",
            fx="1.00",
        )
    ]
    fx_md = InMemoryMarketData(
        prices={("NASDAQ", "SYNC"): {"2024-06-30": "100", "2026-06-30": "120"}},
        fx_rates={"USD": {"2024-06-30": "1.00", "2026-06-30": "1.20"}},
    )
    zero_net = calculate_performance(
        fx_trades, start_date="2024-07-01", end_date="2026-06-30", market_data=fx_md
    )
    zp = zero_net["portfolio"]
    assert_close(zp["total_return_pct"], Decimal(0))
    assert_close(zp["annualised_return_pct"], Decimal(0))
    # L'Hopital limit scale = 365/730 = 0.5 -> +1/12 and -1/12
    assert_close(zp["annualised_capital_pct"], Decimal(1) / Decimal(12))
    assert_close(zp["annualised_currency_pct"], Decimal(-1) / Decimal(12))

    # Single-day round-trip (period_days == 1):
    day_trades = [
        make_trade("SYNA", "2025-07-01", "Buy", "100", "100"),
        make_trade("SYNA", "2025-07-01", "Sell", "-100", "101"),
    ]
    one_day = calculate_performance(
        day_trades,
        start_date="2025-07-01",
        end_date="2025-07-01",
        market_data=InMemoryMarketData(),
    )
    assert one_day["period"]["period_days"] == 1
    assert one_day["period"]["active_days"] == 1
    assert_close(one_day["portfolio"]["total_return_pct"], Decimal("0.01"))


def test_split_adjustment_crypto_and_lifo_vs_fifo_reconciliation():
    trades = [
        make_trade("SYNA", "2025-06-15", "Buy", "10", "10"),
        make_trade("SYNA", "2025-08-01", "Split", "10", None),  # 2:1 -> 20 shares
        make_trade("SYNA", "2025-10-01", "Adjustment", "0", "-5"),  # AMIT cost-base only
        make_trade(
            "SYND",
            "2025-11-01",
            "Buy",
            "0.5",
            "1",
            market="CRYPTO",
            currency="SYND",
            brokerage="2",
            brokerage_currency="AUD",
            fx="80000",
        ),
        # Foreign holding bought in two lots at different FX, partially sold
        make_trade(
            "SYNC",
            "2025-07-10",
            "Buy",
            "5",
            "100",
            market="NASDAQ",
            currency="USD",
            fx="0.80",
        ),
        make_trade(
            "SYNC",
            "2025-09-10",
            "Buy",
            "5",
            "120",
            market="NASDAQ",
            currency="USD",
            fx="0.60",
        ),
        make_trade(
            "SYNC",
            "2025-12-10",
            "Sell",
            "-5",
            "130",
            market="NASDAQ",
            currency="USD",
            fx="0.65",
        ),
    ]
    md = InMemoryMarketData(
        prices={
            ("ASX", "SYNA"): {"2025-06-30": "12", "2026-06-30": "7"},  # 10*12=120 -> 20*7=140 (+20)
            ("CRYPTO", "SYND"): {"2026-06-30": "92000"},  # 0.5*92000=46000 vs 40000 (+6000 - $2 fee)
            ("NASDAQ", "SYNC"): {"2026-06-30": "140"},
        },
        fx_rates={"USD": {"2026-06-30": "0.70"}},
    )
    fifo = calculate_performance(
        trades, start_date="2025-07-01", end_date="2026-06-30", market_data=md, method="fifo"
    )
    lifo = calculate_performance(
        trades, start_date="2025-07-01", end_date="2026-06-30", market_data=md, method="lifo"
    )

    by_code = {h["code"]: h for h in fifo["holdings"]}
    # SYNA: split preserved opening value $120, closing 20 * $7 = $140, AMIT did not skew market return.
    assert_close(by_code["SYNA"]["opening_qty"], Decimal(10))
    assert_close(by_code["SYNA"]["closing_qty"], Decimal(20))
    assert_close(by_code["SYNA"]["capital_gain_aud"], Decimal(20))
    assert_close(by_code["SYNA"]["currency_gain_aud"], Decimal(0))

    # SYND crypto: AUD-quoted -> zero currency contribution, +$6,000 capital - $2 fee = +$5,998.
    assert by_code["SYND"]["currency"] == "AUD"
    assert_close(by_code["SYND"]["capital_gain_aud"], Decimal(6000))
    assert_close(by_code["SYND"]["currency_gain_aud"], Decimal(0))
    assert_close(by_code["SYND"]["fees_aud"], Decimal(2))
    assert_close(by_code["SYND"]["net_return_aud"], Decimal(5998))

    # Cash conservation: FIFO and LIFO must produce identical portfolio net return AUD!
    assert_close(fifo["portfolio"]["net_return_aud"], lifo["portfolio"]["net_return_aud"])

    # Sum of holding portfolio contributions equals portfolio total_return_pct:
    contrib_sum = sum(D(h["portfolio_contribution_pct"]) for h in fifo["holdings"])
    assert_close(contrib_sum, D(fifo["portfolio"]["total_return_pct"]))


def test_injectable_callable_provider_staleness_and_fail_closed_guards():
    def price_fn(market: str, code: str, as_of: date) -> Decimal:
        if (market, code) == ("ASX", "SYNA"):
            return Decimal(10) if as_of == date(2025, 6, 30) else Decimal(12)
        raise MarketDataError("unknown security")

    provider = CallableMarketData(
        price_fn=price_fn,
        benchmark_fn=lambda name, as_of: Decimal(100)
        if as_of == date(2025, 6, 30)
        else Decimal(108),
    )
    assert isinstance(provider, MarketDataProvider)

    trades = [make_trade("SYNA", "2025-01-01", "Buy", "10", "9")]
    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=provider,
        benchmark="SYN_BENCH",
    )
    assert_close(report["portfolio"]["total_return_pct"], Decimal("0.20"))
    assert_close(report["benchmark"]["excess_total_return_pct"], Decimal("0.12"))

    # Default max_staleness_days=0 fails closed on weekend/missing exact date:
    strict_md = InMemoryMarketData(
        prices={("ASX", "SYNA"): {"2025-06-27": "10", "2026-06-26": "12"}}
    )
    with pytest.raises(MarketDataError, match="missing price for SYNA.ASX"):
        calculate_performance(
            trades, start_date="2025-07-01", end_date="2026-06-30", market_data=strict_md
        )

    # Explicit opt-in staleness resolves prior Friday close cleanly:
    stale_md = InMemoryMarketData(
        prices={("ASX", "SYNA"): {"2025-06-27": "10", "2026-06-26": "12"}},
        max_staleness_days=4,
    )
    stale_report = calculate_performance(
        trades, start_date="2025-07-01", end_date="2026-06-30", market_data=stale_md
    )
    assert_close(stale_report["portfolio"]["total_return_pct"], Decimal("0.20"))

    # Reject float amounts, non-positive prices, bad date order, missing FX, oversell:
    with pytest.raises(MarketDataError):
        InMemoryMarketData(prices={("ASX", "SYNA"): {"2025-06-30": 10.5}})
    with pytest.raises(MarketDataError):
        InMemoryMarketData(prices={("ASX", "SYNA"): {"2025-06-30": "0"}})
    with pytest.raises(PerformanceError, match="cannot be after"):
        calculate_performance(
            trades, start_date="2026-07-01", end_date="2026-06-30", market_data=stale_md
        )
    with pytest.raises(PerformanceError, match="method must be one of"):
        calculate_performance(
            trades,
            start_date="2025-07-01",
            end_date="2026-06-30",
            market_data=stale_md,
            method="specific",
        )
    with pytest.raises(TradeError, match="Oversell"):
        calculate_performance(
            [
                make_trade("SYNA", "2025-07-01", "Buy", "1", "10"),
                make_trade("SYNA", "2025-08-01", "Sell", "-2", "12"),
            ],
            start_date="2025-07-01",
            end_date="2026-06-30",
            market_data=InMemoryMarketData(),
        )


def test_trailing_dividend_with_zero_capital_and_income_register_loader():
    register_csv = (
        "code,kind,ex_date,pay_date,statement_fy,franked,unfranked,franking_credit,"
        "foreign_income,other_income,fito,tfn_withheld\n"
        "SYNA,dividend,2025-08-15,2025-09-01,,70,10,30,,,,2\n"
        "SYNZ,distribution,2026-06-30,,2026,15,5,6,,,,\n"
    )
    events = load_income_register_events(io.StringIO(register_csv))
    assert len(events) == 2
    assert events[0]["amount"] == Decimal("80.00")
    assert events[1]["date"] == date(2026, 6, 30)
    assert events[1]["amount"] == Decimal("20.00")

    trades = [make_trade("SYNA", "2025-06-15", "Buy", "100", "10")]
    md = InMemoryMarketData(
        prices={("ASX", "SYNA"): {"2025-06-30": "10", "2026-06-30": "10"}}
    )
    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=md,
        income_events=events,
    )
    by_code = {h["code"]: h for h in report["holdings"]}
    # SYNZ had zero active capital -> holding % is None (no ZeroDivisionError),
    # while its $20 distribution still rolls into portfolio income ($80 + $20 = $100).
    assert by_code["SYNZ"]["total_return_pct"] is None
    assert by_code["SYNZ"]["total_return_pct_display"] == "N/A"
    assert_close(report["portfolio"]["income_aud"], Decimal(100))
    assert_close(report["portfolio"]["total_return_pct"], Decimal("0.10"))


def test_ambiguous_income_code_across_markets_raises():
    trades = [
        make_trade("SYN", "2025-07-01", "Buy", "10", "10", market="ASX"),
        make_trade("SYN", "2025-07-01", "Buy", "10", "10", market="NASDAQ", currency="USD", fx="0.65"),
    ]
    md = InMemoryMarketData(
        prices={("ASX", "SYN"): {"2026-06-30": "10"}, ("NASDAQ", "SYN"): {"2026-06-30": "10"}},
        fx_rates={"USD": {"2026-06-30": "0.65"}},
    )
    with pytest.raises(PerformanceError, match="ambiguous across markets"):
        calculate_performance(
            trades,
            start_date="2025-07-01",
            end_date="2026-06-30",
            market_data=md,
            income_events=[{"code": "SYN", "date": "2025-09-01", "amount": "5"}],
        )


def test_end_to_end_synthetic_demo_csv_json_cli_and_formula_guard(tmp_path, capsys):
    trades = load_trades(str(DEMO_CSV))
    report = calculate_performance(
        trades,
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=synthetic_demo_market_data(),
        income_events=synthetic_demo_income(),
        benchmark="SYN_ASX200",
    )
    by_code = {h["code"]: h for h in report["holdings"]}
    assert set(by_code) == {"SYNA", "SYNB", "SYNC", "SYND"}

    # Independent hand verification of each demo holding in FY2026:
    # SYNA: open 100 @ 12 = 1200; sell 40 @ 14 (fee 10); close 60 @ 15 = 900; div 45.
    # capital = (560 - 480) + (900 - 720) = 260; income = 45; fees = 10; net = 295.
    assert_close(by_code["SYNA"]["capital_gain_aud"], Decimal(260))
    assert_close(by_code["SYNA"]["income_aud"], Decimal(45))
    assert_close(by_code["SYNA"]["fees_aud"], Decimal(10))
    assert_close(by_code["SYNA"]["net_return_aud"], Decimal(295))

    # SYNB: buy 50 @ 20 (fee 10); sell 20 @ 18 (fee 10); close 30 @ 19.50 = 585; div 30.
    # capital = (360 - 400) + (585 - 600) = -55; income = 30; fees = 20; net = -45.
    assert_close(by_code["SYNB"]["capital_gain_aud"], Decimal(-55))
    assert_close(by_code["SYNB"]["income_aud"], Decimal(30))
    assert_close(by_code["SYNB"]["fees_aud"], Decimal(20))
    assert_close(by_code["SYNB"]["net_return_aud"], Decimal(-45))

    # SYNC: buy 10 @ 50 USD (fee 5 USD, fx 0.65); sell 4 @ 70 USD (fee 5 USD, fx 0.65);
    # close 6 @ 80 USD (fx 0.60); div 15 USD @ 0.625 = 24 AUD.
    sync_cap = Decimal(80) / Decimal("0.65") + Decimal(180) / Decimal("0.60")
    sync_fx = Decimal(300) * (Decimal(1) / Decimal("0.60") - Decimal(1) / Decimal("0.65"))
    sync_fees = Decimal(10) / Decimal("0.65")
    assert_close(by_code["SYNC"]["capital_gain_aud"], sync_cap)
    assert_close(by_code["SYNC"]["currency_gain_aud"], sync_fx)
    assert_close(by_code["SYNC"]["income_aud"], Decimal(24))
    assert_close(by_code["SYNC"]["fees_aud"], sync_fees)
    assert_close(
        by_code["SYNC"]["net_return_aud"], sync_cap + Decimal(24) + sync_fx - sync_fees
    )

    # SYND: buy 0.5 @ 80000 AUD (fee 2); close 0.5 @ 92000 AUD = 46000.
    # capital = +6000; fees = 2; net = +5998.
    assert_close(by_code["SYND"]["capital_gain_aud"], Decimal(6000))
    assert_close(by_code["SYND"]["fees_aud"], Decimal(2))
    assert_close(by_code["SYND"]["net_return_aud"], Decimal(5998))

    # Portfolio sum equals sum of holdings:
    p = report["portfolio"]
    assert_close(
        D(p["net_return_aud"]),
        sum(D(h["net_return_aud"]) for h in report["holdings"]),
    )
    table = format_performance_table(report)
    assert "SYN_ASX200" in table
    assert "SYNC.NASDAQ" in table

    # CLI --demo in text, json, and csv formats:
    assert main(["--demo"]) == 0
    assert "Net return" in capsys.readouterr().out
    assert main(["--demo", "--format", "json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["portfolio"]["net_return_aud"] == p["net_return_aud"]
    assert main(["--demo", "--format", "csv"]) == 0
    csv_rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert len(csv_rows) == 5  # 4 holdings + PORTFOLIO TOTAL
    assert csv_rows[-1]["code"] == "TOTAL"

    # Offline JSON market data loader rejects raw JSON floats and accepts strings:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text('{"prices": {"ASX:SYNA": {"2026-06-30": 12.5}}}', encoding="utf-8")
    with pytest.raises(MarketDataError, match="JSON float"):
        InMemoryMarketData.from_json_file(bad_json)

    good_json = tmp_path / "good.json"
    good_json.write_text(
        json.dumps(
            {
                "prices": {
                    "ASX:SYNA": {"2025-06-30": "12.00", "2026-06-30": "15.00"},
                    "ASX:SYNB": {"2026-06-30": "19.50"},
                    "NASDAQ:SYNC": {"2026-06-30": "80.00"},
                    "CRYPTO:SYND": {"2026-06-30": "92000.00"},
                },
                "fx_rates": {"USD": {"2026-06-30": "0.60"}},
                "benchmarks": {
                    "SYN_ASX200": {"2025-06-30": "100.00", "2026-06-30": "110.00"}
                },
            }
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                str(DEMO_CSV),
                "--market-data",
                str(good_json),
                "--fy",
                "2026",
                "--benchmark",
                "SYN_ASX200",
            ]
        )
        == 0
    )
    assert "Performance (2025-07-01 to 2026-06-30" in capsys.readouterr().out

    # CSV export protects against spreadsheet formula injection:
    formula_report = calculate_performance(
        [make_trade("=SYNA", "2025-07-01", "Buy", "1", "10")],
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=InMemoryMarketData(prices={("ASX", "=SYNA"): {"2026-06-30": "12"}}),
    )
    exported = list(csv.DictReader(io.StringIO(export_performance_csv(formula_report))))
    assert exported[0]["code"] == "'=SYNA"


def test_fy2026_synthetic_cgt_totals_unchanged():
    fixture = json.loads((ROOT / "tests" / "fy2026_totals.json").read_text(encoding="utf-8"))
    trades = [
        make_trade("SYNA", "2024-01-01", "Buy", "1", "100"),
        make_trade("SYNB", "2025-08-01", "Buy", "1", "100"),
        make_trade("SYNC", "2025-09-01", "Buy", "1", "4000"),
        make_trade("SYNB", "2026-01-15", "Sell", "1", "6520.49"),
        make_trade("SYNA", "2026-02-15", "Sell", "1", "3679.51"),
        make_trade("SYNC", "2026-03-15", "Sell", "1", "2000.00"),
    ]
    disposals, _, warnings = run(trades)
    assert warnings == []
    summary = fy_summary(disposals, fixture["fy"])
    assert summary["total_gains"] == Decimal(fixture["total_gains_18H"])
    assert summary["net"] == Decimal(fixture["net_capital_gain_18A"])
    assert summary["losses"] == Decimal(fixture["losses"])


def test_empty_portfolio_non_aud_benchmark_eur_holding_and_cli_error(capsys):
    # Empty portfolio still reports benchmark cleanly with None excess return.
    md = InMemoryMarketData(
        prices={("XETRA", "SYNE"): {"2025-06-30": "50", "2026-06-30": "55"}},
        fx_rates={"EUR": {"2025-06-30": "0.60", "2026-06-30": "0.55"}},
        benchmarks={"SYN_GLOBAL": {"2025-06-30": "100", "2026-06-30": "110"}},
    )
    empty = calculate_performance(
        [],
        start_date="2025-07-01",
        end_date="2026-06-30",
        market_data=md,
        benchmark="SYN_GLOBAL",
        benchmark_currency="EUR",
    )
    assert empty["holdings"] == []
    assert empty["portfolio"]["total_return_pct"] is None
    # Benchmark in AUD: opening 100/0.60, closing 110/0.55 = 200 -> (200 / (100/0.60)) - 1 = 0.20
    assert_close(empty["benchmark"]["total_return_pct"], Decimal("0.20"))
    assert empty["benchmark"]["excess_total_return_pct"] is None

    # EUR holding (non-USD foreign fiat): 10 shares @ 50 EUR (0.60) -> 55 EUR (0.55).
    # Opening = 500/0.60 = 833.333..., closing = 550/0.55 = 1000.
    # Capital = 50/0.55, FX = 500*(1/0.55 - 1/0.60).
    eur_trades = [
        make_trade(
            "SYNE",
            "2025-01-01",
            "Buy",
            "10",
            "48",
            market="XETRA",
            currency="EUR",
            fx="0.61",
        )
    ]
    eur_report = calculate_performance(
        eur_trades, start_date="2025-07-01", end_date="2026-06-30", market_data=md
    )
    assert_close(
        eur_report["portfolio"]["capital_gain_aud"], Decimal(50) / Decimal("0.55")
    )
    assert_close(
        eur_report["portfolio"]["currency_gain_aud"],
        Decimal(500) * (Decimal(1) / Decimal("0.55") - Decimal(1) / Decimal("0.60")),
    )

    # Total loss (-100%) annualises to -1; >100% loss returns None without crashing.
    assert annualise_return(Decimal(-1), 180) == Decimal(-1)
    assert annualise_return(Decimal("-1.05"), 180) is None

    # CLI returns exit code 2 on missing market data error.
    assert main(["--demo", "--start", "2020-01-01", "--end", "2020-12-31"]) == 2
    assert "error:" in capsys.readouterr().err
