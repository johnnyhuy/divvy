"""Financial-year historical cost snapshots using the existing parcel engine.

This is a cost-base reconciliation, not market valuation or a tax return.
Only trades through the closing date participate.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

from cgt import dsum, money, run

AMOUNT_FIELDS = (
    "opening_cost_aud",
    "net_additions_and_adjustments_aud",
    "disposed_cost_aud",
    "closing_cost_aud",
)


def _snapshot(parcels):
    return {
        key: (dsum(p[1] for p in queue), dsum(p[2] for p in queue))
        for key, queue in parcels.items()
        if queue
    }


def _number(value):
    return str(value)


def _safe_text(value):
    """Avoid spreadsheet formula interpretation of imported identifiers."""
    value = str(value)
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def export_csv(report):
    """Return an in-memory CSV; never write financial data on the server."""
    if report["warnings"]:
        raise ValueError("Resolve historical cost warnings before exporting.")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    fields = (
        "opening_as_of", "closing_as_of", "market", "code",
        "opening_qty", "closing_qty", *AMOUNT_FIELDS,
    )
    writer.writerow(fields)
    for row in report["rows"]:
        writer.writerow([
            report["opening_as_of"], report["closing_as_of"],
            _safe_text(row["market"]), _safe_text(row["code"]),
            row["opening_qty"], row["closing_qty"],
            *(row[field] for field in AMOUNT_FIELDS),
        ])
    return output.getvalue()


def historical_cost(trades, fy):
    """Opening/closing position and cost movement for a financial year.

    Opening is immediately after 30 June of the prior year. Closing
    includes 30 June of the selected year. Preserve same-day input order.
    A fully disposed or intra-year round-trip holding remains visible.
    Net additions and adjustments are the closing-minus-opening cost
    plus disposed cost, not a separate calculation of purchases or AMIT.
    """
    opening_date = date(fy - 1, 6, 30)
    closing_date = date(fy, 6, 30)
    through_end = sorted(
        (trade for trade in trades if trade["date"] <= closing_date),
        key=lambda trade: trade["date"],
    )
    before = [trade for trade in through_end if trade["date"] <= opening_date]
    within = [trade for trade in through_end if trade["date"] > opening_date]
    _, opening_parcels, opening_warnings = run(before)
    disposals, closing_parcels, closing_warnings = run(through_end)
    warnings = list(dict.fromkeys([*opening_warnings, *closing_warnings]))
    result = {
        "opening_as_of": opening_date.isoformat(),
        "closing_as_of": closing_date.isoformat(),
        "rows": [],
        "warnings": warnings,
    }
    if warnings:
        # Do not offer an apparently reconciled report based on a partial replay.
        return result

    opening, closing = _snapshot(opening_parcels), _snapshot(closing_parcels)
    disposed_cost = defaultdict(Decimal)
    for disposal in disposals:
        if opening_date < disposal["sale_date"] <= closing_date:
            disposed_cost[(disposal["market"], disposal["code"])] += disposal["cost_base"]

    keys = set(opening) | set(closing) | {
        (trade["market"], trade["code"]) for trade in within
    }
    totals = defaultdict(Decimal)
    zero = Decimal(0)
    for market, code in sorted(keys):
        key = (market, code)
        oq, oc = opening.get(key, (zero, zero))
        cq, cc = closing.get(key, (zero, zero))
        dc = disposed_cost[key]
        values = dict(zip(AMOUNT_FIELDS, (oc, cc - oc + dc, dc, cc)))
        row = {
            "market": market,
            "code": code,
            "opening_qty": _number(oq),
            "closing_qty": _number(cq),
        }
        for field, amount in values.items():
            totals[field] += amount
            row[field] = _number(amount)
            row[field + "_display"] = money(amount)
        result["rows"].append(row)
    result["totals"] = {
        field + "_display": money(totals[field]) for field in AMOUNT_FIELDS
    }
    result["csv"] = export_csv(result)
    return result
