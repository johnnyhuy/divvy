"""Allocation, contribution, sold holdings and cost versus value (issue #11).

Every expected figure is worked out by hand in the comments, not read back
from the engine. Synthetic trades only.
"""
import json
import threading
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from divvy_ui.csv_import import CsvImportError, load_trades_from_csv_text
from divvy_ui.portfolio import load_holding_details
from divvy_ui.report import build_report
from divvy_ui.server import make_server

HEADER = (
    "code,market,name,date,type,qty,price,currency,"
    "brokerage,brokerage_currency,fx_rate\n"
)
DETAILS_HEADER = "market,code,sector,country,group,price_aud\n"

# AAA: 10 @ 100 = 1000, then 10 @ 200 = 2000. Sell 15 @ 250 (FIFO):
#   parcel 1: 10 units, cost 1000, proceeds 2500, gain 1500
#   parcel 2:  5 units, cost 1000, proceeds 1250, gain  250
#   5 units left at cost 1000.
# BBB: 4 @ 50 = 200, all sold @ 25 = 100, gain -100.
# CCC: 3 @ USD 10 at 0.5 USD per AUD = 60 AUD, unsold.
# DDD: 5 units at zero cost, unsold.
# EEE: bought in FY2026, sold on the first day of FY2027 for a 400 gain.
TRADES = HEADER + (
    "AAA,ASX,SYNTHETIC A,2024-01-01,Buy,10,100,AUD,0,AUD,1\n"
    "BBB,ASX,SYNTHETIC B,2025-07-01,Buy,4,50,AUD,0,AUD,1\n"
    "EEE,ASX,SYNTHETIC E,2025-07-01,Buy,1,100,AUD,0,AUD,1\n"
    "CCC,NYSE,SYNTHETIC C,2025-08-01,Buy,3,10,USD,0,AUD,0.5\n"
    "DDD,ASX,SYNTHETIC D,2025-08-01,Buy,5,0,AUD,0,AUD,1\n"
    "AAA,ASX,SYNTHETIC A,2025-09-01,Buy,10,200,AUD,0,AUD,1\n"
    "BBB,ASX,SYNTHETIC B,2025-10-01,Sell,-4,25,AUD,0,AUD,1\n"
    "AAA,ASX,SYNTHETIC A,2026-02-01,Sell,-15,250,AUD,0,AUD,1\n"
    "EEE,ASX,SYNTHETIC E,2026-07-01,Sell,-1,500,AUD,0,AUD,1\n"
)
DETAILS = DETAILS_HEADER + (
    "ASX,AAA,Tech,Australia,Core,300\n"
    "ASX,BBB,Tech,Australia,Trading,\n"
    "NYSE,CCC,Health,United States,Core,10\n"
    "ASX,DDD,,,,0\n"
    "ASX,ZZZ,Tech,Australia,Core,1\n"
)


def report(details=DETAILS, fy=2026, trades=TRADES):
    loaded = None if details is None else load_holding_details(details)
    return build_report(load_trades_from_csv_text(trades), fy, details=loaded)


def dec(value):
    return None if value is None else Decimal(value)


def table(rows, *fields):
    return {row["name"]: tuple(dec(row[f]) for f in fields) for row in rows}


def expected(rows):
    return {
        name: tuple(None if v is None else Decimal(v) for v in values)
        for name, values in rows.items()
    }


ALLOCATION_FIELDS = ("cost_base", "cost_percent", "market_value", "value_percent")
# Open: AAA 1000/1500, CCC 60/30, DDD 0/0. Totals: cost 1060, value 1530.
ALLOCATION = {
    "market": {
        "ASX": ("1000", "94.34", "1500", "98.04"),
        "NYSE": ("60", "5.66", "30", "1.96"),
    },
    "sector": {
        "Tech": ("1000", "94.34", "1500", "98.04"),
        "Health": ("60", "5.66", "30", "1.96"),
        "Unclassified": ("0", "0", "0", "0"),
    },
    "country": {
        "Australia": ("1000", "94.34", "1500", "98.04"),
        "United States": ("60", "5.66", "30", "1.96"),
        "Unclassified": ("0", "0", "0", "0"),
    },
    "group": {
        "Core": ("1060", "100", "1530", "100"),
        "Unclassified": ("0", "0", "0", "0"),
    },
}

CONTRIBUTION_FIELDS = ("realised", "realised_share", "unrealised", "unrealised_share")
# Share = signed amount / sum of absolute amounts in that column.
CONTRIBUTION = {
    "holding": {
        "AAA.ASX": ("1750", "94.59", "500", "94.34"),
        "BBB.ASX": ("-100", "-5.41", "0", "0"),
        "CCC.NYSE": ("0", "0", "-30", "-5.66"),
        "DDD.ASX": ("0", "0", "0", "0"),
    },
    "market": {
        "ASX": ("1650", "100", "500", "94.34"),
        "NYSE": ("0", "0", "-30", "-5.66"),
    },
    "sector": {
        "Tech": ("1650", "100", "500", "94.34"),
        "Health": ("0", "0", "-30", "-5.66"),
        "Unclassified": ("0", "0", "0", "0"),
    },
    "country": {
        "Australia": ("1650", "100", "500", "94.34"),
        "United States": ("0", "0", "-30", "-5.66"),
        "Unclassified": ("0", "0", "0", "0"),
    },
    "group": {
        "Core": ("1750", "94.59", "470", "100"),
        "Trading": ("-100", "-5.41", "0", "0"),
        "Unclassified": ("0", "0", "0", "0"),
    },
}


@pytest.mark.parametrize("dimension", ["market", "sector", "country", "group"])
def test_allocation(dimension):
    rows = report()["portfolio"]["allocation"][dimension]
    assert table(rows, *ALLOCATION_FIELDS) == expected(ALLOCATION[dimension])


@pytest.mark.parametrize(
    "dimension", ["holding", "market", "sector", "country", "group"]
)
def test_contribution(dimension):
    rows = report()["portfolio"]["contribution"][dimension]
    assert table(rows, *CONTRIBUTION_FIELDS) == expected(CONTRIBUTION[dimension])


def test_cost_versus_value_including_zero_cost_and_zero_price():
    result = report()["portfolio"]
    fields = ("qty", "cost_base", "market_value", "unrealised", "unrealised_percent")
    assert table(result["cost_vs_value"]["rows"], *fields) == expected(
        {
            "AAA.ASX": ("5", "1000", "1500", "500", "50"),
            "CCC.NYSE": ("3", "60", "30", "-30", "-50"),
            "DDD.ASX": ("5", "0", "0", "0", None),
        }
    )
    totals = result["cost_vs_value"]["totals"]
    assert dec(totals["cost_base"]) == 1060
    assert dec(totals["market_value"]) == 1530
    assert dec(totals["unrealised"]) == 470
    assert dec(totals["unrealised_percent"]) == Decimal("44.34")
    assert result["missing_prices"] == []
    assert result["unmatched_details"] == ["ZZZ.ASX"]


def test_partial_and_full_sales_stop_at_financial_year_end():
    result = report()
    sold = result["portfolio"]["sold"]
    fields = ("qty_sold", "cost_base", "proceeds", "gain", "qty_remaining")
    assert table(sold["rows"], *fields) == expected(
        {
            "AAA.ASX": ("15", "2000", "3750", "1750", "5"),
            "BBB.ASX": ("4", "200", "100", "-100", "0"),
        }
    )
    assert [row["status"] for row in sold["rows"]] == [
        "Partially sold",
        "Fully sold",
    ]
    totals = sold["totals"]
    assert (dec(totals["cost_base"]), dec(totals["proceeds"])) == (2200, 3850)
    assert dec(totals["gain"]) == 1650
    assert dec(result["eofy"]["label_18h"]) == 1750

    next_year = report(fy=2027)["portfolio"]["sold"]["rows"]
    assert table(next_year, *fields) == expected(
        {"EEE.ASX": ("1", "100", "500", "400", "0")}
    )


def test_year_without_sales_has_zero_contribution_and_no_share():
    result = report(fy=2025)["portfolio"]
    assert result["sold"]["rows"] == []
    assert dec(result["sold"]["totals"]["gain"]) == 0
    for row in result["contribution"]["holding"]:
        assert dec(row["realised"]) == 0
        assert row["realised_share"] is None


def test_missing_prices_are_never_invented():
    result = report(DETAILS_HEADER + "ASX,AAA,Tech,Australia,Core,300\n")
    portfolio = result["portfolio"]
    assert portfolio["missing_prices"] == ["DDD.ASX", "CCC.NYSE"]
    rows = {r["name"]: r for r in portfolio["cost_vs_value"]["rows"]}
    assert dec(rows["AAA.ASX"]["market_value"]) == 1500
    assert rows["CCC.NYSE"]["market_value"] is None
    assert rows["CCC.NYSE"]["unrealised"] is None
    totals = portfolio["cost_vs_value"]["totals"]
    assert dec(totals["cost_base"]) == 1060
    assert totals["market_value"] is None
    assert totals["unrealised"] is None
    for row in portfolio["allocation"]["sector"]:
        assert row["market_value"] is None
        assert row["value_percent"] is None
    for row in portfolio["contribution"]["holding"]:
        assert row["unrealised_share"] is None


def test_without_details_cost_and_sales_still_report():
    portfolio = report(None)["portfolio"]
    assert table(portfolio["allocation"]["sector"], "cost_base") == expected(
        {"Unclassified": ("1060",)}
    )
    assert portfolio["missing_prices"] == ["AAA.ASX", "DDD.ASX", "CCC.NYSE"]
    assert len(portfolio["sold"]["rows"]) == 2


def test_each_parcel_gain_rounds_before_aggregation():
    # Two parcels each gain 0.005, which rounds to 0.01 each: 0.02, not 0.01.
    trades = HEADER + (
        "AAA,ASX,SYNTHETIC,2025-07-01,Buy,1,1,AUD,0,AUD,1\n"
        "AAA,ASX,SYNTHETIC,2025-07-02,Buy,1,1,AUD,0,AUD,1\n"
        "AAA,ASX,SYNTHETIC,2025-08-01,Sell,-2,1.005,AUD,0,AUD,1\n"
    )
    portfolio = report(None, trades=trades)["portfolio"]
    assert dec(portfolio["sold"]["rows"][0]["gain"]) == Decimal("0.02")
    assert dec(portfolio["contribution"]["holding"][0]["realised"]) == Decimal("0.02")
    assert portfolio["cost_vs_value"]["rows"] == []


def test_details_do_not_change_tax_figures():
    assert report()["eofy"] == report(None)["eofy"]


def test_engine_warning_blocks_portfolio():
    trades = HEADER + "AAA,ASX,SYNTHETIC,2025-07-01,Split,2,,AUD,0,AUD,1\n"
    portfolio = report(None, trades=trades)["portfolio"]
    assert portfolio["warnings"]
    assert "allocation" not in portfolio


@pytest.mark.parametrize(
    "text,field",
    [
        ("market,code,price\nASX,AAA,1\n", "header"),
        ("code,sector\nAAA,Tech\n", "header"),
        (DETAILS_HEADER + "ASX,AAA,,,,-1\n", "price_aud"),
        (DETAILS_HEADER + "ASX,AAA,,,,NaN\n", "price_aud"),
        (DETAILS_HEADER + "ASX,AAA,,,,1E+40\n", "price_aud"),
        (DETAILS_HEADER + "ASX,AAA,,,,$5\n", "price_aud"),
        (DETAILS_HEADER + "ASX,,,,,1\n", "code"),
        (DETAILS_HEADER + "ASX,AAA,,,,1\nASX,AAA,,,,2\n", "code"),
        (DETAILS_HEADER + "ASX,AAA,,,,1,extra\n", "file"),
        ("", "file"),
    ],
)
def test_invalid_details_are_rejected(text, field):
    with pytest.raises(CsvImportError) as caught:
        load_holding_details(text)
    assert caught.value.errors[0]["field"] == field


@pytest.fixture
def base_url():
    with make_server("127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()
        thread.join(timeout=5)


def post(base, payload):
    request = Request(
        base + "/api/report",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def test_http_report_path_matches_hand_calculations(base_url):
    status, body = post(
        base_url, {"csv": TRADES, "fy": 2026, "details_csv": DETAILS}
    )
    assert status == 200
    portfolio = body["portfolio"]
    for dimension, rows in ALLOCATION.items():
        actual = table(portfolio["allocation"][dimension], *ALLOCATION_FIELDS)
        assert actual == expected(rows)
    for dimension, rows in CONTRIBUTION.items():
        actual = table(portfolio["contribution"][dimension], *CONTRIBUTION_FIELDS)
        assert actual == expected(rows)
    assert dec(portfolio["sold"]["totals"]["gain"]) == 1650
    assert dec(portfolio["cost_vs_value"]["totals"]["market_value"]) == 1530

    status, body = post(
        base_url, {"csv": TRADES, "details_csv": "market,code,price\n"}
    )
    assert status == 400
    assert body["error"].startswith("Holding details")


def test_demo_endpoint_values(base_url):
    # Synthetic demo remainders: SYNA 60 @ 15, SYNB 30 @ 16, SYNC 6 @ 100,
    # SYND 0.5 @ 70000 = 900 + 480 + 600 + 35000 = 36980.
    # Costs: 606 + 606 + 6 units of USD 505 / 0.65 spread over 10 + 40002.
    with urlopen(base_url + "/api/demo", timeout=5) as response:
        portfolio = json.load(response)["portfolio"]
    totals = portfolio["cost_vs_value"]["totals"]
    assert dec(totals["market_value"]) == 36980
    assert totals["cost_base_display"] == "$41,680.15"
    assert totals["unrealised_display"] == "$-4,700.15"
    # Sold: 146.00 (SYNA) - 54.00 (SYNB) + 112.31 (SYNC) = 204.31.
    assert dec(portfolio["sold"]["totals"]["gain"]) == Decimal("204.31")


def test_fy2026_fixture_totals_are_unchanged():
    fixture = json.loads(
        (Path(__file__).parent / "fy2026_totals.json").read_text()
    )
    # SYNA long gain 3579.51, SYNB short gain 6420.49, SYNC loss 2000.00.
    trades = HEADER + (
        "SYNA,ASX,SYNTHETIC,2024-01-01,Buy,1,100,AUD,0,AUD,1\n"
        "SYNB,ASX,SYNTHETIC,2025-08-01,Buy,1,100,AUD,0,AUD,1\n"
        "SYNC,ASX,SYNTHETIC,2025-09-01,Buy,1,4000,AUD,0,AUD,1\n"
        "SYNB,ASX,SYNTHETIC,2026-01-15,Sell,1,6520.49,AUD,0,AUD,1\n"
        "SYNA,ASX,SYNTHETIC,2026-02-15,Sell,1,3679.51,AUD,0,AUD,1\n"
        "SYNC,ASX,SYNTHETIC,2026-03-15,Sell,1,2000.00,AUD,0,AUD,1\n"
    )
    result = report(None, trades=trades)
    assert dec(result["eofy"]["label_18h"]) == Decimal(fixture["total_gains_18H"])
    assert dec(result["eofy"]["label_18a"]) == Decimal(
        fixture["net_capital_gain_18A"]
    )
    assert dec(result["eofy"]["losses"]) == Decimal("2000.00")
    assert dec(result["portfolio"]["sold"]["totals"]["gain"]) == Decimal("8000.00")
