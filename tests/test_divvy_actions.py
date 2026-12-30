from datetime import date

import pytest

from cgt import D, TradeError, fy_summary, load_trades, run
from divvy_actions import drp_register, reconcile


def row(kind, qty=0, price=0, day="2025-08-01", code="SYN", **fields):
    return {
        "market": "ASX",
        "code": code,
        "name": "Synthetic",
        "type": kind,
        "qty": qty,
        "price": price,
        "date": date.fromisoformat(day),
        "brokerage": 0,
        "currency": "AUD",
        "brokerage_currency": "AUD",
        "fx": 1,
        **fields,
    }


@pytest.mark.parametrize(
    ("kind", "price", "label"),
    [("E4", 6, "E4"), ("AMIT", -6, "E10"), ("ReturnOfCapital", 6, "G1")],
)
def test_excess_per_parcel(kind, price, label):
    gains, holdings, _ = run(
        [row("Buy", 1, 1, "2023-01-01"), row("Buy", 1, 7), row(kind, price=price)]
    )
    assert [p[2] for p in holdings["ASX", "SYN"]] == [0, 4]
    assert [(g["event"], g["gain"], g["long_term"]) for g in gains] == [
        (label, 2, True)
    ]
    assert fy_summary(gains, 2026)["net"] == 1


def test_replay_csv(tmp_path):
    path = tmp_path / "synthetic.csv"
    path.write_text(
        "code,market,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate,effective_date\n"
        "SYN,ASX,2025-07-01,Buy,2,10,AUD,0,AUD,,\n"
        "SYN,ASX,2025-08-01,Sell,2,12,AUD,0,AUD,,\n"
        "SYN,ASX,2026-09-01,AMIT,0,-3,AUD,0,AUD,,2025-08-01\n"
    )
    rows = load_trades(str(path))
    assert run(rows[:-1])[0][0]["gain"] == 4
    assert run(rows)[0][0]["gain"] == 7
    assert rows[-1]["date"] == date(2026, 9, 1)


def test_distribution_and_reconciliation():
    rows = [
        row("Distribution", discounted="10.25", non_discounted="5.005"),
        row("Distribution", discounted=200, non_discounted=0, day="2026-07-01"),
    ]
    summary = fy_summary(run(rows)[0], 2026, prior_losses=2)
    assert summary["total_gains"] == D("25.51")
    assert summary["net"] == D("13.26")
    report = reconcile(
        rows, "ASX", "SYN", 2026, {"discounted": "10.25", "non_discounted": "5"}
    )
    assert report["flagged"] and report["variance"]["non_discounted"] == D(".01")


def test_drp_cash_and_cost():
    rows = [
        row("DRP", 0, 5, residual=3, assessable=3),
        row("DRP", 2, 5, residual=1, assessable=8),
    ]
    assert drp_register(rows)[-1]["residual"] == 1
    assert not reconcile(rows, "ASX", "SYN", 2026, {"assessable": 11})["flagged"]
    assert run(rows)[1]["ASX", "SYN"] == [[rows[1]["date"], 2, 10, 1]]


def test_rollovers_and_write_off():
    rows = [
        row("Buy", 10, 10),
        row("Split", 10),
        row("Consolidation", ".25"),
        row("Demerger", 2, new_code="CHILD", cost_percent=30),
        row("Scrip", 3, new_code="NEW"),
        row("Rename", code="NEW", new_code="END"),
        row("WriteOff", code="CHILD"),
    ]
    gains, holdings, _ = run(rows)
    assert holdings["ASX", "END"] == [[rows[0]["date"], 15, 70, 1]]
    assert not holdings["ASX", "CHILD"]
    assert gains[0]["qty"] == 10 and gains[0]["parcel_id"] == 2
    assert fy_summary(gains, 2026)["losses"] == 30


@pytest.mark.parametrize(
    "event",
    [
        row("Demerger", 1, new_code="X", cost_percent=101),
        row("DRP", 1, 1, assessable=1, residual=-1),
        row("Consolidation", 0),
        row("Distribution", discounted="NaN", non_discounted=1),
        row("Rename", new_code="SYN"),
    ],
)
def test_invalid(event):
    with pytest.raises(TradeError):
        run([row("Buy", 1, 1), event])
