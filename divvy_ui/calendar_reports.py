"""Read-only AUD planning reports. No register or tax records are generated."""

from collections import defaultdict, deque
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected non-empty text")
    return value.strip()


def _date(value):
    value = _text(value)
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return value


def _security(row):
    return {
        "market": _text(row["market"]).upper() if "market" in row else "",
        "code": _text(row["code"]).upper(),
    }


def _number(value):
    try:
        number = Decimal(_text(value))
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError("Expected a positive finite decimal")
    return number


def _cash(value):
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _key(row):
    return row["market"], row["code"], row["pay_date"], row["amount"]


def calendar_report(*, as_of, through, dividends=(), receipts=(), corporate_events=()):
    """Build an inclusive upcoming calendar and monthly AUD cash forecast.

    Supply one portfolio, ISO dates and decimal strings. All rows need code
    and optionally market. Dividends need ex_date, pay_date, eligible units
    and amount_per_unit. Corporate events need date and kind. Receipts are
    confirmed cash only, with pay_date and amount. Matches reference their
    zero-based receipt_index. Equal rows represent separate entitlements.

    Suggestions include overdue unmatched payments through the horizon.
    Only outstanding payments from as_of through the horizon count towards
    the forecast. Calendar dates are filtered independently of each other.
    """
    start, end = _date(as_of), _date(through)
    if end < start:
        raise ValueError("through precedes as_of")

    confirmed = defaultdict(deque)
    for index, receipt in enumerate(receipts):
        paid = _date(receipt["pay_date"])
        if paid > start:
            raise ValueError("Confirmed receipt after as_of")
        amount = _number(receipt["amount"])
        if amount != Decimal(_cash(amount)):
            raise ValueError("Receipt must be in whole cents")
        row = {**_security(receipt), "pay_date": paid, "amount": _cash(amount)}
        confirmed[_key(row)].append(index)

    events, suggestions, matches, forecast = [], [], [], []
    monthly = defaultdict(Decimal)
    for dividend in dividends:
        security = _security(dividend)
        ex = _date(dividend["ex_date"])
        pay = _date(dividend["pay_date"])
        if ex > pay:
            raise ValueError("ex_date follows pay_date")
        units = _number(dividend["units"])
        rate = _number(dividend["amount_per_unit"])
        amount = _cash(units * rate)
        estimate = {
            **security,
            "ex_date": ex,
            "pay_date": pay,
            "amount": amount,
            "units": format(units, "f"),
            "amount_per_unit": format(rate, "f"),
            "status": "estimate",
        }
        available = confirmed[_key(estimate)]
        if available:
            payment = {
                **security,
                "pay_date": pay,
                "amount": amount,
                "status": "confirmed",
                "receipt_index": available.popleft(),
            }
            matches.append({**payment, "ex_date": ex})
        else:
            payment = estimate
            if pay <= end:
                suggestions.append(estimate)
            if start <= pay <= end:
                forecast.append(estimate)
                monthly[pay[:7]] += Decimal(amount)
        if start <= ex <= end:
            events.append(
                {**security, "date": ex, "kind": "ex_dividend", "pay_date": pay}
            )
        if start <= pay <= end:
            events.append({**payment, "date": pay, "kind": "payment"})

    for event in corporate_events:
        day = _date(event["date"])
        if start <= day <= end:
            events.append(
                {
                    **_security(event),
                    "date": day,
                    "kind": "corporate",
                    "event_type": _text(event["kind"]),
                }
            )

    def payment_order(row):
        return row["pay_date"], row["market"], row["code"]

    return {
        "as_of": start,
        "through": end,
        "currency": "AUD",
        "events": sorted(
            events, key=lambda r: (r["date"], r["market"], r["code"], r["kind"])
        ),
        "suggestions": sorted(suggestions, key=payment_order),
        "matches": sorted(matches, key=payment_order),
        "forecast": {
            "status": "estimate",
            "payments": sorted(forecast, key=payment_order),
            "monthly": {month: _cash(monthly[month]) for month in sorted(monthly)},
            "total": _cash(sum(monthly.values(), Decimal(0))),
        },
    }
