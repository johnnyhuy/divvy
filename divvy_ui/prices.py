"""Cached prices and FX for current holdings, with manual overrides.

Yahoo Finance supplies share prices and FX, CoinGecko supplies crypto in AUD.
Lookups happen only when the caller asks for them (``online=True``), and each
request carries a ticker or a currency pair and nothing else: no quantities,
costs, names or files.

FX follows the trade CSV convention: foreign currency per AUD, so
``AUD = foreign / rate``. These rates value current holdings only; CGT keeps
using the rate recorded on each trade.

Precedence for every price and rate: manual, fresh cache, live, stale cache.
Nothing is guessed: without one of those, the value is unknown.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

YAHOO_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=1d&interval=1d"
)
COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?symbols={}&vs_currencies=aud&include_last_updated_at=true"
)
PRICE_TTL_SECONDS = 15 * 60
FX_TTL_SECONDS = 60 * 60
TIMEOUT_SECONDS = 8
MAX_REPLY_BYTES = 512 * 1024
CENTS = Decimal("0.01")
# Bounds for any price or rate, so conversions stay within Decimal precision.
SMALLEST, LARGEST = Decimal("1e-12"), Decimal("1e12")

CRYPTO_MARKET = "CRYPTO"
YAHOO_SUFFIXES = {
    "ASX": ".AX",
    "NZX": ".NZ",
    "LSE": ".L",
    "TSX": ".TO",
    "HKEX": ".HK",
}
US_MARKETS = {"US", "NYSE", "NASDAQ", "AMEX", "ARCA", "NYSEARCA", "BATS"}
# Yahoo quotes some exchanges in hundredths of the currency.
MINOR_UNITS = {"GBp": "GBP", "ZAc": "ZAR", "ILA": "ILS"}
# Anything that does not look like a ticker is never put in a URL.
TICKER = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,11}")
CURRENCY = re.compile(r"[A-Z]{3}")


class PriceError(Exception):
    """A price or rate could not be obtained or accepted."""


class _ProviderDown(PriceError):
    """The provider itself is unreachable or throttling; stop calling it."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = build_opener(_NoRedirect)


def _get_json(url):
    request = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; divvy)",
            "Accept": "application/json",
        },
    )
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_REPLY_BYTES)
    except HTTPError as exc:
        error = _ProviderDown if exc.code == 429 or exc.code >= 500 else PriceError
        raise error(f"provider returned HTTP {exc.code}") from exc
    except (URLError, HTTPException, OSError) as exc:
        raise _ProviderDown("provider is unreachable") from exc
    try:
        return json.loads(body.decode("utf-8"), parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as exc:
        raise PriceError("provider reply was not JSON") from exc


def _positive(value, label):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise PriceError(f"{label} must be a number") from exc
    if not number.is_finite() or not SMALLEST <= number <= LARGEST:
        raise PriceError(f"{label} must be a positive number in a realistic range")
    return number


def _currency(value):
    code = str(value or "").strip().upper()
    if not CURRENCY.fullmatch(code):
        raise PriceError("currency must be a three-letter code")
    return code


def yahoo_symbol(market, code):
    """Yahoo ticker for a holding, or None when the market is not known."""
    market, code = market.upper(), code.upper()
    if not TICKER.fullmatch(code):
        return None
    if market in US_MARKETS:
        return code.replace(".", "-")
    suffix = YAHOO_SUFFIXES.get(market)
    if suffix is None:
        return None
    return code if code.endswith(suffix) else code + suffix


def _provider_time(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def fetch_yahoo(symbol):
    data = _get_json(YAHOO_URL.format(quote(symbol, safe="")))
    try:
        meta = data["chart"]["result"][0]["meta"]
        raw_price = meta["regularMarketPrice"]
        raw_currency = meta["currency"]
    except (KeyError, IndexError, TypeError) as exc:
        raise PriceError("provider reply had no price") from exc
    price = _positive(raw_price, "provider price")
    if raw_currency in MINOR_UNITS:
        price, currency = price / 100, MINOR_UNITS[raw_currency]
    elif isinstance(raw_currency, str) and CURRENCY.fullmatch(raw_currency):
        currency = raw_currency
    else:
        raise PriceError("provider reply had an unknown currency")
    return price, currency, _provider_time(meta.get("regularMarketTime"))


def fetch_coingecko(symbol):
    data = _get_json(COINGECKO_URL.format(quote(symbol.lower(), safe="")))
    if not isinstance(data, dict) or len(data) != 1:
        raise PriceError("provider did not return exactly one coin")
    entry = next(iter(data.values()))
    if not isinstance(entry, dict) or "aud" not in entry:
        raise PriceError("provider reply had no AUD price")
    price = _positive(entry["aud"], "provider price")
    return price, "AUD", _provider_time(entry.get("last_updated_at"))


def _default_path(env, fallback, name):
    base = os.environ.get(env) or Path.home() / fallback
    return Path(base) / "divvy" / name


def _read_object(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise TypeError(f"{path} does not hold a JSON object")
    return data


def _write_object(path, data):
    """Atomically replace ``path`` with owner-only JSON."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=1, sort_keys=True)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


class PriceService:
    """Value holdings from manual overrides, the on-disk cache and providers."""

    def __init__(self, cache_path=None, overrides_path=None, clock=time.time):
        self.cache_path = Path(
            cache_path or _default_path("XDG_CACHE_HOME", ".cache", "prices.json")
        )
        self.overrides_path = Path(
            overrides_path
            or _default_path("XDG_CONFIG_HOME", ".config", "manual-prices.json")
        )
        self.clock = clock
        self._lock = threading.Lock()

    # -- manual overrides --------------------------------------------------

    def _overrides(self):
        # Unlike the cache, these are the user's own figures: never drop them.
        try:
            return _read_object(self.overrides_path)
        except (OSError, TypeError, ValueError) as exc:
            raise PriceError(
                f"cannot read manual overrides at {self.overrides_path}"
            ) from exc

    def _save_override(self, key, entry):
        with self._lock:
            overrides = self._overrides()
            if entry is None:
                overrides.pop(key, None)
            else:
                overrides[key] = entry
            try:
                _write_object(self.overrides_path, overrides)
            except OSError as exc:
                raise PriceError("cannot save the manual override") from exc

    def set_price(self, market, code, price, currency="AUD"):
        """Store a manual unit price; an empty price removes it."""
        market = str(market or "").strip().upper()
        code = str(code or "").strip().upper()
        if not market or not code:
            raise PriceError("market and code are required")
        entry = None
        if str(price or "").strip():
            entry = {
                "value": str(_positive(price, "price")),
                "currency": _currency(currency),
            }
        self._save_override(f"price:{market}:{code}", entry)

    def set_fx(self, currency, rate):
        """Store a manual rate (foreign per AUD); an empty rate removes it."""
        currency = _currency(currency)
        if currency == "AUD":
            raise PriceError("AUD needs no exchange rate")
        entry = None
        if str(rate or "").strip():
            entry = {"value": str(_positive(rate, "rate")), "currency": currency}
        self._save_override(f"fx:{currency}", entry)

    # -- lookup ------------------------------------------------------------

    def _lookup(self, key, ttl, fetch, run):
        """Return a quote dict with ``source``; ``fetch`` may be None."""
        manual = run["overrides"].get(key)
        if manual is not None:
            try:
                return {
                    "value": _positive(manual["value"], "manual value"),
                    "currency": _currency(manual["currency"]),
                    "as_of": None,
                    "source": "manual",
                }
            except (KeyError, TypeError) as exc:
                raise PriceError("manual override file is malformed") from exc

        cached = None
        try:
            entry = run["cache"][key]
            cached = {
                "value": _positive(entry["value"], "cached value"),
                "currency": _currency(entry["currency"]),
                "as_of": entry.get("as_of"),
            }
            age = self.clock() - float(entry["fetched_at"])
            if 0 <= age < ttl:
                return {**cached, "source": "cache"}
        except (KeyError, TypeError, ValueError, PriceError):
            pass

        error = "online lookups are off"
        if fetch is None:
            error = "no supported ticker for this market and code"
        elif run["online"]:
            provider, call = fetch
            if provider in run["down"]:
                error = run["down"][provider]
            else:
                try:
                    value, currency, as_of = call()
                except _ProviderDown as exc:
                    error = run["down"][provider] = str(exc)
                except PriceError as exc:
                    error = str(exc)
                else:
                    run["cache"][key] = {
                        "value": str(value),
                        "currency": currency,
                        "as_of": as_of,
                        "fetched_at": self.clock(),
                    }
                    run["dirty"] = True
                    return {
                        "value": value,
                        "currency": currency,
                        "as_of": as_of,
                        "source": "live",
                    }
        if cached:
            return {**cached, "source": "stale", "error": error}
        return {"value": None, "source": "missing", "error": error}

    def _price(self, market, code, run):
        fetch = None
        if market == CRYPTO_MARKET:
            if TICKER.fullmatch(code):
                fetch = ("coingecko", lambda: fetch_coingecko(code))
        else:
            symbol = yahoo_symbol(market, code)
            if symbol:
                fetch = ("yahoo", lambda: fetch_yahoo(symbol))
        return self._lookup(f"price:{market}:{code}", PRICE_TTL_SECONDS, fetch, run)

    def _fx(self, currency, run):
        if currency == "AUD":
            return {"value": Decimal(1), "source": "aud"}
        if currency not in run["fx"]:

            def call():
                rate, quoted, as_of = fetch_yahoo(f"AUD{currency}=X")
                if quoted != currency:
                    raise PriceError("provider returned the wrong currency pair")
                return rate, currency, as_of

            run["fx"][currency] = self._lookup(
                f"fx:{currency}", FX_TTL_SECONDS, ("yahoo", call), run
            )
        return run["fx"][currency]

    def _row(self, holding, run):
        market, code = holding["market"].upper(), holding["code"].upper()
        price = self._price(market, code, run)
        row = {
            "code": holding["code"],
            "market": holding["market"],
            "qty": holding["qty"],
            "price": None,
            "currency": None,
            "price_source": price["source"],
            "as_of": price.get("as_of"),
            "fx_rate": None,
            "fx_source": None,
            "value_aud": None,
            "error": price.get("error"),
        }
        if price["value"] is None:
            return row
        fx = self._fx(price["currency"], run)
        row.update(
            price=str(price["value"]),
            currency=price["currency"],
            fx_source=fx["source"],
            error=price.get("error") or fx.get("error"),
        )
        if fx["value"] is None:
            return row
        value = Decimal(holding["qty"]) * price["value"] / fx["value"]
        row["fx_rate"] = str(fx["value"])
        row["value_aud"] = str(value.quantize(CENTS, rounding=ROUND_HALF_UP))
        return row

    def value(self, holdings, online=False):
        """Value ``[{code, market, qty}]`` in AUD.

        The total covers only the rows that could be valued; ``complete`` is
        False when any row is missing.
        """
        with self._lock:
            try:
                cache = _read_object(self.cache_path)
            except (OSError, TypeError, ValueError):
                cache = {}
            run = {
                "online": online is True,
                "overrides": self._overrides(),
                "cache": cache,
                "dirty": False,
                "down": {},
                "fx": {},
            }
            rows = [self._row(holding, run) for holding in holdings]
            warning = None
            if run["dirty"]:
                try:
                    _write_object(self.cache_path, run["cache"])
                except OSError:
                    warning = "Prices could not be cached on this machine."
        values = [Decimal(r["value_aud"]) for r in rows if r["value_aud"] is not None]
        return {
            "online": run["online"],
            "rows": rows,
            "total_aud": str(sum(values, Decimal("0.00"))),
            "complete": len(values) == len(rows),
            "warning": warning,
        }
