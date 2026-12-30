import csv
import json
from pathlib import Path

import pytest

from cgt_export import main

HEADER = (
    "market,code,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
)
TRADES = """ASX,LONG,2023-01-01,Buy,1,1000,AUD,0,AUD,1
ASX,SHORT,2025-12-01,Buy,1,1000,AUD,0,AUD,1
ASX,LOSS,2025-12-01,Buy,1,3000,AUD,0,AUD,1
ASX,SHORT,2026-01-15,Sell,1,7420.49,AUD,0,AUD,1
ASX,LONG,2026-02-15,Sell,1,4579.51,AUD,0,AUD,1
ASX,LOSS,2026-03-15,Sell,1,1000,AUD,0,AUD,1
"""
OPEN = """ASX,=A,2023-01-01,Buy,2,10,AUD,0,AUD,1
ASX,=A,2025-12-01,Buy,2,20,AUD,0,AUD,1
 @M,B,2025-12-01,Buy,1,10,AUD,0,AUD,1
ASX,C,2026-07-01,Buy,1,10,AUD,0,AUD,1
"""


def export(folder, trades, options, suffix="csv"):
    src = folder / "input.csv"
    src.write_text(HEADER + trades)
    dest = folder / f"report.{suffix}"
    main([str(src), str(dest), *options])
    if suffix == "pdf":
        assert dest.read_bytes().startswith(b"%PDF")
        return
    with dest.open(newline="") as stream:
        data = list(csv.DictReader(stream))
    return [r for r in data if r["Code"]], {
        r["Measure"]: r["AUD"] for r in data if r["Measure"]
    }


def scenario(folder, quotes, mode="sell-selected"):
    prices = folder / "prices.csv"
    prices.write_text("market,code,price_aud,method,qty\n" + quotes)
    return ["--as-of", "2026-06-30", "--prices", str(prices), "--mode", mode]


def test_realised(tmp_path):
    options = ["--fy", "2026"]
    detail, totals = export(tmp_path, TRADES, options)
    fixture = json.loads(Path(__file__).with_name("fy2026_totals.json").read_text())
    assert totals["18H gross gains"] == fixture["total_gains_18H"]
    assert totals["18A net gain"] == fixture["net_capital_gain_18A"]
    assert totals["Losses"] == fixture["losses"]
    assert detail[-1]["Gain AUD"] == "-2000.00"
    export(tmp_path, TRADES, options, "pdf")


@pytest.mark.parametrize(
    "method,parcel,gain",
    [
        ("fifo", "1", "5.01"),
        ("lifo", "2", "-5.00"),
        ("min_cgt", "2", "-5.00"),
        ("max_discount", "1", "5.01"),
    ],
)
def test_selected(tmp_path, method, parcel, gain):
    options = scenario(tmp_path, f"ASX,=A,15.005,{method},1\n")
    detail, _ = export(tmp_path, OPEN, options)
    (row,) = detail
    assert (row["Code"], row["Parcel"], row["Gain AUD"]) == ("'=A", parcel, gain)
    export(tmp_path, OPEN, options, "pdf")


def test_all(tmp_path):
    options = scenario(tmp_path, "ASX,=A,20.0025,lifo,\n @M,B,10,fifo,\n", "sell-all")
    detail, totals = export(tmp_path, OPEN, options)
    assert [r["Method"] for r in detail] == ["lifo", "lifo", "fifo"]
    assert detail[-1]["Market"] == "' @M"
    assert totals["18H gross gains"] == "20.02"
    export(tmp_path, OPEN, options, "pdf")


@pytest.mark.parametrize(
    "quote,mode",
    [
        ("ASX,=A,5,,", "sell-all"),
        ("ASX,=A,NaN,,1", "sell-selected"),
        ("ASX,=A,5,,5", "sell-selected"),
        ("ASX,=A,5,,1\nASX,=A,5,,1", "sell-selected"),
    ],
)
def test_reject_invalid(tmp_path, quote, mode):
    with pytest.raises(SystemExit):
        export(tmp_path, OPEN, scenario(tmp_path, quote, mode))
    assert not (tmp_path / "report.csv").exists()
