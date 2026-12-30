"""Shape holdings and EOFY figures from the existing CGT engine.

All capital-gains maths stays in ``cgt.run`` and ``cgt.fy_summary``.
This module only groups and serialises those results for the local UI.
"""
from __future__ import annotations

from decimal import Decimal

from cgt import fy_summary, money, run
from divvy_ui.historical_cost import historical_cost
from divvy_ui.portfolio import build_portfolio

# ATO supplementary return question 18 labels, mapped from fy_summary keys
# already produced by the calculator on main:
#   18H Total current year capital gains -> total_gains
#   18A Net capital gain                 -> net
#   18V Net capital losses carried forward -> carried_forward
LABEL_18H = "total_gains"
LABEL_18A = "net"
LABEL_18V = "carried_forward"


def _dec(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _plain(value):
    """Serialise a Decimal without changing the engine's stored value."""
    if value is None:
        return None
    return str(_dec(value))


def _display(value):
    # Match the preview screens: the sign goes before the currency symbol.
    return money(_dec(value)).replace("$-", "-$")


def _names_by_holding(trades):
    names = {}
    for trade in trades:
        key = (trade["market"], trade["code"])
        if trade.get("name"):
            names[key] = trade["name"]
    return names


def holdings_from_parcels(parcels, trades):
    """Open parcels grouped by market and code. Quantities/costs come from run()."""
    names = _names_by_holding(trades)
    holdings = []
    for (market, code), queue in sorted(parcels.items()):
        qty = sum((p[1] for p in queue), Decimal(0))
        cost = sum((p[2] for p in queue), Decimal(0))
        if qty == 0:
            continue
        parcel_rows = []
        for parcel in queue:
            acquired, parcel_qty, parcel_cost = parcel[0], parcel[1], parcel[2]
            row = {
                "acquired": acquired.isoformat(),
                "qty": _plain(parcel_qty),
                "cost_base": _plain(parcel_cost),
                "cost_base_display": _display(parcel_cost),
            }
            if len(parcel) > 3:
                row["parcel_id"] = parcel[3]
            parcel_rows.append(row)
        holdings.append(
            {
                "code": code,
                "market": market,
                "name": names.get((market, code), ""),
                "qty": _plain(qty),
                "cost_base": _plain(cost),
                "cost_base_display": _display(cost),
                "parcel_count": len(queue),
                "parcels": parcel_rows,
            }
        )
    return holdings


def _disposal_row(item):
    return {
        "code": item["code"],
        "market": item["market"],
        "name": item.get("name", ""),
        "purchase_date": item["purchase_date"].isoformat(),
        "sale_date": item["sale_date"].isoformat(),
        "qty": _plain(item["qty"]),
        "cost_base": _plain(item["cost_base"]),
        "cost_base_display": _display(item["cost_base"]),
        "proceeds": _plain(item["proceeds"]),
        "proceeds_display": _display(item["proceeds"]),
        "gain": _plain(item["gain"]),
        "gain_display": _display(item["gain"]),
        "long_term": bool(item["long_term"]),
    }


def _by_holding(disposals):
    grouped = {}
    for item in disposals:
        key = (item["code"], item["market"])
        bucket = grouped.setdefault(
            key, {"short": Decimal(0), "long": Decimal(0), "losses": Decimal(0)}
        )
        if item["gain"] < 0:
            bucket["losses"] += item["gain"]
        elif item["long_term"]:
            bucket["long"] += item["gain"]
        else:
            bucket["short"] += item["gain"]
    rows = []
    for (code, market), bucket in sorted(grouped.items()):
        rows.append(
            {
                "code": code,
                "market": market,
                "short": _plain(bucket["short"]),
                "short_display": _display(bucket["short"]),
                "long": _plain(bucket["long"]),
                "long_display": _display(bucket["long"]),
                "losses": _plain(bucket["losses"]),
                "losses_display": _display(bucket["losses"]),
            }
        )
    return rows


def eofy_from_summary(summary):
    """Map fy_summary output onto 18A / 18H / 18V plus supporting figures."""
    fy = summary["fy"]
    return {
        "fy": fy,
        "period_start": f"{fy - 1}-07-01",
        "period_end": f"{fy}-06-30",
        "label_18h": _plain(summary[LABEL_18H]),
        "label_18h_display": _display(summary[LABEL_18H]),
        "label_18a": _plain(summary[LABEL_18A]),
        "label_18a_display": _display(summary[LABEL_18A]),
        "label_18v": _plain(summary[LABEL_18V]),
        "label_18v_display": _display(summary[LABEL_18V]),
        "short": _plain(summary["short"]),
        "short_display": _display(summary["short"]),
        "long": _plain(summary["long"]),
        "long_display": _display(summary["long"]),
        "losses": _plain(summary["losses"]),
        "losses_display": _display(summary["losses"]),
        "losses_applied": _plain(summary["losses_applied"]),
        "losses_applied_display": _display(summary["losses_applied"]),
        "discount_amount": _plain(summary["discount_amount"]),
        "discount_amount_display": _display(summary["discount_amount"]),
        "disposal_count": len(summary["disposals"]),
        "disposals": [_disposal_row(item) for item in summary["disposals"]],
        "by_holding": _by_holding(summary["disposals"]),
    }


def build_report(
    trades, fy, prior_losses=Decimal(0), discount=Decimal("0.5"), details=None
):
    """Run the existing engine and return a UI-ready report dict."""
    disposals, parcels, warnings = run(trades)
    summary = fy_summary(disposals, fy, prior_losses, discount)
    holdings = holdings_from_parcels(parcels, trades)
    eofy = eofy_from_summary(summary)
    cost_total = sum((Decimal(h["cost_base"]) for h in holdings), Decimal(0))
    historical = historical_cost(trades, fy)
    return {
        "fy": fy,
        "holdings_cost_total": _plain(cost_total),
        "holdings_cost_total_display": _display(cost_total),
        "parcel_total": sum(h["parcel_count"] for h in holdings),
        "prior_losses": _plain(prior_losses),
        "discount": _plain(discount),
        "trade_count": len(trades),
        "warnings": list(warnings),
        "holdings": holdings,
        "transactions": [{k: str(t[k]) for k in ("date","market","code","qty","price","type","currency")} for t in trades],
        "holding_count": len(holdings),
        "eofy": eofy,
        "historical_cost": historical,
        "portfolio": build_portfolio(
            trades, fy, disposals, parcels, historical, details
        ),
        "empty": {
            "no_trades": len(trades) == 0,
            "no_holdings": len(holdings) == 0,
            "no_disposals_in_fy": eofy["disposal_count"] == 0,
        },
        "engine": {
            "modules": ["cgt.load_trades", "cgt.run", "cgt.fy_summary"],
            "label_map": {
                "18H": "fy_summary.total_gains",
                "18A": "fy_summary.net",
                "18V": "fy_summary.carried_forward",
            },
        },
    }
