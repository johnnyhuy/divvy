"""Synthetic broker CSV fixtures generated in memory."""

from decimal import Decimal

import pytest

from cgt import load_trades
from divvy_ui.broker_csv import run

COMMSEC = """Confirmation Number,Order Number,Trade Date,Buy/ Sell,Security,Units,Average Price ($),Brokerage (inc GST.),Net Proceeds ($),Settlement Date,Confirmation Status
SYN-1,SYN-O1,3/07/2025,B,SYNA,10,15.00,2.00,152.00,5/07/2025,Confirmed
SYN-2,SYN-O2,01/08/2025,S,SYNA,4,18.00,0,72.00,3/08/2025,Confirmed
"""

SELFWEALTH = """Trade Date,Settlement Date,Action,Reference,Code,Units,Average Price,Consideration,Total,Brokerage
2025-07-03,2025-07-05,Buy,SW-1,SYNA,10,15.00,150.00,152.00,2.00
2025-08-01,2025-08-03,Sell,SW-2,SYNA,4,18.00,72.00,72.00,0
2025-08-02,2025-08-04,Transfer In,SW-3,SYNA,1,0,0,0,0
"""

PEARLER = """Trade Date,Trade Type,Symbol,Quantity,Price,Exchange,Reference,Brokerage Fee
2025-07-03T10:15:00,Buy,SYNA,10,15.00,ASX,P-1,2.00
2025-08-01,Sell,SYNB,2,40.00,NASDAQ,P-2,3.00
"""

GENERIC = """When,Ticker,Side,Units,Px,Fee
03/07/2025,SYNA,Buy,10,15.00,2.00
"""


def write_source(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_commsec_preview_commit_undo(tmp_path, capsys):
    dest = tmp_path / "trades.csv"
    source = write_source(tmp_path, "commsec.csv", COMMSEC)
    run("preview", dest, source)
    assert not dest.exists()
    output = capsys.readouterr().out
    assert "2 new trades" in output
    run("commit", dest, source)
    buy, sell = load_trades(str(dest))
    assert (buy["code"], str(buy["date"]), buy["qty"], buy["brokerage"]) == (
        "SYNA",
        "2025-07-03",
        Decimal(10),
        Decimal("2.00"),
    )
    assert sell["qty"] == Decimal(-4) and sell["brokerage"] == 0
    original = dest.read_bytes()
    run("commit", dest, source)
    assert dest.read_bytes() == original
    run("undo", dest)
    assert not dest.exists()


def test_selfwealth_skips_transfer_and_imports_trades(tmp_path, capsys):
    dest = tmp_path / "trades.csv"
    source = write_source(tmp_path, "selfwealth.csv", SELFWEALTH)
    run("commit", dest, source)
    assert "skipped non-trade" in capsys.readouterr().out
    trades = load_trades(str(dest))
    assert len(trades) == 2
    assert trades[0]["market"] == "ASX"


def test_pearler_requires_fx_for_us_then_imports(tmp_path):
    dest = tmp_path / "trades.csv"
    source = write_source(tmp_path, "pearler.csv", PEARLER)
    with pytest.raises(ValueError, match="fx_rate"):
        run("commit", dest, source)
    assert not dest.exists()
    run("commit", dest, source, fx="0.65")
    au, us = load_trades(str(dest))
    assert au["currency"] == "AUD"
    assert (us["code"], us["currency"], us["fx"], us["market"]) == (
        "SYNB",
        "USD",
        Decimal("0.65"),
        "NASDAQ",
    )


def test_generic_map_and_missing_brokerage_blocks(tmp_path):
    dest = tmp_path / "trades.csv"
    source = write_source(tmp_path, "generic.csv", GENERIC)
    mapping = "date=When,code=Ticker,type=Side,qty=Units,price=Px,brokerage=Fee"
    run("commit", dest, source, fmt="generic", mapping=mapping)
    trade = load_trades(str(dest))[0]
    assert str(trade["date"]) == "2025-07-03"
    dest.unlink()
    (tmp_path / "trades.csv.broker-undo").unlink()
    bare = write_source(
        tmp_path,
        "bare.csv",
        "When,Ticker,Side,Units,Px\n03/07/2025,SYNA,Buy,10,15.00\n",
    )
    with pytest.raises(ValueError, match="brokerage"):
        run(
            "commit",
            dest,
            bare,
            fmt="generic",
            mapping="date=When,code=Ticker,type=Side,qty=Units,price=Px",
        )
    assert not dest.exists()


def test_duplicate_conflict_and_undo_guard(tmp_path):
    dest = tmp_path / "trades.csv"
    source = write_source(tmp_path, "commsec.csv", COMMSEC)
    run("commit", dest, source)
    conflict = write_source(
        tmp_path,
        "conflict.csv",
        COMMSEC.replace("10,15.00,2.00", "10,15.00,9.00"),
    )
    with pytest.raises(ValueError, match="conflicting"):
        run("commit", dest, conflict)
    committed = dest.read_bytes()
    dest.write_bytes(committed + b"\n")
    with pytest.raises(ValueError, match="changed"):
        run("undo", dest)
    dest.write_bytes(committed)
    run("undo", dest)
    assert not dest.exists()


def test_missing_fees_block_batch(tmp_path):
    dest = tmp_path / "trades.csv"
    source = write_source(
        tmp_path,
        "missing-fee.csv",
        COMMSEC.replace("10,15.00,2.00", "10,15.00,"),
    )
    with pytest.raises(ValueError, match="missing fees"):
        run("commit", dest, source)
    assert not dest.exists()
