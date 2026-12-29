"""Synthetic AUD-base Flex exports only."""

import csv
from decimal import Decimal

import pytest

from cgt import load_trades
from divvy_ui.ibkr import run

CSV = """TradeID,TradeDate,Symbol,ListingExchange,Buy/Sell,Quantity,TradePrice,Currency,IBCommission,IBCommissionCurrency,FXRateToBase
T1,20250701,SYN,NASDAQ,BUY,2,10,USD,-1.25,USD,1.6
TransactionID,Date/Time,Type,Amount,Currency,FXRateToBase
C1,20250702;120000,Dividends,3.50,EUR,1.8
"""
XML = """<FlexQueryResponse><FlexStatements><FlexStatement>
<Trades><Trade tradeID="T1" tradeDate="2025-07-01" symbol="SYN" listingExchange="NASDAQ"
buySell="BUY" quantity="2.0" tradePrice="10" currency="USD" ibCommission="-1.25"
ibCommissionCurrency="USD" fxRateToBase="1.60"/></Trades>
<CashTransactions><CashTransaction transactionID="C1" dateTime="20250702;120000"
type="Dividends" amount="3.5" currency="EUR" fxRateToBase="1.8"/></CashTransactions>
</FlexStatement></FlexStatements></FlexQueryResponse>"""


def test_round_trip(tmp_path):
    source = tmp_path / "flex.csv"
    dest = tmp_path / "ledger.csv"
    cash = tmp_path / "ledger.cash.csv"
    source.write_text(CSV)
    run("preview", dest, source)
    assert list(tmp_path.iterdir()) == [source]
    run("commit", dest, source)
    (trade,) = load_trades(str(dest))
    assert trade["fx"] == Decimal("0.625")
    assert trade["brokerage"] == Decimal("1.25")
    assert next(iter(csv.DictReader(cash.read_text().splitlines())))["amount"] == "3.50"
    before = dest.read_bytes(), cash.read_bytes()
    xml = tmp_path / "flex.xml"
    xml.write_text(XML)
    run("commit", dest, xml)
    assert before == (dest.read_bytes(), cash.read_bytes())
    cash.write_bytes(before[1] + b"edit")
    with pytest.raises(ValueError, match="changed"):
        run("undo", dest)
    assert dest.read_bytes() == before[0]
    cash.write_bytes(before[1])
    run("undo", dest)
    assert not dest.exists() and not cash.exists()


@pytest.mark.parametrize(
    "old,new,error",
    [
        ("1.6", "", "FX"),
        ("1.8", "NaN", "FX"),
        ("1.6", "0", "FX"),
        ("-1.25", "", "fees"),
        ("-1.25", "Infinity", "fees"),
        ("USD,1.6", "EUR,1.6", "fee"),
    ],
)
def test_invalid(tmp_path, old, new, error):
    source = tmp_path / "flex.csv"
    source.write_text(CSV.replace(old, new))
    with pytest.raises(ValueError, match=error):
        run("commit", tmp_path / "ledger.csv", source)
    assert list(tmp_path.iterdir()) == [source]


def test_append_and_conflict(tmp_path):
    source = tmp_path / "flex.csv"
    dest = tmp_path / "ledger.csv"
    source.write_text(CSV)
    run("commit", dest, source)
    original = dest.read_bytes()
    source.write_text(CSV.replace("-1.25", "-2"))
    with pytest.raises(ValueError, match="duplicate"):
        run("commit", dest, source)
    source.write_text(
        CSV.replace("T1", "T2").replace("BUY", "SELL").replace("USD", "EUR")
    )
    run("commit", dest, source)
    sale = load_trades(str(dest))[1]
    assert (sale["qty"], sale["price"], sale["brokerage"], sale["currency"]) == (
        -2,
        16,
        2,
        "AUD",
    )
    run("undo", dest)
    assert dest.read_bytes() == original


def test_aud_fees_and_distinct_fills(tmp_path):
    source = tmp_path / "flex.xml"
    dest = tmp_path / "ledger.csv"
    trade = """<Trade tradeID="T1" tradeDate="20250701" symbol="SYN" exchange="ASX"
        buySell="BUY" quantity="10" tradePrice="12" currency="AUD"
        ibCommission="-0.50" ibCommissionCurrency="AUD" fees="-0.12"/>"""
    source.write_text("<Trades>" + trade + trade.replace("T1", "T2") + "</Trades>")
    run("commit", dest, source)
    assert [t["brokerage"] for t in load_trades(str(dest))] == [Decimal("0.62")] * 2
    source.write_text(trade.replace('fees=', 'feesCurrency="EUR" fees='))
    with pytest.raises(ValueError, match="fee currencies"):
        run("commit", dest, source)
