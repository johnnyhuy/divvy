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


CS_HEADER = COMMSEC.split("\n", 1)[0] + "\n"
DIVVY_HEADER = (
    "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
)


def confirmation(number, date="3/07/2025", side="B", qty="10", price="15.00", fee="2.00"):
    return (
        f"SYN-{number},SYN-O{number},{date},{side},SYNA,{qty},{price},{fee},0,"
        "5/07/2025,Confirmed\n"
    )


def commit_text(tmp_path, text, dest=None, **options):
    dest = dest or tmp_path / "trades.csv"
    run("commit", dest, write_source(tmp_path, "source.csv", text), **options)
    return dest


def assert_refused(tmp_path, text, match, **options):
    dest = tmp_path / "trades.csv"
    with pytest.raises(ValueError, match=match):
        commit_text(tmp_path, text, **options)
    assert not dest.exists()


def test_identical_fills_with_distinct_references_survive(tmp_path):
    both = CS_HEADER + confirmation(1) + confirmation(2)
    dest = commit_text(tmp_path, both)
    assert len(load_trades(str(dest))) == 2
    committed = dest.read_bytes()
    commit_text(tmp_path, both)
    commit_text(tmp_path, CS_HEADER + confirmation(2))
    assert dest.read_bytes() == committed


def test_identical_fill_from_a_later_statement_is_added_once(tmp_path):
    first = CS_HEADER + confirmation(1)
    second = CS_HEADER + confirmation(2)
    dest = commit_text(tmp_path, first)
    # A new reference on the same terms may be another scheme for one fill.
    with pytest.raises(ValueError, match="ambiguous"):
        commit_text(tmp_path, second)
    commit_text(tmp_path, second, decisions={2: "new"})
    assert len(load_trades(str(dest))) == 2
    committed = dest.read_bytes()
    commit_text(tmp_path, first)
    commit_text(tmp_path, second)
    assert dest.read_bytes() == committed
    # Undo forgets the second reference, so the same statement can be applied again.
    run("undo", dest)
    assert len(load_trades(str(dest))) == 1
    commit_text(tmp_path, second, decisions={2: "new"})
    assert dest.read_bytes() == committed


def test_references_do_not_hide_rows_removed_from_the_ledger(tmp_path):
    both = CS_HEADER + confirmation(1) + confirmation(2)
    dest = commit_text(tmp_path, both)
    header, first, _ = dest.read_text().splitlines(keepends=True)
    dest.write_text(header + first)
    with pytest.raises(ValueError, match="ambiguous"):
        commit_text(tmp_path, both)
    assert dest.read_text() == header + first
    dest.unlink()
    commit_text(tmp_path, both)
    assert len(load_trades(str(dest))) == 2


def test_repeated_line_is_one_trade_but_a_shared_reference_is_ambiguous(tmp_path):
    repeated = CS_HEADER + confirmation(1) + confirmation(1)
    dest = commit_text(tmp_path, repeated)
    assert len(load_trades(str(dest))) == 1
    dest.unlink()
    differs = confirmation(1).replace("5/07/2025", "7/07/2025")
    assert_refused(tmp_path, CS_HEADER + confirmation(1) + differs, "ambiguous")


def test_identical_rows_without_a_reference_are_ambiguous(tmp_path):
    mapping = "date=When,code=Ticker,type=Side,qty=Units,price=Px,brokerage=Fee"
    header = "When,Ticker,Side,Units,Px,Fee,Id\n"
    rows = "03/07/2025,SYNA,Buy,10,15.00,2.00,{}\n03/07/2025,SYNA,Buy,10,15.00,2.00,{}\n"
    assert_refused(tmp_path, header + rows.format("", ""), "ambiguous", mapping=mapping)
    dest = commit_text(
        tmp_path, header + rows.format("A", "B"), mapping=mapping + ",reference=Id"
    )
    assert len(load_trades(str(dest))) == 2


@pytest.mark.parametrize(
    "text",
    [
        CS_HEADER + confirmation(1, date="03/07/25"),
        SELFWEALTH.replace("2025-07-03,", "03/07/25,"),
        PEARLER.replace("2025-07-03T10:15:00", "3/7/25 10:15"),
        DIVVY_HEADER + "SYNA,ASX,,0025-07-03,Buy,10,15.00,AUD,2.00,AUD,\n",
    ],
)
def test_two_digit_year_is_refused(tmp_path, text):
    assert_refused(tmp_path, text, "year", fx="0.65")


def test_blank_side_blocks_the_batch(tmp_path):
    text = CS_HEADER + confirmation(1) + confirmation(2, side="")
    assert_refused(tmp_path, text, "row 3: buy/sell side is blank")


@pytest.mark.parametrize(
    "row",
    [
        "03/07/2025,SYNA,Buy,10,1,234.50,2.00,\n",
        "03/07/2025,SYNA,Buy,10,15.00\n",
    ],
)
def test_shifted_columns_are_refused(tmp_path, row):
    header = "Date,Code,Type,Quantity,Price,Brokerage,Notes\n"
    assert_refused(tmp_path, header + row, "row 2: expected 7 columns")


def test_divvy_blank_brokerage_is_missing_not_zero(tmp_path):
    text = DIVVY_HEADER + "SYNA,ASX,,2025-07-03,Buy,10,15.00,AUD,,,\n"
    assert_refused(tmp_path, text, "missing fees")


@pytest.mark.parametrize("fx", ["", "1", "1.0"])
def test_blank_and_unit_aud_fx_are_the_same_trade(tmp_path, fx):
    ledger = DIVVY_HEADER + f"SYNA,ASX,,2025-07-03,Buy,10,15.00,AUD,2.00,AUD,{fx}\n"
    dest = write_source(tmp_path, "trades.csv", ledger)
    commit_text(tmp_path, CS_HEADER + confirmation(1), decisions={2: "same"})
    commit_text(tmp_path, ledger)
    assert dest.read_text() == ledger


@pytest.mark.parametrize("held_as", ["US", "NASDAQ", "NYSE"])
def test_us_market_labels_are_one_holding(tmp_path, held_as):
    ledger = DIVVY_HEADER + f"SYNB,{held_as},,2025-07-07,Buy,4,10.00,USD,3.00,USD,0.65\n"
    dest = write_source(tmp_path, "trades.csv", ledger)
    header = "Trade Date,Trade Type,Symbol,Quantity,Price,Exchange,Brokerage Fee,FX Rate\n"
    buy = "2025-07-07,Buy,SYNB,4,10.00,NASDAQ,3.00,0.65\n"
    commit_text(tmp_path, header + buy)
    assert dest.read_text() == ledger
    commit_text(tmp_path, header + "2025-09-01,Sell,SYNB,4,20.00,NASDAQ,3.00,0.70\n")
    assert [trade["market"] for trade in load_trades(str(dest))] == [held_as, held_as]


def test_divvy_split_rows_import_once(tmp_path):
    text = DIVVY_HEADER + (
        "SYNA,ASX,,2025-07-03,Buy,10,15.00,AUD,2.00,AUD,\n"
        "SYNA,ASX,,2025-08-01,Split,10,,AUD,,,\n"
    )
    dest = commit_text(tmp_path, text)
    split = load_trades(str(dest))[1]
    assert (split["type"], split["qty"], split["price"]) == ("Split", Decimal(10), None)
    committed = dest.read_bytes()
    commit_text(tmp_path, text)
    assert dest.read_bytes() == committed


def test_broker_split_row_is_refused(tmp_path):
    text = SELFWEALTH.replace("Transfer In", "Split")
    assert_refused(tmp_path, text, "row 4: Split rows are not supported")


# Issue #44: shifted values and conflicting trade references.

PLAIN = "date,code,type,qty,price,brokerage,reference\n"


def import_rows(tmp_path, rows, header=PLAIN, **kwargs):
    source = write_source(tmp_path, "rows.csv", header + rows)
    run("commit", tmp_path / "trades.csv", source, **kwargs)
    return load_trades(str(tmp_path / "trades.csv"))


def preview_rows(tmp_path, rows, header=PLAIN, **kwargs):
    source = write_source(tmp_path, "rows.csv", header + rows)
    run("preview", tmp_path / "trades.csv", source, **kwargs)


def test_shifted_thousands_separator_is_not_imported_silently(tmp_path):
    # "1,250.00" unquoted with the fee left off keeps the column count.
    header = "date,code,type,qty,price,brokerage\n"
    shifted = "2025-07-02,SYNA,Buy,10,1,250.00\n"
    dest = tmp_path / "trades.csv"
    with pytest.raises(ValueError, match="thousands separator"):
        preview_rows(tmp_path, shifted, header)
    assert not dest.exists()
    with pytest.raises(ValueError, match="thousands separator"):
        import_rows(tmp_path, shifted, header)
    assert not dest.exists()
    preview_rows(tmp_path, shifted, header, decisions={2: "reject"})
    assert not dest.exists()
    run(
        "commit",
        dest,
        write_source(tmp_path, "rows.csv", header + shifted),
        decisions={2: "reject"},
    )
    assert not dest.exists()
    (trade,) = import_rows(tmp_path, shifted, header, decisions={2: "separate"})
    assert (trade["price"], trade["brokerage"]) == (Decimal(1), Decimal("250.00"))
    run("undo", dest)
    assert not dest.exists()


def test_quoted_thousands_separator_is_one_price(tmp_path):
    header = "date,code,type,qty,price,brokerage\n"
    (trade,) = import_rows(
        tmp_path, '2025-07-02,SYNA,Buy,10,"1,250.00",0\n', header
    )
    assert trade["price"] == Decimal("1250.00")
    assert trade["brokerage"] == Decimal(0)


@pytest.mark.parametrize("first", ["REF-A", ""])
def test_unrecorded_reference_matching_a_held_trade_needs_a_decision(tmp_path, first):
    # Two reference schemes for one execution, or a fill first entered by hand.
    import_rows(tmp_path, f"2025-07-02,SYNA,Buy,10,5.00,1.00,{first}\n")
    before = (tmp_path / "trades.csv").read_bytes()
    other = "2025-07-02,SYNA,Buy,10,5.00,1.00,CONF-9\n"
    with pytest.raises(ValueError, match="same|new"):
        preview_rows(tmp_path, other)
    with pytest.raises(ValueError, match="same|new"):
        import_rows(tmp_path, other)
    assert (tmp_path / "trades.csv").read_bytes() == before
    assert len(import_rows(tmp_path, other, decisions={2: "same"})) == 1
    # The answer is remembered, alone or beside the first reference.
    assert len(import_rows(tmp_path, other)) == 1
    if first:
        both = f"2025-07-02,SYNA,Buy,10,5.00,1.00,{first}\n" + other
        assert len(import_rows(tmp_path, both)) == 1
    assert (tmp_path / "trades.csv").read_bytes() == before


def test_missing_reference_history_still_requires_a_decision(tmp_path):
    dest = tmp_path / "trades.csv"
    refs = tmp_path / "trades.csv.broker-refs"
    import_rows(tmp_path, "2025-07-02,SYNA,Buy,10,5.00,1.00,REF-A\n")
    assert refs.exists()
    refs.unlink()
    before = dest.read_bytes()
    same = "2025-07-02,SYNA,Buy,10,5.00,1.00,REF-A\n"
    other = "2025-07-02,SYNA,Buy,10,5.00,1.00,CONF-9\n"
    with pytest.raises(ValueError, match="same|new"):
        preview_rows(tmp_path, same)
    with pytest.raises(ValueError, match="same|new"):
        import_rows(tmp_path, same)
    with pytest.raises(ValueError, match="same|new"):
        import_rows(tmp_path, other)
    assert dest.read_bytes() == before
    assert len(import_rows(tmp_path, same, decisions={2: "same"})) == 1
    assert dest.read_bytes() == before
    # A no-op "same" answer does not replace the last commit receipt.
    run("undo", dest)
    assert not dest.exists()


def test_a_confirmed_separate_fill_is_booked_once(tmp_path):
    dest = tmp_path / "trades.csv"
    import_rows(tmp_path, "2025-07-02,SYNA,Buy,10,5.00,1.00,REF-A\n")
    first = dest.read_bytes()
    second = "2025-07-02,SYNA,Buy,10,5.00,1.00,REF-B\n"
    with pytest.raises(ValueError, match="same|new"):
        preview_rows(tmp_path, second)
    assert dest.read_bytes() == first
    assert len(import_rows(tmp_path, second, decisions={2: "new"})) == 2
    assert len(import_rows(tmp_path, second)) == 2
    run("undo", dest)
    assert dest.read_bytes() == first
    assert len(load_trades(str(dest))) == 1
