"""Allocation, contribution, sold holdings and cost versus market value.

Quantities, cost bases and gains come from ``cgt.run``. This module only
groups them and applies prices and classifications supplied by the user.
Nothing is fetched or guessed: without a price there is no market value.

Contribution keeps two figures apart because they cover different periods:
realised gains of the selected financial year (per-parcel gains rounded to
cents, before discount and loss offsets) and unrealised gains of the parcels
held now. A share is the signed amount divided by the sum of the absolute
amounts in the same column, so it stays defined when gains and losses cancel.
"""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from cgt import dsum, money, money_round
from divvy_ui.csv_import import MAX_CSV_BYTES, CsvImportError

DETAIL_COLUMNS = ("market", "code", "sector", "country", "group", "price_aud")
CLASSIFICATIONS = ("sector", "country", "group")
DIMENSIONS = ("market", *CLASSIFICATIONS)
UNCLASSIFIED = "Unclassified"
# Keeps quantity x price well inside the 28-digit Decimal context.
MAX_PRICE = Decimal(1_000_000_000_000)
ZERO = Decimal(0)


def _invalid(line, field, message):
    return CsvImportError(
        "Holding details failed validation",
        [{"line": line, "field": field, "message": message}],
    )


def load_holding_details(text):
    """Parse ``market,code[,sector,country,group,price_aud]`` rows.

    Returns ``{(market, code): {"sector", "country", "group", "price"}}``.
    Unknown columns are rejected so a misspelt price column is not ignored.
    """
    if not isinstance(text, str) or not text.strip():
        raise _invalid(0, "file", "Holding details file is empty")
    if len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise _invalid(0, "file", "Holding details file is too large")
    reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff"), newline=""))
    headers = [(name or "").strip() for name in reader.fieldnames or []]
    if (
        not {"market", "code"} <= set(headers)
        or not set(headers) <= set(DETAIL_COLUMNS)
        or len(headers) != len(set(headers))
    ):
        raise _invalid(
            1,
            "header",
            "Columns must be market and code, with optional sector, country, "
            "group and price_aud",
        )
    reader.fieldnames = headers
    details = {}
    for line, raw in enumerate(reader, start=2):
        if None in raw:
            raise _invalid(line, "file", "Row has more cells than the header")
        row = {name: (value or "").strip() for name, value in raw.items()}
        if not any(row.values()):
            continue
        for field in ("market", "code"):
            if not row[field]:
                raise _invalid(line, field, f"{field} is required")
        key = (row["market"], row["code"])
        if key in details:
            raise _invalid(line, "code", "Each market and code may appear once")
        price = None
        if row.get("price_aud"):
            try:
                price = Decimal(row["price_aud"])
            except InvalidOperation:
                price = None
            if price is None or not price.is_finite() or not 0 <= price <= MAX_PRICE:
                raise _invalid(
                    line,
                    "price_aud",
                    "price_aud must be a plain number from 0 to 1000000000000",
                )
        details[key] = {name: row.get(name, "") for name in CLASSIFICATIONS}
        details[key]["price"] = price
    return details


def _amount(row, field, value):
    row[field] = None if value is None else str(value)
    row[field + "_display"] = None if value is None else money(value)


def _percent(part, whole):
    if part is None or not whole:
        return None
    value = (part * 100 / whole).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return str(value + 0)  # normalise -0.00


def _label(key):
    market, code = key
    return f"{code}.{market}"


def _group_name(key, dimension, details):
    if dimension == "market":
        return key[0]
    return details.get(key, {}).get(dimension) or UNCLASSIFIED


def _open_positions(parcels, details):
    positions = {}
    for key, queue in sorted(parcels.items()):
        qty = dsum(p[1] for p in queue)
        if qty == 0:
            continue
        cost = dsum(p[2] for p in queue)
        price = details.get(key, {}).get("price")
        value = None if price is None else qty * price
        positions[key] = {
            "qty": qty,
            "cost": cost,
            "price": price,
            "value": value,
            "unrealised": None if value is None else value - cost,
        }
    return positions


def _cost_vs_value(positions, complete):
    rows = []
    for key, position in positions.items():
        row = {
            "name": _label(key),
            "qty": str(position["qty"]),
            "price_aud": None if position["price"] is None else str(position["price"]),
        }
        _amount(row, "cost_base", position["cost"])
        _amount(row, "market_value", position["value"])
        _amount(row, "unrealised", position["unrealised"])
        row["unrealised_percent"] = _percent(position["unrealised"], position["cost"])
        rows.append(row)
    cost = dsum(p["cost"] for p in positions.values())
    value = dsum(p["value"] for p in positions.values()) if complete else None
    unrealised = None if value is None else value - cost
    totals = {}
    _amount(totals, "cost_base", cost)
    _amount(totals, "market_value", value)
    _amount(totals, "unrealised", unrealised)
    totals["unrealised_percent"] = _percent(unrealised, cost)
    return {"rows": rows, "totals": totals}


def _allocation(positions, dimension, details, complete):
    costs, values = {}, {}
    for key, position in positions.items():
        name = _group_name(key, dimension, details)
        costs[name] = costs.get(name, ZERO) + position["cost"]
        if complete:
            values[name] = values.get(name, ZERO) + position["value"]
    total_cost, total_value = dsum(costs.values()), dsum(values.values())
    rows = []
    for name in sorted(costs):
        row = {"name": name}
        _amount(row, "cost_base", costs[name])
        row["cost_percent"] = _percent(costs[name], total_cost)
        _amount(row, "market_value", values.get(name))
        row["value_percent"] = _percent(values.get(name), total_value)
        rows.append(row)
    return rows


def _contribution(realised, positions, name_of, complete):
    """Group realised and unrealised gains by ``name_of(key)``."""
    groups = {}
    for key in sorted(set(realised) | set(positions)):
        bucket = groups.setdefault(name_of(key), [ZERO, ZERO])
        bucket[0] += realised.get(key, ZERO)
        unrealised = positions.get(key, {}).get("unrealised", ZERO)
        # None marks a group holding an unpriced position.
        if bucket[1] is not None:
            bucket[1] = None if unrealised is None else bucket[1] + unrealised
    realised_gross = dsum(abs(r) for r, _ in groups.values())
    unrealised_gross = (
        dsum(abs(u) for _, u in groups.values()) if complete else ZERO
    )
    rows = []
    for name in sorted(groups):
        gain, unrealised = groups[name]
        row = {"name": name}
        _amount(row, "realised", gain)
        row["realised_share"] = _percent(gain, realised_gross)
        _amount(row, "unrealised", unrealised)
        row["unrealised_share"] = _percent(unrealised, unrealised_gross)
        rows.append(row)
    return rows


def _sold(disposals, historical):
    """Securities with disposals in the year, with quantity left at 30 June."""
    remaining = {
        (row["market"], row["code"]): Decimal(row["closing_qty"])
        for row in historical["rows"]
    }
    grouped = {}
    for item in disposals:
        key = (item["market"], item["code"])
        bucket = grouped.setdefault(key, [ZERO, ZERO, ZERO, ZERO])
        bucket[0] += item["qty"]
        bucket[1] += item["cost_base"]
        bucket[2] += item["proceeds"]
        bucket[3] += money_round(item["gain"])
    rows = []
    for key in sorted(grouped):
        qty, cost, proceeds, gain = grouped[key]
        left = remaining.get(key, ZERO)
        row = {
            "name": _label(key),
            "qty_sold": str(qty),
            "qty_remaining": str(left),
            "status": "Partially sold" if left else "Fully sold",
        }
        _amount(row, "cost_base", cost)
        _amount(row, "proceeds", proceeds)
        _amount(row, "gain", gain)
        rows.append(row)
    totals = {}
    for index, field in enumerate(("cost_base", "proceeds", "gain"), start=1):
        _amount(totals, field, dsum(b[index] for b in grouped.values()))
    realised = {key: bucket[3] for key, bucket in grouped.items()}
    return {"rows": rows, "totals": totals}, realised


def build_portfolio(trades, fy, disposals, parcels, historical, details=None):
    """``disposals``/``parcels`` come from ``run(trades)``.

    ``historical`` is ``historical_cost(trades, fy)``, which supplies the
    quantity held at the end of the year.
    """
    details = details or {}
    warnings = historical["warnings"]
    if warnings:
        return {"warnings": warnings}
    positions = _open_positions(parcels, details)
    missing = [_label(k) for k, p in positions.items() if p["price"] is None]
    complete = not missing
    start, end = date(fy - 1, 7, 1), date(fy, 6, 30)
    sold, realised = _sold(
        [d for d in disposals if start <= d["sale_date"] <= end], historical
    )
    traded = {(t["market"], t["code"]) for t in trades}
    contribution = {
        "holding": _contribution(realised, positions, _label, complete)
    }
    for dimension in DIMENSIONS:
        contribution[dimension] = _contribution(
            realised,
            positions,
            lambda key, dimension=dimension: _group_name(key, dimension, details),
            complete,
        )
    return {
        "warnings": [],
        "missing_prices": missing,
        "unmatched_details": sorted(_label(k) for k in set(details) - traded),
        "cost_vs_value": _cost_vs_value(positions, complete),
        "allocation": {
            dimension: _allocation(positions, dimension, details, complete)
            for dimension in DIMENSIONS
        },
        "contribution": contribution,
        "sold": sold,
    }
