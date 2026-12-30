"""Portfolio performance, currency contribution, and AUD benchmark engine.

Clean-room implementation using exact Decimal maths and injectable offline
historical market data (no network calls, no silent fabrication of missing
prices or FX rates).

Return decomposition (AUD)
--------------------------
For each holding and for the overall portfolio over ``[start_date, end_date]``
(with opening positions valued at ``opening_as_of = start_date - 1 day`` and
closing positions valued at ``closing_as_of = end_date``):

    net_return_aud = capital_gain_aud + income_aud + currency_gain_aud - fees_aud

- ``capital_gain_aud``: local-currency price change converted to AUD at the
  disposal FX rate (for units sold during the period) or closing FX rate
  (for units held at period end).
- ``currency_gain_aud``: FX translation impact on invested local-currency
  principal, ``local_entry * (1 / fx_exit - 1 / fx_entry)``. Always zero
  for AUD holdings and AUD-quoted crypto.
- ``income_aud``: period dividends and distributions in AUD (excluding
  franking credits by default; set ``include_franking_credits=True`` to
  include them).
- ``fees_aud``: period buy/sell brokerage and any explicit income fees in AUD.

Percentage and annualised returns
---------------------------------
Time-weighted average invested capital (``average_capital_aud``) integrates
daily invested capital across active days (buys added at start of day; sells
reduce invested capital by disposed period basis at end of day, so invested
capital stays non-negative even when large gains are realised early).

- ``total_return_pct = net_return_aud / average_capital_aud``
- ``annualised_return_pct = (1 + total_return_pct) ** (365 / active_days) - 1``
- Annualised components scale proportionally so
  ``annualised_capital + annualised_income + annualised_currency - annualised_fees
  == annualised_return_pct`` (using the exact L'Hopital limit ``365 / active_days``
  when ``total_return_pct == 0``).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from pathlib import Path
from typing import Protocol, runtime_checkable

from cgt import (
    AmountError,
    D,
    TradeError,
    dsum,
    load_trades,
    money,
    money_round,
    run,
    validate_trade,
)
from income import FIELDS as INCOME_CSV_FIELDS

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
DAYS_PER_YEAR = Decimal(365)
PCT_PLACES = Decimal("0.01")
VALID_PERF_METHODS = ("fifo", "lifo")


class MarketDataError(ValueError):
    """Raised when required historical price, FX, or benchmark data is missing."""


class PerformanceError(ValueError):
    """Raised when performance inputs or period settings are invalid."""


def _parse_date(value: date | str, label: str) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise PerformanceError(
                f"{label} must be YYYY-MM-DD, got {value!r}"
            ) from exc
    raise PerformanceError(f"{label} must be a date or ISO string, got {value!r}")


def _positive_decimal(value, label: str) -> Decimal:
    try:
        amount = D(value)
    except AmountError as exc:
        raise MarketDataError(f"{label} is not a valid decimal: {value!r}") from exc
    if not amount.is_finite() or amount <= 0:
        raise MarketDataError(f"{label} must be positive and finite, got {value!r}")
    return amount


def _non_negative_decimal(value, label: str) -> Decimal:
    try:
        amount = D(value)
    except AmountError as exc:
        raise PerformanceError(f"{label} is not a valid decimal: {value!r}") from exc
    if not amount.is_finite() or amount < 0:
        raise PerformanceError(
            f"{label} must be non-negative and finite, got {value!r}"
        )
    return amount


def _is_crypto(market: str, code: str, currency: str) -> bool:
    if market.upper() == "CRYPTO":
        return True
    return currency != "AUD" and currency == code


def _safe_text(value: object) -> str:
    """Avoid spreadsheet formula interpretation in exported CSV cells."""
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(
        ("\t", "\r", "\n")
    ):
        return "'" + text
    return text


def _plain(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value)


def _format_pct(value: Decimal | None) -> str:
    if value is None:
        return "N/A"
    pct = (value * HUNDRED).quantize(PCT_PLACES, rounding=ROUND_HALF_UP)
    sign = "+" if pct > 0 else ""
    return f"{sign}{pct:.2f}%"


def _format_aud_signed(value: Decimal) -> str:
    rounded = money_round(value)
    if rounded < 0:
        return f"-${abs(rounded):,.2f}"
    return f"${rounded:,.2f}"


@runtime_checkable
class MarketDataProvider(Protocol):
    """Injectable offline/historical price, FX, and benchmark contract."""

    def get_price(self, market: str, code: str, as_of: date) -> Decimal:
        """Unit price on ``as_of`` in quote currency (AUD per coin for crypto)."""

    def get_fx_rate(self, currency: str, as_of: date) -> Decimal:
        """Foreign currency per 1 AUD on ``as_of`` (1 for AUD)."""

    def get_benchmark_price(self, benchmark: str, as_of: date) -> Decimal:
        """Benchmark level in AUD on ``as_of``."""


def _normalise_series(
    raw_series: Mapping[date | str, object], label: str
) -> dict[date, Decimal]:
    if not isinstance(raw_series, Mapping):
        raise MarketDataError(f"{label} must be a mapping of dates to values")
    parsed: dict[date, Decimal] = {}
    for raw_day, raw_val in raw_series.items():
        try:
            day = _parse_date(raw_day, f"{label} date")
        except PerformanceError as exc:
            raise MarketDataError(str(exc)) from exc
        parsed[day] = _positive_decimal(raw_val, f"{label} on {day.isoformat()}")
    return parsed


def _lookup_series(
    series: Mapping[date, Decimal] | None,
    as_of: date,
    max_staleness_days: int,
    label: str,
) -> Decimal:
    if not series:
        raise MarketDataError(f"missing {label} on {as_of.isoformat()}")
    if as_of in series:
        return series[as_of]
    if max_staleness_days > 0:
        for offset in range(1, max_staleness_days + 1):
            candidate = as_of - timedelta(days=offset)
            if candidate in series:
                return series[candidate]
    raise MarketDataError(f"missing {label} on {as_of.isoformat()}")


class InMemoryMarketData:
    """Offline injectable historical market data provider.

    By default ``max_staleness_days=0`` requires exact-date observations and
    fails closed rather than fabricating missing prices or FX rates.
    """

    def __init__(
        self,
        *,
        prices: Mapping[tuple[str, str], Mapping[date | str, object]] | None = None,
        fx_rates: Mapping[str, Mapping[date | str, object]] | None = None,
        benchmarks: Mapping[str, Mapping[date | str, object]] | None = None,
        max_staleness_days: int = 0,
    ) -> None:
        if isinstance(max_staleness_days, bool) or max_staleness_days < 0:
            raise MarketDataError("max_staleness_days must be a non-negative integer")
        self.max_staleness_days = max_staleness_days
        self._prices: dict[tuple[str, str], dict[date, Decimal]] = {}
        for key, series in (prices or {}).items():
            if not (isinstance(key, tuple) and len(key) == 2):
                raise MarketDataError(f"price key must be (market, code), got {key!r}")
            market, code = str(key[0]), str(key[1])
            self._prices[(market, code)] = _normalise_series(
                series, f"price for {code}.{market}"
            )
        self._fx_rates: dict[str, dict[date, Decimal]] = {}
        for currency, series in (fx_rates or {}).items():
            code = str(currency).upper()
            self._fx_rates[code] = _normalise_series(series, f"FX rate for {code}")
        self._benchmarks: dict[str, dict[date, Decimal]] = {}
        for benchmark, series in (benchmarks or {}).items():
            name = str(benchmark)
            self._benchmarks[name] = _normalise_series(
                series, f"benchmark {name}"
            )

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> InMemoryMarketData:
        if not isinstance(payload, Mapping):
            raise MarketDataError("market data payload must be a JSON object")
        raw_prices = payload.get("prices") or {}
        if not isinstance(raw_prices, Mapping):
            raise MarketDataError("market data 'prices' must be an object")
        prices: dict[tuple[str, str], Mapping[str, object]] = {}
        for key_str, series in raw_prices.items():
            if not isinstance(key_str, str) or ":" not in key_str:
                raise MarketDataError(
                    f"price key must use 'MARKET:CODE' format, got {key_str!r}"
                )
            market, code = key_str.split(":", 1)
            prices[(market.strip(), code.strip())] = series  # type: ignore[assignment]
        max_staleness = payload.get("max_staleness_days", 0)
        if not isinstance(max_staleness, int) or isinstance(max_staleness, bool):
            raise MarketDataError("max_staleness_days must be an integer")
        return cls(
            prices=prices,
            fx_rates=payload.get("fx_rates") or {},  # type: ignore[arg-type]
            benchmarks=payload.get("benchmarks") or {},  # type: ignore[arg-type]
            max_staleness_days=max_staleness,
        )

    @classmethod
    def from_json_file(cls, path: Path | str) -> InMemoryMarketData:
        def _reject_float(raw: str) -> object:
            raise MarketDataError(
                f"JSON float {raw!r} is not allowed in market data; use decimal strings"
            )

        try:
            text = Path(path).read_text(encoding="utf-8")
            payload = json.loads(text, parse_float=_reject_float)
        except MarketDataError:
            raise
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MarketDataError(f"cannot read market data {path}: {exc}") from exc
        return cls.from_dict(payload)

    def get_price(self, market: str, code: str, as_of: date) -> Decimal:
        return _lookup_series(
            self._prices.get((market, code)),
            as_of,
            self.max_staleness_days,
            f"price for {code}.{market}",
        )

    def get_fx_rate(self, currency: str, as_of: date) -> Decimal:
        code = currency.upper()
        if code == "AUD":
            return ONE
        return _lookup_series(
            self._fx_rates.get(code),
            as_of,
            self.max_staleness_days,
            f"FX rate for {code}",
        )

    def get_benchmark_price(self, benchmark: str, as_of: date) -> Decimal:
        return _lookup_series(
            self._benchmarks.get(benchmark),
            as_of,
            self.max_staleness_days,
            f"benchmark {benchmark}",
        )


class CallableMarketData:
    """Adapter wrapping injected callables into ``MarketDataProvider``."""

    def __init__(
        self,
        *,
        price_fn: Callable[[str, str, date], Decimal] | None = None,
        fx_fn: Callable[[str, date], Decimal] | None = None,
        benchmark_fn: Callable[[str, date], Decimal] | None = None,
    ) -> None:
        self._price_fn = price_fn
        self._fx_fn = fx_fn
        self._benchmark_fn = benchmark_fn

    def get_price(self, market: str, code: str, as_of: date) -> Decimal:
        if self._price_fn is None:
            raise MarketDataError(
                f"no price provider configured for {code}.{market} on {as_of}"
            )
        return _positive_decimal(
            self._price_fn(market, code, as_of),
            f"price for {code}.{market} on {as_of}",
        )

    def get_fx_rate(self, currency: str, as_of: date) -> Decimal:
        if currency.upper() == "AUD":
            return ONE
        if self._fx_fn is None:
            raise MarketDataError(
                f"no FX provider configured for {currency} on {as_of}"
            )
        return _positive_decimal(
            self._fx_fn(currency, as_of), f"FX rate for {currency} on {as_of}"
        )

    def get_benchmark_price(self, benchmark: str, as_of: date) -> Decimal:
        if self._benchmark_fn is None:
            raise MarketDataError(
                f"no benchmark provider configured for {benchmark} on {as_of}"
            )
        return _positive_decimal(
            self._benchmark_fn(benchmark, as_of),
            f"benchmark {benchmark} on {as_of}",
        )


@dataclass
class _Lot:
    qty: Decimal
    local_basis: Decimal
    aud_basis: Decimal
    period_capital_aud: Decimal


def _require_provider_price(
    market_data: MarketDataProvider, market: str, code: str, as_of: date
) -> Decimal:
    return _positive_decimal(
        market_data.get_price(market, code, as_of),
        f"price for {code}.{market} on {as_of.isoformat()}",
    )


def _require_provider_fx(
    market_data: MarketDataProvider, currency: str, as_of: date
) -> Decimal:
    if currency.upper() == "AUD":
        return ONE
    return _positive_decimal(
        market_data.get_fx_rate(currency, as_of),
        f"FX rate for {currency} on {as_of.isoformat()}",
    )


def _require_provider_benchmark(
    market_data: MarketDataProvider, benchmark: str, as_of: date
) -> Decimal:
    return _positive_decimal(
        market_data.get_benchmark_price(benchmark, as_of),
        f"benchmark {benchmark} on {as_of.isoformat()}",
    )


def _trade_valuation(
    trade: Mapping[str, object], market_data: MarketDataProvider
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return ``(local_principal, aud_principal, fx_used, fee_aud)`` for a Buy/Sell."""
    qty = abs(D(trade["qty"]))
    price = D(trade["price"])
    market = str(trade["market"])
    code = str(trade["code"])
    currency = str(trade["currency"])
    brokerage = D(trade.get("brokerage") or 0)
    brokerage_currency = str(trade.get("brokerage_currency") or "AUD")
    trade_fx = trade.get("fx")
    trade_day = _parse_date(trade["date"], f"trade date for {code}")  # type: ignore[arg-type]

    if _is_crypto(market, code, currency):
        if trade_fx is None or trade_fx == "":
            raise TradeError(f"missing FX rate for crypto trade {code} on {trade_day}")
        coin_aud = _positive_decimal(trade_fx, f"AUD coin price for {code}")
        local_principal = qty * coin_aud
        aud_principal = local_principal
        fx_used = ONE
    elif currency == "AUD":
        local_principal = qty * price
        aud_principal = local_principal
        fx_used = ONE
    else:
        if trade_fx is None or trade_fx == "":
            raise TradeError(f"missing FX rate for {currency} trade {code} on {trade_day}")
        fx_used = _positive_decimal(trade_fx, f"FX rate for {code} on {trade_day}")
        local_principal = qty * price
        aud_principal = local_principal / fx_used

    if brokerage == 0:
        fee_aud = ZERO
    elif brokerage_currency == "AUD":
        fee_aud = brokerage
    elif brokerage_currency == currency and not _is_crypto(market, code, currency):
        fee_aud = brokerage / fx_used
    elif brokerage_currency == "USD" and trade_fx is not None and currency == "AUD":
        fee_fx = _positive_decimal(trade_fx, f"USD fee FX rate for {code}")
        fee_aud = brokerage / fee_fx
    else:
        fee_fx = _require_provider_fx(market_data, brokerage_currency, trade_day)
        fee_aud = brokerage / fee_fx

    return local_principal, aud_principal, fx_used, fee_aud


def _compute_capital_stats(
    start_date: date,
    end_date: date,
    opening_capital: Decimal,
    capital_deltas: Mapping[date, Decimal],
) -> tuple[int, Decimal]:
    """Return ``(active_days, average_capital_aud)`` over ``[start_date, end_date]``.

    ``capital_deltas`` maps effective boundary dates (buy at ``d``, sell at
    ``d + 1``) to signed AUD capital changes.
    """
    end_excl = end_date + timedelta(days=1)
    boundaries = sorted(
        {start_date, end_excl}
        | {day for day in capital_deltas if start_date <= day <= end_excl}
    )
    capital = opening_capital
    active_days = 0
    capital_days = ZERO
    for left, right in pairwise(boundaries):
        capital += capital_deltas.get(left, ZERO)
        if capital < 0:
            # Tiny 28th-digit residual after exact lot exhaustion clamps cleanly to 0.
            if capital > Decimal("-1e-20"):
                capital = ZERO
            else:
                raise PerformanceError(
                    f"invested capital went negative ({capital}) on {left.isoformat()}"
                )
        span = (right - left).days
        if span > 0 and capital > 0:
            active_days += span
            capital_days += capital * Decimal(span)
    if active_days == 0:
        return 0, ZERO
    return active_days, capital_days / Decimal(active_days)


def annualise_return(
    total_return: Decimal | None,
    active_days: int,
    days_per_year: Decimal = DAYS_PER_YEAR,
) -> Decimal | None:
    """Compound ``total_return`` over ``active_days`` to an annualised rate."""
    if total_return is None or active_days <= 0:
        return None
    if total_return == ZERO:
        return ZERO
    growth = ONE + total_return
    if growth < ZERO:
        return None
    if growth == ZERO:
        return Decimal(-1)
    active = Decimal(active_days)
    if active == days_per_year:
        return total_return
    exponent = days_per_year / active
    return (growth.ln() * exponent).exp() - ONE


def _annualise_components(
    total_return: Decimal | None,
    annualised_total: Decimal | None,
    components: tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None],
    active_days: int,
    days_per_year: Decimal = DAYS_PER_YEAR,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    if annualised_total is None or total_return is None or active_days <= 0:
        return (None, None, None, None)
    active = Decimal(active_days)
    if active == days_per_year:
        return components
    if total_return == ZERO:
        scale = days_per_year / active
    else:
        scale = annualised_total / total_return
    return tuple(
        None if item is None else item * scale for item in components
    )  # type: ignore[return-value]


def _parse_income_stream(
    stream: io.TextIOBase,
    market_by_code: Mapping[str, str] | None,
) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    reader = csv.DictReader(stream, strict=True)
    if reader.fieldnames != list(INCOME_CSV_FIELDS):
        raise PerformanceError(
            "income CSV header mismatch; expected " + ",".join(INCOME_CSV_FIELDS)
        )
    for row in reader:
        if None in row or None in row.values() or not row["code"].strip():
            raise PerformanceError(
                f"income line {reader.line_num}: expected a code and all columns"
            )
        code = row["code"].strip()
        kind = row["kind"].strip()
        if kind not in ("dividend", "distribution"):
            raise PerformanceError(
                f"income line {reader.line_num}: expected dividend or distribution"
            )
        pay_raw = row["pay_date"].strip()
        fy_raw = row["statement_fy"].strip()
        if pay_raw:
            event_date = _parse_date(
                pay_raw, f"income line {reader.line_num} pay_date"
            )
        elif kind == "distribution" and len(fy_raw) == 4 and fy_raw.isdecimal():
            event_date = date(int(fy_raw), 6, 30)
        else:
            raise PerformanceError(
                f"income line {reader.line_num}: missing pay_date for {kind}"
            )
        franked = _non_negative_decimal(row["franked"] or "0", "franked")
        unfranked = _non_negative_decimal(row["unfranked"] or "0", "unfranked")
        foreign = _non_negative_decimal(
            row["foreign_income"] or "0", "foreign_income"
        )
        other = _non_negative_decimal(row["other_income"] or "0", "other_income")
        franking_credit = _non_negative_decimal(
            row["franking_credit"] or "0", "franking_credit"
        )
        cash_amount = (
            money_round(franked)
            + money_round(unfranked)
            + money_round(foreign)
            + money_round(other)
        )
        event: dict[str, object] = {
            "code": code,
            "date": event_date,
            "amount": cash_amount,
            "currency": "AUD",
            "franking_credit": money_round(franking_credit),
        }
        if market_by_code and code in market_by_code:
            event["market"] = market_by_code[code]
        events.append(event)
    return events


def load_income_register_events(
    stream_or_path: Path | str | io.TextIOBase,
    market_by_code: Mapping[str, str] | None = None,
) -> list[dict[str, object]]:
    """Read ``income.py`` register CSV rows into performance income events."""
    if isinstance(stream_or_path, (Path, str)):
        with Path(stream_or_path).open(encoding="utf-8-sig", newline="") as stream:
            return _parse_income_stream(stream, market_by_code)
    return _parse_income_stream(stream_or_path, market_by_code)


def _normalise_income_events(
    income_events: Iterable[Mapping[str, object]] | None,
    start_date: date,
    end_date: date,
    markets_by_code: Mapping[str, set[str]],
    market_data: MarketDataProvider,
    include_franking_credits: bool,
) -> tuple[
    dict[tuple[str, str], Decimal],
    dict[tuple[str, str], Decimal],
    dict[tuple[str, str], Decimal],
]:
    income_aud: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    franking_aud: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    income_fees_aud: dict[tuple[str, str], Decimal] = defaultdict(Decimal)

    for raw in income_events or ():
        if not isinstance(raw, Mapping):
            raise PerformanceError("each income event must be a mapping")
        code = str(raw.get("code") or "").strip()
        if not code:
            raise PerformanceError("income event is missing code")
        event_date = _parse_date(raw.get("date"), f"income date for {code}")  # type: ignore[arg-type]
        if not (start_date <= event_date <= end_date):
            continue

        market = str(raw.get("market") or "").strip()
        if not market:
            candidates = sorted(markets_by_code.get(code, set()))
            if len(candidates) == 1:
                market = candidates[0]
            elif len(candidates) > 1:
                raise PerformanceError(
                    f"income event for {code} on {event_date.isoformat()} is "
                    f"ambiguous across markets {', '.join(candidates)}; specify market"
                )
            else:
                market = "UNMAPPED"

        currency = str(raw.get("currency") or "AUD").strip().upper()
        amount = _non_negative_decimal(raw.get("amount", 0), f"income amount for {code}")
        franking = _non_negative_decimal(
            raw.get("franking_credit", 0), f"franking_credit for {code}"
        )
        fee = _non_negative_decimal(raw.get("fees", 0), f"income fee for {code}")
        fee_currency = str(raw.get("fee_currency") or currency).strip().upper()

        if currency == "AUD":
            amount_aud = amount
        else:
            raw_fx = raw.get("fx_rate")
            if raw_fx is not None and raw_fx != "":
                fx = _positive_decimal(
                    raw_fx, f"income FX rate for {code} on {event_date.isoformat()}"
                )
            else:
                fx = _require_provider_fx(market_data, currency, event_date)
            amount_aud = amount / fx

        if fee == 0:
            fee_aud = ZERO
        elif fee_currency == "AUD":
            fee_aud = fee
        elif fee_currency == currency and raw.get("fx_rate") not in (None, ""):
            fee_fx = _positive_decimal(
                raw["fx_rate"], f"income fee FX rate for {code}"
            )
            fee_aud = fee / fee_fx
        else:
            fee_fx = _require_provider_fx(market_data, fee_currency, event_date)
            fee_aud = fee / fee_fx

        key = (market, code)
        franking_aud[key] += franking
        income_aud[key] += amount_aud + (franking if include_franking_credits else ZERO)
        income_fees_aud[key] += fee_aud

    return income_aud, franking_aud, income_fees_aud


def _build_return_metrics(
    *,
    capital_gain_aud: Decimal,
    income_aud: Decimal,
    currency_gain_aud: Decimal,
    fees_aud: Decimal,
    average_capital_aud: Decimal,
    active_days: int,
) -> dict[str, object]:
    net_return_aud = capital_gain_aud + income_aud + currency_gain_aud - fees_aud
    if average_capital_aud > ZERO:
        capital_pct: Decimal | None = capital_gain_aud / average_capital_aud
        income_pct: Decimal | None = income_aud / average_capital_aud
        currency_pct: Decimal | None = currency_gain_aud / average_capital_aud
        fees_pct: Decimal | None = fees_aud / average_capital_aud
        total_pct: Decimal | None = net_return_aud / average_capital_aud
    else:
        capital_pct = income_pct = currency_pct = fees_pct = total_pct = None

    ann_total = annualise_return(total_pct, active_days)
    ann_cap, ann_inc, ann_fx, ann_fees = _annualise_components(
        total_pct, ann_total, (capital_pct, income_pct, currency_pct, fees_pct), active_days
    )

    return {
        "capital_gain_aud": _plain(capital_gain_aud),
        "capital_gain_aud_display": _format_aud_signed(capital_gain_aud),
        "income_aud": _plain(income_aud),
        "income_aud_display": _format_aud_signed(income_aud),
        "currency_gain_aud": _plain(currency_gain_aud),
        "currency_gain_aud_display": _format_aud_signed(currency_gain_aud),
        "fees_aud": _plain(fees_aud),
        "fees_aud_display": money(fees_aud),
        "net_return_aud": _plain(net_return_aud),
        "net_return_aud_display": _format_aud_signed(net_return_aud),
        "capital_return_pct": _plain(capital_pct),
        "capital_return_pct_display": _format_pct(capital_pct),
        "income_return_pct": _plain(income_pct),
        "income_return_pct_display": _format_pct(income_pct),
        "currency_return_pct": _plain(currency_pct),
        "currency_return_pct_display": _format_pct(currency_pct),
        "fees_return_pct": _plain(fees_pct),
        "fees_return_pct_display": _format_pct(fees_pct),
        "total_return_pct": _plain(total_pct),
        "total_return_pct_display": _format_pct(total_pct),
        "annualised_capital_pct": _plain(ann_cap),
        "annualised_capital_pct_display": _format_pct(ann_cap),
        "annualised_income_pct": _plain(ann_inc),
        "annualised_income_pct_display": _format_pct(ann_inc),
        "annualised_currency_pct": _plain(ann_fx),
        "annualised_currency_pct_display": _format_pct(ann_fx),
        "annualised_fees_pct": _plain(ann_fees),
        "annualised_fees_pct_display": _format_pct(ann_fees),
        "annualised_return_pct": _plain(ann_total),
        "annualised_return_pct_display": _format_pct(ann_total),
    }


def calculate_performance(
    trades: Iterable[Mapping[str, object]],
    *,
    start_date: date | str,
    end_date: date | str,
    market_data: MarketDataProvider,
    income_events: Iterable[Mapping[str, object]] | None = None,
    benchmark: str | None = None,
    benchmark_currency: str = "AUD",
    method: str = "fifo",
    include_franking_credits: bool = False,
) -> dict[str, object]:
    """Calculate annualised portfolio performance and currency contribution.

    Parameters
    ----------
    trades:
        Trade dicts in ``cgt.load_trades`` format.
    start_date, end_date:
        Inclusive reporting window (``start_date <= end_date``). Opening
        positions are holdings as of ``opening_as_of = start_date - 1 day``.
    market_data:
        Injectable ``MarketDataProvider`` supplying historical prices, FX
        rates (foreign per 1 AUD), and AUD benchmark levels.
    income_events:
        Optional period dividends/distributions (direct dicts or loaded via
        ``load_income_register_events``).
    benchmark:
        Optional benchmark identifier queried on ``opening_as_of`` and
        ``end_date``. Defaults to AUD pricing (``benchmark_currency="AUD"``).
    method:
        Intra-period lot consumption order (``"fifo"`` or ``"lifo"``).
    include_franking_credits:
        Whether to add franking credits into ``income_aud`` (default False).
    """
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")
    if start > end:
        raise PerformanceError(
            f"start_date ({start.isoformat()}) cannot be after end_date ({end.isoformat()})"
        )
    method_norm = str(method).strip().lower()
    if method_norm not in VALID_PERF_METHODS:
        raise PerformanceError(
            f"method must be one of {', '.join(VALID_PERF_METHODS)}, got {method!r}"
        )

    opening_as_of = start - timedelta(days=1)
    period_days = (end - opening_as_of).days

    # Preserve input order for same-day trades while sorting chronologically.
    normalised_trades: list[dict[str, object]] = []
    for raw_trade in trades:
        trade = dict(raw_trade)
        trade["date"] = _parse_date(trade["date"], "trade date")  # type: ignore[arg-type]
        normalised_trades.append(trade)
    through_end = sorted(
        (t for t in normalised_trades if t["date"] <= end),
        key=lambda t: t["date"],
    )
    for trade in through_end:
        validate_trade(trade)

    before = [t for t in through_end if t["date"] <= opening_as_of]
    within = [t for t in through_end if start <= t["date"] <= end]

    # Reuse cgt.run to enforce exact oversell, split, and cost-base guards.
    _, opening_parcels, opening_warnings = run(before, method=method_norm)
    _, closing_parcels, closing_warnings = run(through_end, method=method_norm)
    warnings = list(dict.fromkeys([*opening_warnings, *closing_warnings]))

    # Track metadata (name, quote currency) per (market, code).
    names: dict[tuple[str, str], str] = {}
    currencies: dict[tuple[str, str], str] = {}
    markets_by_code: dict[str, set[str]] = defaultdict(set)
    for trade in through_end:
        key = (str(trade["market"]), str(trade["code"]))
        markets_by_code[key[1]].add(key[0])
        if trade.get("name"):
            names[key] = str(trade["name"])
        if trade.get("currency") and trade["type"] in ("Buy", "Sell"):
            currencies[key] = str(trade["currency"])

    income_by_key, franking_by_key, income_fees_by_key = _normalise_income_events(
        income_events,
        start,
        end,
        markets_by_code,
        market_data,
        include_franking_credits,
    )

    opening_qty_by_key = {
        key: dsum(p[1] for p in queue)
        for key, queue in opening_parcels.items()
        if queue
    }
    closing_qty_by_key = {
        key: dsum(p[1] for p in queue)
        for key, queue in closing_parcels.items()
        if queue
    }

    within_by_key: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    for trade in within:
        within_by_key[(str(trade["market"]), str(trade["code"]))].append(trade)

    active_keys = sorted(
        set(opening_qty_by_key)
        | set(closing_qty_by_key)
        | set(within_by_key)
        | set(income_by_key)
        | set(franking_by_key)
        | set(income_fees_by_key)
    )

    holding_rows: list[dict[str, object]] = []
    portfolio_opening_val = ZERO
    portfolio_closing_val = ZERO
    portfolio_buys_aud = ZERO
    portfolio_sells_aud = ZERO
    portfolio_capital_gain = ZERO
    portfolio_income = ZERO
    portfolio_franking = ZERO
    portfolio_currency_gain = ZERO
    portfolio_fees = ZERO
    portfolio_capital_deltas: dict[date, Decimal] = defaultdict(Decimal)

    # Track per-holding raw numbers so we can attach portfolio contribution %.
    holding_net_returns: list[Decimal] = []

    for key in active_keys:
        market, code = key
        currency = currencies.get(key, "AUD")
        is_crypto = _is_crypto(market, code, currency)
        open_qty = opening_qty_by_key.get(key, ZERO)
        close_qty = closing_qty_by_key.get(key, ZERO)

        lots: list[_Lot] = []
        open_val_aud = ZERO
        if open_qty > ZERO:
            open_price = _require_provider_price(market_data, market, code, opening_as_of)
            open_fx = (
                ONE
                if (currency == "AUD" or is_crypto)
                else _require_provider_fx(market_data, currency, opening_as_of)
            )
            open_local = open_qty * open_price
            open_val_aud = open_local / open_fx
            lots.append(
                _Lot(
                    qty=open_qty,
                    local_basis=open_local,
                    aud_basis=open_val_aud,
                    period_capital_aud=open_val_aud,
                )
            )

        capital_gain_aud = ZERO
        currency_gain_aud = ZERO
        fees_aud = income_fees_by_key.get(key, ZERO)
        buys_aud = ZERO
        sells_aud = ZERO
        holding_deltas: dict[date, Decimal] = defaultdict(Decimal)

        for trade in within_by_key.get(key, ()):
            t_type = str(trade["type"])
            t_day: date = trade["date"]  # type: ignore[assignment]
            if t_type == "Buy":
                local_p, aud_p, _, fee_aud = _trade_valuation(trade, market_data)
                qty = abs(D(trade["qty"]))
                cash_out = aud_p + fee_aud
                lots.append(
                    _Lot(
                        qty=qty,
                        local_basis=local_p,
                        aud_basis=aud_p,
                        period_capital_aud=cash_out,
                    )
                )
                fees_aud += fee_aud
                buys_aud += cash_out
                holding_deltas[t_day] += cash_out
                portfolio_capital_deltas[t_day] += cash_out
            elif t_type == "Split":
                held = dsum(lot.qty for lot in lots)
                if held == ZERO:
                    continue
                new_held = held + abs(D(trade["qty"]))
                allocated = ZERO
                for idx, lot in enumerate(lots):
                    if idx == len(lots) - 1:
                        lot.qty = new_held - allocated
                    else:
                        lot.qty = lot.qty * new_held / held
                        allocated += lot.qty
            elif t_type == "Adjustment":
                # AMIT cost-base adjustments affect CGT cost base, not market value.
                continue
            elif t_type == "Sell":
                local_p, aud_p, sell_fx, fee_aud = _trade_valuation(trade, market_data)
                sell_qty = abs(D(trade["qty"]))
                fees_aud += fee_aud
                sells_aud += aud_p - fee_aud

                remaining = sell_qty
                local_left = local_p
                aud_left = aud_p
                disposed_capital = ZERO

                while remaining > ZERO:
                    idx = 0 if method_norm == "fifo" else len(lots) - 1
                    lot = lots[idx]
                    take = min(lot.qty, remaining)
                    if take == lot.qty:
                        slice_local = lot.local_basis
                        slice_aud = lot.aud_basis
                        slice_cap = lot.period_capital_aud
                    else:
                        slice_local = lot.local_basis * take / lot.qty
                        slice_aud = lot.aud_basis * take / lot.qty
                        slice_cap = lot.period_capital_aud * take / lot.qty

                    if take == remaining:
                        proc_local = local_left
                        proc_aud = aud_left
                    else:
                        proc_local = local_p * take / sell_qty
                        proc_aud = aud_p * take / sell_qty

                    slice_cap_gain = (proc_local - slice_local) / sell_fx
                    slice_fx_gain = (proc_aud - slice_aud) - slice_cap_gain
                    capital_gain_aud += slice_cap_gain
                    currency_gain_aud += slice_fx_gain
                    disposed_capital += slice_cap

                    lot.qty -= take
                    lot.local_basis -= slice_local
                    lot.aud_basis -= slice_aud
                    lot.period_capital_aud -= slice_cap
                    if lot.qty == ZERO:
                        del lots[idx]

                    remaining -= take
                    local_left -= proc_local
                    aud_left -= proc_aud

                # Sell reduces invested capital after the sale day closes.
                next_day = t_day + timedelta(days=1)
                holding_deltas[next_day] -= disposed_capital
                portfolio_capital_deltas[next_day] -= disposed_capital

        close_val_aud = ZERO
        if close_qty > ZERO:
            close_price = _require_provider_price(market_data, market, code, end)
            close_fx = (
                ONE
                if (currency == "AUD" or is_crypto)
                else _require_provider_fx(market_data, currency, end)
            )
            close_local_total = close_qty * close_price
            close_val_aud = close_local_total / close_fx
            rem_local = close_local_total
            rem_aud = close_val_aud
            for idx, lot in enumerate(lots):
                if idx == len(lots) - 1:
                    lot_local = rem_local
                    lot_aud = rem_aud
                else:
                    lot_local = close_local_total * lot.qty / close_qty
                    lot_aud = close_val_aud * lot.qty / close_qty
                    rem_local -= lot_local
                    rem_aud -= lot_aud
                lot_cap_gain = (lot_local - lot.local_basis) / close_fx
                lot_fx_gain = (lot_aud - lot.aud_basis) - lot_cap_gain
                capital_gain_aud += lot_cap_gain
                currency_gain_aud += lot_fx_gain

        inc_aud = income_by_key.get(key, ZERO)
        frank_aud = franking_by_key.get(key, ZERO)
        h_active_days, h_avg_cap = _compute_capital_stats(
            start, end, open_val_aud, holding_deltas
        )
        metrics = _build_return_metrics(
            capital_gain_aud=capital_gain_aud,
            income_aud=inc_aud,
            currency_gain_aud=currency_gain_aud,
            fees_aud=fees_aud,
            average_capital_aud=h_avg_cap,
            active_days=h_active_days,
        )
        net_ret = capital_gain_aud + inc_aud + currency_gain_aud - fees_aud
        holding_net_returns.append(net_ret)

        holding_rows.append(
            {
                "code": code,
                "market": market,
                "name": names.get(key, ""),
                "currency": "AUD" if is_crypto else currency,
                "opening_qty": _plain(open_qty),
                "closing_qty": _plain(close_qty),
                "active_days": h_active_days,
                "opening_value_aud": _plain(open_val_aud),
                "opening_value_aud_display": money(open_val_aud),
                "closing_value_aud": _plain(close_val_aud),
                "closing_value_aud_display": money(close_val_aud),
                "buys_aud": _plain(buys_aud),
                "buys_aud_display": money(buys_aud),
                "sells_aud": _plain(sells_aud),
                "sells_aud_display": money(sells_aud),
                "average_capital_aud": _plain(h_avg_cap),
                "average_capital_aud_display": money(h_avg_cap),
                "franking_credits_aud": _plain(frank_aud),
                "franking_credits_aud_display": money(frank_aud),
                **metrics,
            }
        )

        portfolio_opening_val += open_val_aud
        portfolio_closing_val += close_val_aud
        portfolio_buys_aud += buys_aud
        portfolio_sells_aud += sells_aud
        portfolio_capital_gain += capital_gain_aud
        portfolio_income += inc_aud
        portfolio_franking += frank_aud
        portfolio_currency_gain += currency_gain_aud
        portfolio_fees += fees_aud

    p_active_days, p_avg_cap = _compute_capital_stats(
        start, end, portfolio_opening_val, portfolio_capital_deltas
    )
    p_metrics = _build_return_metrics(
        capital_gain_aud=portfolio_capital_gain,
        income_aud=portfolio_income,
        currency_gain_aud=portfolio_currency_gain,
        fees_aud=portfolio_fees,
        average_capital_aud=p_avg_cap,
        active_days=p_active_days,
    )

    for row, net_ret in zip(holding_rows, holding_net_returns):
        contrib = (net_ret / p_avg_cap) if p_avg_cap > ZERO else None
        row["portfolio_contribution_pct"] = _plain(contrib)
        row["portfolio_contribution_pct_display"] = _format_pct(contrib)

    net_cash_flow_aud = portfolio_buys_aud - portfolio_sells_aud
    portfolio_summary = {
        "opening_value_aud": _plain(portfolio_opening_val),
        "opening_value_aud_display": money(portfolio_opening_val),
        "closing_value_aud": _plain(portfolio_closing_val),
        "closing_value_aud_display": money(portfolio_closing_val),
        "buys_aud": _plain(portfolio_buys_aud),
        "buys_aud_display": money(portfolio_buys_aud),
        "sells_aud": _plain(portfolio_sells_aud),
        "sells_aud_display": money(portfolio_sells_aud),
        "net_cash_flow_aud": _plain(net_cash_flow_aud),
        "net_cash_flow_aud_display": _format_aud_signed(net_cash_flow_aud),
        "average_capital_aud": _plain(p_avg_cap),
        "average_capital_aud_display": money(p_avg_cap),
        "franking_credits_aud": _plain(portfolio_franking),
        "franking_credits_aud_display": money(portfolio_franking),
        **p_metrics,
    }

    benchmark_result: dict[str, object] | None = None
    if benchmark:
        bench_ccy = benchmark_currency.strip().upper() or "AUD"
        b0_raw = _require_provider_benchmark(market_data, benchmark, opening_as_of)
        b1_raw = _require_provider_benchmark(market_data, benchmark, end)
        b0_fx = (
            ONE
            if bench_ccy == "AUD"
            else _require_provider_fx(market_data, bench_ccy, opening_as_of)
        )
        b1_fx = (
            ONE
            if bench_ccy == "AUD"
            else _require_provider_fx(market_data, bench_ccy, end)
        )
        b0_aud = b0_raw / b0_fx
        b1_aud = b1_raw / b1_fx
        b_total = (b1_aud - b0_aud) / b0_aud
        b_ann = annualise_return(b_total, period_days)
        p_total = (
            D(portfolio_summary["total_return_pct"])
            if portfolio_summary["total_return_pct"] is not None
            else None
        )
        p_ann = (
            D(portfolio_summary["annualised_return_pct"])
            if portfolio_summary["annualised_return_pct"] is not None
            else None
        )
        excess_total = (p_total - b_total) if p_total is not None else None
        excess_ann = (
            (p_ann - b_ann) if (p_ann is not None and b_ann is not None) else None
        )
        benchmark_result = {
            "name": benchmark,
            "currency": "AUD",
            "source_currency": bench_ccy,
            "opening_as_of": opening_as_of.isoformat(),
            "closing_as_of": end.isoformat(),
            "period_days": period_days,
            "opening_price_aud": _plain(b0_aud),
            "opening_price_aud_display": money(b0_aud),
            "closing_price_aud": _plain(b1_aud),
            "closing_price_aud_display": money(b1_aud),
            "total_return_pct": _plain(b_total),
            "total_return_pct_display": _format_pct(b_total),
            "annualised_return_pct": _plain(b_ann),
            "annualised_return_pct_display": _format_pct(b_ann),
            "excess_total_return_pct": _plain(excess_total),
            "excess_total_return_pct_display": _format_pct(excess_total),
            "excess_annualised_return_pct": _plain(excess_ann),
            "excess_annualised_return_pct_display": _format_pct(excess_ann),
        }

    return {
        "period": {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "opening_as_of": opening_as_of.isoformat(),
            "closing_as_of": end.isoformat(),
            "period_days": period_days,
            "active_days": p_active_days,
            "is_sub_year": p_active_days < 365,
        },
        "method": method_norm,
        "include_franking_credits": bool(include_franking_credits),
        "portfolio": portfolio_summary,
        "benchmark": benchmark_result,
        "holdings": holding_rows,
        "warnings": warnings,
    }


def export_performance_csv(report: Mapping[str, object]) -> str:
    """Serialise per-holding and portfolio performance rows to in-memory CSV."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    period = report["period"]
    portfolio = report["portfolio"]
    holdings = report["holdings"]
    if (
        not isinstance(period, Mapping)
        or not isinstance(portfolio, Mapping)
        or not isinstance(holdings, list)
    ):
        raise PerformanceError("invalid performance report structure")
    fields = (
        "start_date",
        "end_date",
        "market",
        "code",
        "currency",
        "opening_value_aud",
        "closing_value_aud",
        "average_capital_aud",
        "capital_gain_aud",
        "income_aud",
        "currency_gain_aud",
        "fees_aud",
        "net_return_aud",
        "total_return_pct",
        "annualised_return_pct",
        "portfolio_contribution_pct",
    )
    writer.writerow(fields)
    for row in holdings:
        writer.writerow(
            [
                period["start_date"],
                period["end_date"],
                _safe_text(row["market"]),
                _safe_text(row["code"]),
                _safe_text(row["currency"]),
                row["opening_value_aud"],
                row["closing_value_aud"],
                row["average_capital_aud"],
                row["capital_gain_aud"],
                row["income_aud"],
                row["currency_gain_aud"],
                row["fees_aud"],
                row["net_return_aud"],
                row["total_return_pct"] or "",
                row["annualised_return_pct"] or "",
                row["portfolio_contribution_pct"] or "",
            ]
        )
    writer.writerow(
        [
            period["start_date"],
            period["end_date"],
            "PORTFOLIO",
            "TOTAL",
            "AUD",
            portfolio["opening_value_aud"],
            portfolio["closing_value_aud"],
            portfolio["average_capital_aud"],
            portfolio["capital_gain_aud"],
            portfolio["income_aud"],
            portfolio["currency_gain_aud"],
            portfolio["fees_aud"],
            portfolio["net_return_aud"],
            portfolio["total_return_pct"] or "",
            portfolio["annualised_return_pct"] or "",
            portfolio["total_return_pct"] or "",
        ]
    )
    return output.getvalue()


def format_performance_table(report: Mapping[str, object]) -> str:
    """Format a human-readable terminal summary of performance and FX impact."""
    period = report["period"]
    portfolio = report["portfolio"]
    benchmark = report["benchmark"]
    holdings = report["holdings"]
    if not isinstance(period, Mapping) or not isinstance(portfolio, Mapping):
        raise PerformanceError("invalid performance report structure")

    lines = [
        (
            f"Performance ({period['start_date']} to {period['end_date']}, "
            f"{period['period_days']}d period / {period['active_days']}d active, "
            f"method={report['method']})"
        ),
        (
            f"  Opening value:      {portfolio['opening_value_aud_display']:>14}   "
            f"Closing value:   {portfolio['closing_value_aud_display']:>14}"
        ),
        (
            f"  Average capital:    {portfolio['average_capital_aud_display']:>14}   "
            f"Net cash flow:   {portfolio['net_cash_flow_aud_display']:>14}"
        ),
        "",
        "  Attribution (AUD)           Amount       Period %   Annualised %",
        (
            f"  Capital gain        {portfolio['capital_gain_aud_display']:>14}   "
            f"{portfolio['capital_return_pct_display']:>10}   "
            f"{portfolio['annualised_capital_pct_display']:>12}"
        ),
        (
            f"  Income              {portfolio['income_aud_display']:>14}   "
            f"{portfolio['income_return_pct_display']:>10}   "
            f"{portfolio['annualised_income_pct_display']:>12}"
        ),
        (
            f"  Currency (FX)       {portfolio['currency_gain_aud_display']:>14}   "
            f"{portfolio['currency_return_pct_display']:>10}   "
            f"{portfolio['annualised_currency_pct_display']:>12}"
        ),
        (
            f"  Less fees           {portfolio['fees_aud_display']:>14}   "
            f"{portfolio['fees_return_pct_display']:>10}   "
            f"{portfolio['annualised_fees_pct_display']:>12}"
        ),
        "  ----------------------------------------------------------------",
        (
            f"  Net return          {portfolio['net_return_aud_display']:>14}   "
            f"{portfolio['total_return_pct_display']:>10}   "
            f"{portfolio['annualised_return_pct_display']:>12}"
        ),
    ]

    if isinstance(benchmark, Mapping):
        lines.extend(
            [
                "",
                (
                    f"  Benchmark ({benchmark['name']}, AUD): "
                    f"{benchmark['opening_price_aud_display']} -> "
                    f"{benchmark['closing_price_aud_display']}"
                ),
                (
                    f"  Benchmark return:   {benchmark['total_return_pct_display']:>10} period  "
                    f"{benchmark['annualised_return_pct_display']:>10} p.a."
                ),
                (
                    f"  Excess vs benchmark:{benchmark['excess_total_return_pct_display']:>10} period  "
                    f"{benchmark['excess_annualised_return_pct_display']:>10} p.a."
                ),
            ]
        )

    if holdings:
        lines.extend(
            [
                "",
                "  By holding:",
                (
                    f"  {'Holding':<14} {'Capital':>11} {'Income':>10} {'Currency':>11} "
                    f"{'Fees':>9} {'Net AUD':>11} {'Total %':>9} {'Ann %':>9}"
                ),
            ]
        )
        for row in holdings:  # type: ignore[union-attr]
            label = f"{row['code']}.{row['market']}"
            lines.append(
                f"  {label:<14} {row['capital_gain_aud_display']:>11} "
                f"{row['income_aud_display']:>10} "
                f"{row['currency_gain_aud_display']:>11} "
                f"{row['fees_aud_display']:>9} "
                f"{row['net_return_aud_display']:>11} "
                f"{row['total_return_pct_display']:>9} "
                f"{row['annualised_return_pct_display']:>9}"
            )
    return "\n".join(lines)


def synthetic_demo_market_data() -> InMemoryMarketData:
    """Offline synthetic market data paired with ``samples/demo-trades.synthetic.csv``."""
    return InMemoryMarketData(
        prices={
            ("ASX", "SYNA"): {
                "2025-06-30": "12.00",
                "2025-12-31": "14.50",
                "2026-06-30": "15.00",
            },
            ("ASX", "SYNB"): {
                "2025-12-31": "19.00",
                "2026-06-30": "19.50",
            },
            ("NASDAQ", "SYNC"): {
                "2025-12-31": "62.00",
                "2026-06-30": "80.00",
            },
            ("CRYPTO", "SYND"): {
                "2025-12-31": "84000.00",
                "2026-06-30": "92000.00",
            },
        },
        fx_rates={
            "USD": {
                "2025-06-30": "0.66",
                "2025-12-31": "0.64",
                "2026-05-01": "0.625",
                "2026-06-30": "0.60",
            }
        },
        benchmarks={
            "SYN_ASX200": {
                "2025-06-30": "100.00",
                "2025-12-31": "105.00",
                "2026-06-30": "110.00",
            }
        },
    )


def synthetic_demo_income() -> list[dict[str, object]]:
    """Offline synthetic dividends paired with ``samples/demo-trades.synthetic.csv``."""
    return [
        {
            "code": "SYNA",
            "market": "ASX",
            "date": date(2025, 9, 15),
            "amount": Decimal("45.00"),
            "currency": "AUD",
            "franking_credit": Decimal("19.29"),
        },
        {
            "code": "SYNB",
            "market": "ASX",
            "date": date(2026, 3, 20),
            "amount": Decimal("30.00"),
            "currency": "AUD",
            "franking_credit": Decimal("12.86"),
        },
        {
            "code": "SYNC",
            "market": "NASDAQ",
            "date": date(2026, 5, 1),
            "amount": Decimal("15.00"),
            "currency": "USD",
            "fx_rate": Decimal("0.625"),
        },
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Calculate annualised performance, FX contribution, and AUD benchmark"
    )
    parser.add_argument("trades", nargs="?", help="Path to trades CSV/XLSX")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run offline on samples/demo-trades.synthetic.csv with synthetic prices/FX",
    )
    parser.add_argument(
        "--market-data",
        help="Path to offline JSON historical prices, FX rates, and benchmarks",
    )
    parser.add_argument(
        "--income",
        help="Optional income register CSV (income.py format)",
    )
    parser.add_argument(
        "--fy",
        type=int,
        help="Australian financial year ending 30 June (e.g. 2026)",
    )
    parser.add_argument("--start", help="Period start date YYYY-MM-DD")
    parser.add_argument("--end", help="Period end date YYYY-MM-DD")
    parser.add_argument(
        "--benchmark",
        help="Benchmark key from market data (AUD), e.g. SYN_ASX200",
    )
    parser.add_argument(
        "--method",
        default="fifo",
        choices=VALID_PERF_METHODS,
        help="Intra-period parcel lot consumption order (default: fifo)",
    )
    parser.add_argument(
        "--include-franking-credits",
        action="store_true",
        help="Include franking credits in income return",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "csv"),
        default="text",
        help="Output format (default: text)",
    )
    args = parser.parse_args(argv)

    if args.fy and (args.start or args.end):
        parser.error("use either --fy or --start/--end, not both")
    if bool(args.start) != bool(args.end):
        parser.error("provide both --start and --end")

    if args.fy is not None:
        if not 1001 <= args.fy <= 9999:
            parser.error("--fy must be a four-digit year from 1001 to 9999")
        start_date = date(args.fy - 1, 7, 1)
        end_date = date(args.fy, 6, 30)
    elif args.start and args.end:
        start_date = _parse_date(args.start, "--start")
        end_date = _parse_date(args.end, "--end")
    elif args.demo:
        start_date = date(2025, 7, 1)
        end_date = date(2026, 6, 30)
    else:
        parser.error("provide --fy or --start and --end")

    try:
        if args.demo:
            demo_csv = (
                Path(__file__).resolve().parent.parent
                / "samples"
                / "demo-trades.synthetic.csv"
            )
            trades = load_trades(str(demo_csv))
            market_data = (
                InMemoryMarketData.from_json_file(args.market_data)
                if args.market_data
                else synthetic_demo_market_data()
            )
            income_events = (
                load_income_register_events(args.income)
                if args.income
                else synthetic_demo_income()
            )
            benchmark = args.benchmark if args.benchmark is not None else "SYN_ASX200"
        else:
            if not args.trades:
                parser.error("provide a trades file or --demo")
            if not args.market_data:
                parser.error("provide --market-data JSON or use --demo")
            trades = load_trades(args.trades)
            market_data = InMemoryMarketData.from_json_file(args.market_data)
            income_events = (
                load_income_register_events(args.income) if args.income else None
            )
            benchmark = args.benchmark

        report = calculate_performance(
            trades,
            start_date=start_date,
            end_date=end_date,
            market_data=market_data,
            income_events=income_events,
            benchmark=benchmark,
            method=args.method,
            include_franking_credits=args.include_franking_credits,
        )
    except (AmountError, MarketDataError, PerformanceError, TradeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(report, indent=2))
    elif args.format == "csv":
        sys.stdout.write(export_performance_csv(report))
    else:
        print(format_performance_table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
