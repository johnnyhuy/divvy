"""Price and FX cache (issue #18). Synthetic holdings, mocked transport.

The provider mock replaces only the urllib opener, so URL building, headers,
parsing, caching and the local HTTP server are the real application code.
"""

import io
import json
import threading
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

import pytest

from divvy_ui import prices
from divvy_ui.server import make_server

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
GECKO = "https://api.coingecko.com/api/v3/simple/price?"


class Provider:
    """Fake Yahoo/CoinGecko transport that records every outbound request."""

    def __init__(self):
        self.requests = []
        self.offline = False
        self.yahoo = {
            "SYNA.AX": ("12.50", "AUD"),
            "SYNC": ("100", "USD"),
            "SYNL.L": ("125", "GBp"),
            "AUDUSD=X": ("0.65", "USD"),
            "AUDGBP=X": ("0.50", "GBP"),
        }
        self.gecko = {"synd": "90000.10"}
        self.raw = {}
        self.status = {}

    def open(self, request, timeout=None):
        self.requests.append(request)
        assert timeout, "provider calls must have a timeout"
        if self.offline:
            raise URLError("network is unreachable")
        url = request.full_url
        if url.startswith(YAHOO):
            symbol = unquote(urlsplit(url).path.rsplit("/", 1)[1])
            if symbol in self.status:
                raise HTTPError(url, self.status[symbol], "no", None, None)
            if symbol in self.raw:
                return io.BytesIO(self.raw[symbol].encode())
            if symbol not in self.yahoo:
                raise HTTPError(url, 404, "Not Found", None, None)
            price, currency = self.yahoo[symbol]
            body = (
                f'{{"chart":{{"result":[{{"meta":{{"currency":"{currency}",'
                f'"regularMarketPrice":{price},'
                f'"regularMarketTime":1798500000}}}}]}}}}'
            )
            return io.BytesIO(body.encode())
        assert url.startswith(GECKO), url
        symbol = url.split("symbols=")[1].split("&")[0]
        if symbol not in self.gecko:
            return io.BytesIO(b"{}")
        body = (
            f'{{"{symbol}":{{"aud":{self.gecko[symbol]},'
            f'"last_updated_at":1798500000}}}}'
        )
        return io.BytesIO(body.encode())

    @property
    def urls(self):
        return [request.full_url for request in self.requests]


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def provider(monkeypatch):
    fake = Provider()
    monkeypatch.setattr(prices, "_OPENER", fake)
    return fake


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_service(tmp_path, clock):
    def build():
        return prices.PriceService(
            cache_path=tmp_path / "cache" / "prices.json",
            overrides_path=tmp_path / "config" / "manual.json",
            clock=clock,
        )

    return build


def holding(code, market="ASX", qty="10"):
    return {"code": code, "market": market, "qty": qty}


def only(result):
    assert len(result["rows"]) == 1
    return result["rows"][0]


# -- FX direction and conversion ------------------------------------------


def test_usd_value_divides_by_usd_per_aud(provider, make_service):
    result = make_service().value([holding("SYNC", "NASDAQ")], online=True)
    row = only(result)
    assert row["fx_rate"] == "0.65"
    # 10 * USD 100 / 0.65, not * 0.65
    assert row["value_aud"] == "1538.46"
    assert result["total_aud"] == "1538.46"
    assert result["complete"] is True
    assert f"{YAHOO}AUDUSD%3DX?range=1d&interval=1d" in provider.urls


def test_value_rounds_half_up_to_cents(provider, make_service):
    provider.yahoo["SYNA.AX"] = ("0.0125", "AUD")
    row = only(make_service().value([holding("SYNA", qty="2")], online=True))
    assert row["value_aud"] == "0.03"


def test_aud_quote_needs_no_fx_request(provider, make_service):
    row = only(make_service().value([holding("SYNA")], online=True))
    assert (row["value_aud"], row["fx_rate"], row["fx_source"]) == (
        "125.00",
        "1",
        "aud",
    )
    assert provider.urls == [f"{YAHOO}SYNA.AX?range=1d&interval=1d"]


def test_london_pence_are_converted_to_pounds(provider, make_service):
    row = only(make_service().value([holding("SYNL", "LSE", "100")], online=True))
    assert (row["price"], row["currency"]) == ("1.25", "GBP")
    assert row["value_aud"] == "250.00"


def test_crypto_is_priced_in_aud(provider, make_service):
    row = only(make_service().value([holding("SYND", "CRYPTO", "0.5")], online=True))
    assert row["value_aud"] == "45000.05"
    assert provider.urls == [
        f"{GECKO}symbols=synd&vs_currencies=aud&include_last_updated_at=true"
    ]


# -- manual override precedence -------------------------------------------


def test_manual_price_beats_cache_and_live_and_sends_nothing(provider, make_service):
    service = make_service()
    service.value([holding("SYNA")], online=True)
    service.set_price("ASX", "SYNA", "20", "AUD")
    provider.requests.clear()

    row = only(make_service().value([holding("SYNA")], online=True))

    assert (row["price_source"], row["value_aud"]) == ("manual", "200.00")
    assert provider.requests == []


def test_manual_fx_beats_live(provider, make_service):
    service = make_service()
    service.set_fx("USD", "0.50")
    row = only(service.value([holding("SYNC", "NASDAQ")], online=True))
    assert (row["fx_source"], row["value_aud"]) == ("manual", "2000.00")
    assert not any("AUDUSD" in url for url in provider.urls)


def test_clearing_an_override_restores_the_feed(provider, make_service):
    service = make_service()
    service.set_price("ASX", "SYNA", "20", "AUD")
    service.set_price("ASX", "SYNA", "", "AUD")
    row = only(service.value([holding("SYNA")], online=True))
    assert (row["price_source"], row["value_aud"]) == ("live", "125.00")


@pytest.mark.parametrize("bad", ["0", "-1", "NaN", "Infinity", "abc"])
def test_invalid_overrides_are_rejected(make_service, bad):
    with pytest.raises(prices.PriceError):
        make_service().set_price("ASX", "SYNA", bad, "AUD")
    with pytest.raises(prices.PriceError):
        make_service().set_fx("USD", bad)


def test_corrupt_override_file_is_reported_not_ignored(
    provider, make_service, tmp_path
):
    path = tmp_path / "config" / "manual.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    with pytest.raises(prices.PriceError, match="manual"):
        make_service().value([holding("SYNA")], online=True)


@pytest.mark.parametrize("huge", ["1e999999", "1e20", "1e-20"])
def test_absurd_magnitudes_are_refused(provider, make_service, huge):
    with pytest.raises(prices.PriceError):
        make_service().set_price("ASX", "SYNA", huge, "AUD")
    provider.yahoo["SYNA.AX"] = (huge, "AUD")
    row = only(make_service().value([holding("SYNA")], online=True))
    assert (row["price_source"], row["value_aud"]) == ("missing", None)


# -- cache persistence and expiry -----------------------------------------


def test_cache_persists_across_instances(provider, make_service):
    make_service().value([holding("SYNC", "NASDAQ")], online=True)
    provider.requests.clear()

    row = only(make_service().value([holding("SYNC", "NASDAQ")], online=True))

    assert (row["price_source"], row["fx_source"]) == ("cache", "cache")
    assert row["value_aud"] == "1538.46"
    assert provider.requests == []


def test_price_and_fx_expire_on_their_own_ttls(provider, make_service, clock):
    service = make_service()
    service.value([holding("SYNC", "NASDAQ")], online=True)

    clock.now += prices.PRICE_TTL_SECONDS - 1
    assert only(service.value([holding("SYNC", "NASDAQ")], online=True))[
        "price_source"
    ] == "cache"

    provider.yahoo["SYNC"] = ("130", "USD")
    clock.now += 1
    row = only(service.value([holding("SYNC", "NASDAQ")], online=True))
    assert (row["price_source"], row["fx_source"]) == ("live", "cache")
    assert row["value_aud"] == "2000.00"

    clock.now += prices.FX_TTL_SECONDS
    row = only(service.value([holding("SYNC", "NASDAQ")], online=True))
    assert row["fx_source"] == "live"


def test_cache_holds_no_quantities_and_is_owner_only(
    provider, make_service, tmp_path
):
    make_service().value([holding("SYNA", qty="4321")], online=True)
    path = tmp_path / "cache" / "prices.json"
    assert "4321" not in path.read_text()
    assert path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "content",
    ["{broken", "[]", '{"price:ASX:SYNA": {"value": "-5", "fetched_at": 1}}'],
)
def test_bad_cache_content_is_ignored(provider, make_service, tmp_path, content):
    path = tmp_path / "cache" / "prices.json"
    path.parent.mkdir(parents=True)
    path.write_text(content)
    row = only(make_service().value([holding("SYNA")], online=True))
    assert (row["price_source"], row["value_aud"]) == ("live", "125.00")


# -- offline and provider failures ----------------------------------------


def test_offline_uses_expired_cache_and_says_stale(provider, make_service, clock):
    service = make_service()
    service.value([holding("SYNC", "NASDAQ")], online=True)
    clock.now += prices.FX_TTL_SECONDS * 10
    provider.offline = True

    row = only(service.value([holding("SYNC", "NASDAQ")], online=True))

    assert (row["price_source"], row["fx_source"]) == ("stale", "stale")
    assert row["value_aud"] == "1538.46"
    assert row["error"]


def test_offline_without_cache_never_invents_a_value(provider, make_service):
    provider.offline = True
    result = make_service().value(
        [holding("SYNA"), holding("SYNB")], online=True
    )
    assert [row["value_aud"] for row in result["rows"]] == [None, None]
    assert [row["price_source"] for row in result["rows"]] == ["missing", "missing"]
    assert result["complete"] is False
    assert result["total_aud"] == "0.00"
    # one failed connection is enough; do not wait out a timeout per holding
    assert len(provider.requests) == 1


def test_missing_fx_leaves_value_unknown(provider, make_service):
    del provider.yahoo["AUDUSD=X"]
    row = only(make_service().value([holding("SYNC", "NASDAQ")], online=True))
    assert (row["price"], row["fx_source"], row["value_aud"]) == (
        "100",
        "missing",
        None,
    )


def test_one_unknown_ticker_does_not_block_others(provider, make_service):
    result = make_service().value(
        [holding("SYNX"), holding("SYNA")], online=True
    )
    assert [row["value_aud"] for row in result["rows"]] == [None, "125.00"]
    assert result["complete"] is False
    assert result["total_aud"] == "125.00"


def test_rate_limit_stops_further_calls_to_that_provider(provider, make_service):
    provider.status["SYNA.AX"] = 429
    make_service().value([holding("SYNA"), holding("SYNB")], online=True)
    assert len(provider.requests) == 1


@pytest.mark.parametrize(
    "body",
    [
        "<html>blocked</html>",
        "{}",
        '{"chart":{"result":null,"error":{}}}',
        '{"chart":{"result":[{"meta":{"currency":"AUD"}}]}}',
        '{"chart":{"result":[{"meta":{"currency":"AUD","regularMarketPrice":0}}]}}',
        '{"chart":{"result":[{"meta":{"currency":"AUD","regularMarketPrice":NaN}}]}}',
        '{"chart":{"result":[{"meta":{"currency":"aud","regularMarketPrice":1}}]}}',
    ],
)
def test_malformed_provider_replies_are_refused(provider, make_service, body):
    provider.raw["SYNA.AX"] = body
    row = only(make_service().value([holding("SYNA")], online=True))
    assert (row["price_source"], row["value_aud"]) == ("missing", None)


# -- outbound privacy ------------------------------------------------------


def test_offline_mode_sends_nothing(provider, make_service):
    result = make_service().value([holding("SYNA")], online=False)
    assert only(result)["price_source"] == "missing"
    assert provider.requests == []


def test_only_tickers_and_currency_pairs_leave_the_machine(provider, make_service):
    make_service().value(
        [
            {**holding("SYNC", "NASDAQ", "4321"), "name": "PRIVATE NAME"},
            holding("SYND", "CRYPTO", "8765"),
        ],
        online=True,
    )
    assert provider.urls == [
        f"{YAHOO}SYNC?range=1d&interval=1d",
        f"{YAHOO}AUDUSD%3DX?range=1d&interval=1d",
        f"{GECKO}symbols=synd&vs_currencies=aud&include_last_updated_at=true",
    ]
    for request in provider.requests:
        assert request.get_method() == "GET"
        assert request.data is None
        assert {key.lower() for key, _ in request.header_items()} == {
            "user-agent",
            "accept",
        }


@pytest.mark.parametrize(
    "code, market",
    [
        ("jane@example.com", "ASX"),
        ("MY SAVINGS 12345", "ASX"),
        ("../../x", "NASDAQ"),
        ("SYNA", "PRIVATE-FUND"),
        ("A" * 40, "ASX"),
    ],
)
def test_text_that_is_not_a_ticker_is_never_sent(
    provider, make_service, code, market
):
    row = only(make_service().value([holding(code, market)], online=True))
    assert row["price_source"] == "missing"
    assert provider.requests == []


def test_redirects_are_refused():
    handler = prices._NoRedirect()
    assert handler.redirect_request(None, None, 302, "", {}, "https://x.test") is None


@pytest.mark.parametrize(
    "market, code, symbol",
    [
        ("ASX", "SYNA", "SYNA.AX"),
        ("ASX", "SYNA.AX", "SYNA.AX"),
        ("NYSE", "SYN.B", "SYN-B"),
        ("US", "SYNC", "SYNC"),
        ("LSE", "SYNL", "SYNL.L"),
        ("NZX", "SYNZ", "SYNZ.NZ"),
    ],
)
def test_yahoo_symbols(market, code, symbol):
    assert prices.yahoo_symbol(market, code) == symbol


# -- the local server ------------------------------------------------------


@pytest.fixture
def server(provider, make_service):
    httpd = make_server("127.0.0.1", 0, price_service=make_service())
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def post(base, path, payload, headers=None):
    request = Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers=headers or {"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def test_server_is_offline_unless_asked(provider, server):
    for payload in ({}, {"online": "true"}, {"online": 1}):
        status, body = post(
            server, "/api/prices", {"holdings": [holding("SYNA")], **payload}
        )
        assert (status, body["online"]) == (200, False)
    assert provider.requests == []


def test_server_values_and_overrides_end_to_end(provider, server):
    holdings = {"holdings": [holding("SYNC", "NASDAQ")], "online": True}
    status, body = post(server, "/api/prices", holdings)
    assert (status, body["total_aud_display"]) == (200, "$1,538.46")

    status, _ = post(
        server,
        "/api/prices/override",
        {"kind": "fx", "currency": "USD", "rate": "0.8"},
    )
    assert status == 200
    status, _ = post(
        server,
        "/api/prices/override",
        {
            "kind": "price",
            "market": "NASDAQ",
            "code": "SYNC",
            "price": "80",
            "currency": "USD",
        },
    )
    assert status == 200

    status, body = post(server, "/api/prices", holdings)
    assert body["total_aud"] == "1000.00"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"holdings": "SYNA"},
        {"holdings": [{"code": "SYNA"}]},
        {"holdings": [{"code": "SYNA", "market": "ASX", "qty": "-1"}]},
        {"holdings": [holding("SYNA")] * 501},
    ],
)
def test_server_rejects_bad_price_requests(provider, server, payload):
    status, body = post(server, "/api/prices", payload)
    assert (status, body["ok"]) == (400, False)


@pytest.mark.parametrize("path", ["/api/prices", "/api/prices/override"])
def test_server_refuses_cross_site_posts(provider, server, path):
    payload = {"holdings": [holding("SYNA")], "online": True}
    status, _ = post(server, path, payload, {"Content-Type": "text/plain"})
    assert status == 415
    status, _ = post(
        server,
        path,
        payload,
        {"Content-Type": "application/json", "Host": "rebound.example"},
    )
    assert status == 403
    assert provider.requests == []


def test_default_paths_are_outside_the_repository(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "f"))
    service = prices.PriceService()
    assert service.cache_path == tmp_path / "c" / "divvy" / "prices.json"
    assert service.overrides_path == tmp_path / "f" / "divvy" / "manual-prices.json"


def test_fx_rate_is_decimal_exact(provider, make_service):
    provider.yahoo["AUDUSD=X"] = ("0.6502", "USD")
    row = only(make_service().value([holding("SYNC", "NASDAQ")], online=True))
    assert Decimal(row["fx_rate"]) == Decimal("0.6502")
    assert row["value_aud"] == "1537.99"
