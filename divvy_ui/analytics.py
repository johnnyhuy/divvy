"""Offline analytics. Numeric results are decimal strings, ratios are fractions."""

from datetime import date
from decimal import Decimal, InvalidOperation

from .performance import calculate_performance


def _number(raw):
    if isinstance(raw, bool) or not isinstance(raw, (str, int, Decimal)):
        raise TypeError("Expected a decimal string, integer or Decimal")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal") from exc
    if not value.is_finite() or value < 0:
        raise ValueError("Expected a finite non-negative value")
    return value


def multi_period_returns(trades, periods, *, market_data, income_events=(), **options):
    """Map labels to performance reports for inclusive (start, end) windows.

    Uses performance.calculate_performance trade, provider and option conventions.
    Missing quotes propagate as errors. One-shot inputs are shared across windows.
    """
    trades = list(trades)
    events = list(income_events or ())
    for event in events:
        if not any(key in event for key in ("amount", "fees", "franking_credit")):
            raise ValueError("Income event requires amount, fees or franking_credit")
    for label in periods:
        _identifier(label)
    return {
        label: calculate_performance(
            trades,
            start_date=start,
            end_date=end,
            market_data=market_data,
            income_events=events,
            **options,
        )
        for label, (start, end) in periods.items()
    }


def drawdown(levels):
    """Analyse ISO date -> flow-adjusted index level, using observed dates only.

    Report the first deepest decline, last matching peak before it and first
    subsequent recovery. A flat or rising series has no decline dates.
    """
    points = sorted((date.fromisoformat(day), _number(v)) for day, v in levels.items())
    if not points or not points[0][1]:
        raise ValueError("A positive initial level is required")
    high_day, high = points[0]
    worst = Decimal(0)
    peak = trough = recovery = previous = None
    for day, level in points:
        if day == previous:
            raise ValueError("Duplicate observation date")
        previous = day
        if level >= high:
            if trough and recovery is None:
                recovery = day
            high_day, high = day, level
        current = (level - high) / high
        if current < worst:
            worst = current
            peak, trough, recovery = high_day, day, None
    return {
        "max_drawdown": format(worst, "f"),
        "current_drawdown": format(current, "f"),
        "peak_date": peak.isoformat() if peak else None,
        "trough_date": trough.isoformat() if trough else None,
        "recovery_date": recovery.isoformat() if recovery else None,
        "days_to_recover": (recovery - trough).days if recovery else None,
    }


def _identifier(key):
    if not isinstance(key, str) or not key.strip() or key != key.strip():
        raise ValueError("Expected a non-empty identifier without outer spaces")
    return key


def value_holdings(holdings, fx_per_aud, *, base="AUD"):
    """Convert asset ID -> (local market value, currency) at one supplied snapshot.

    Rates are currency units per AUD. Supply matching timestamps for all inputs.
    Use unique market-qualified IDs. No rounding before exposure aggregation.
    """

    def rate(currency):
        _identifier(currency)
        if currency == "AUD":
            return Decimal(1)
        if currency not in fx_per_aud:
            raise ValueError(f"Missing FX rate for {currency}")
        value = _number(fx_per_aud[currency])
        if not value:
            raise ValueError(f"Positive FX rate required for {currency}")
        return value

    if "AUD" in fx_per_aud and _number(fx_per_aud["AUD"]) != 1:
        raise ValueError("AUD per AUD must equal one")
    _identifier(base)
    values = {}
    for asset, (amount, currency) in holdings.items():
        amount = _number(amount)
        _identifier(currency)
        if currency != base:
            amount = amount * rate(base) / rate(currency)
        values[_identifier(asset)] = amount
    return {
        "currency": base,
        "values": {k: format(v, "f") for k, v in values.items()},
        "total": format(sum(values.values(), Decimal(0)), "f"),
    }


def look_through(values, weights):
    """Expand same-currency values with explicit fund -> {asset: fraction} maps.

    Unlisted IDs remain direct positions. Overlap means exposure through two
    or more distinct top-level holdings, including direct holdings.
    """
    sources = {}
    funds = {}
    for fund, members in weights.items():
        fractions = {_identifier(k): _number(v) for k, v in members.items()}
        if sum(fractions.values()) != 1:
            raise ValueError(f"Weights for {fund} must sum to one")
        funds[_identifier(fund)] = fractions

    def allocate(asset, amount, source, path):
        if asset in path:
            raise ValueError("Circular fund weights")
        if asset in funds:
            for member, fraction in funds[asset].items():
                if fraction:
                    allocate(member, amount * fraction, source, path | {asset})
        elif amount:
            row = sources.setdefault(asset, {})
            row[source] = row.get(source, Decimal(0)) + amount

    for asset, value in values.items():
        allocate(_identifier(asset), _number(value), asset, set())
    totals = {k: sum(row.values()) for k, row in sources.items()}
    total = sum(totals.values())
    return {
        asset: {
            "value": format(totals[asset], "f"),
            "weight": format(totals[asset] / total, "f"),
            "sources": {k: format(v, "f") for k, v in row.items()},
            "overlap": len(row) > 1,
        }
        for asset, row in sources.items()
    }
