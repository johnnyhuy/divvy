"""Adapt optional local analysis inputs without changing the tax ledger."""

import csv
from datetime import date
from decimal import Decimal
from io import StringIO

from cgt import fy_summary, money, run
from cgt_export import simulate
from divvy_ui.analytics import (
    drawdown,
    look_through,
    multi_period_returns,
    value_holdings,
)
from divvy_ui.calendar_reports import calendar_report
from divvy_ui.performance import (
    InMemoryMarketData,
    synthetic_demo_income,
    synthetic_demo_market_data,
)
from income import FIELDS, income_report


def hypothetical_sale(trades, fy, details, prior_losses, discount):
    day = date(fy, 6, 30)
    _, holdings, warnings = run([t for t in trades if t["date"] <= day])
    if warnings:
        return {"message": "Resolve trade warnings before simulating a sale."}
    quotes = []
    for key, parcels in holdings.items():
        if not parcels:
            continue
        price = (details or {}).get(key, {}).get("price")
        if price is None:
            return {"message": f"Supply a 30 June AUD price for {key[1]} ({key[0]})."}
        quotes.append({"market": key[0], "code": key[1], "price_aud": str(price)})
    if not quotes:
        return {"message": "No open parcels at 30 June."}
    sales = simulate(holdings, quotes, day, "sell-all")
    totals = fy_summary(sales, fy, prior_losses, discount)
    return {
        key: money(totals[key])
        for key in ("total_gains", "losses", "discount_amount", "net")
    }


def analyse(trades, fy, data, demo=False):
    if not isinstance(data, dict):
        raise TypeError("Expected a JSON object")
    if demo:
        data = {
            "register": [
                {
                    "code": "SYNA",
                    "kind": "dividend",
                    "pay_date": "2025-09-15",
                    "franked": "45",
                    "franking_credit": "19.29",
                },
                {
                    "code": "SYNB",
                    "kind": "dividend",
                    "pay_date": "2026-03-20",
                    "franked": "30",
                    "franking_credit": "12.86",
                },
                {
                    "code": "SYNC",
                    "kind": "dividend",
                    "pay_date": "2026-05-01",
                    "foreign_income": "24",
                },
            ],
            "levels": {"2025-07-01": "100", "2025-12-31": "92", "2026-06-30": "110"},
            "holdings": {
                "SYNA": ["900", "AUD"],
                "SYNB": ["480", "AUD"],
                "SYNC": ["360", "USD"],
                "SYND": ["35000", "AUD"],
            },
            "fx": {"USD": "0.60"},
            "weights": {"SYNA": {"SYNB": "0.2", "SYNX": "0.8"}},
            "calendar": {
                "as_of": "2026-06-30",
                "through": "2026-09-30",
                "dividends": [
                    {
                        "market": "ASX",
                        "code": "SYNA",
                        "units": "60",
                        "amount_per_unit": "0.45",
                        "ex_date": "2026-07-10",
                        "pay_date": "2026-07-24",
                    }
                ],
                "corporate_events": [
                    {
                        "market": "ASX",
                        "code": "SYNB",
                        "date": "2026-09-01",
                        "kind": "Meeting",
                    }
                ],
            },
        }
    result = {"demo": demo}
    if "register" in data:
        stream = StringIO()
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(data["register"])
        stream.seek(0)
        result["taxable"] = {
            key: money(value) for key, value in income_report(stream, fy).items()
        }
    if "calendar" in data:
        result["calendar"] = calendar_report(**data["calendar"])
    if "levels" in data:
        result["drawdown"] = drawdown(data["levels"])
    if "holdings" in data:
        snapshot = value_holdings(data["holdings"], data.get("fx", {}))
        result["currencies"] = [
            {
                "asset": asset,
                "currency": currency,
                "local": str(amount),
                "aud": money(Decimal(snapshot["values"][asset])),
            }
            for asset, (amount, currency) in data["holdings"].items()
        ]
        weights = data.get("weights", {})
        if any(asset in weights for members in weights.values() for asset in members):
            raise ValueError("Supply one level of fund weights per file")
        result["exposure"] = look_through(snapshot["values"], weights)
    if "market" in data or demo:
        periods = {
            f"FY{fy}": (f"{fy - 1}-07-01", f"{fy}-06-30"),
            f"Jan-Jun {fy}": (f"{fy}-01-01", f"{fy}-06-30"),
        }
        events = synthetic_demo_income() if demo else data.get("income", [])
        windows = multi_period_returns(
            trades,
            periods,
            market_data=synthetic_demo_market_data()
            if demo
            else InMemoryMarketData.from_dict(data["market"]),
            income_events=events,
            benchmark="SYN_ASX200" if demo else data.get("benchmark"),
        )
        result["returns"] = [
            {"period": period, **report["portfolio"], "benchmark": report["benchmark"]}
            for period, report in windows.items()
        ]
        result["income"] = [
            {
                key: str(event[key])
                for key in ("code", "date", "currency", "amount")
                if key in event
            }
            for event in events
            if periods[f"FY{fy}"][0] <= str(event["date"]) <= periods[f"FY{fy}"][1]
        ]
    if "drawdown" in result:
        for key in ("max_drawdown", "current_drawdown"):
            result["drawdown"][key] = f"{Decimal(result['drawdown'][key]):.2%}"
    return result
