import sqlite3
from dataclasses import replace
from decimal import Decimal

import pytest

from divvy_ui.portfolios import Inputs, PortfolioStore


def synthetic(price, dividend):
    return Inputs(
        trades="code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
        "SYN,ASX,SYNTHETIC,2023-01-01,Buy,10,10,AUD,0,AUD,1\n"
        f"SYN,ASX,SYNTHETIC,2026-01-02,Sell,10,{price},AUD,0,AUD,1\n",
        income="code,kind,ex_date,pay_date,statement_fy,franked,unfranked,franking_credit,"
        "foreign_income,other_income,fito,tfn_withheld\n"
        f"SYN,dividend,,2026-03-01,,,{dividend},,,,,\n",
    )


def test_same_ticker_different_owners(tmp_path):
    path = tmp_path / "private.sqlite"
    store = PortfolioStore(path)
    assert store.list_portfolios() == []
    legacy = replace(synthetic(20, "12.345"), prior_losses=Decimal("10.00"))
    a = store.create("Synthetic A", legacy)
    b = store.create("Synthetic B")
    assert store.list_portfolios() == [
        (a, "Synthetic A", True),
        (b, "Synthetic B", False),
    ]
    assert store.load(b).inputs == Inputs()
    pending = store.load(b)
    store.select(b)
    other_window = PortfolioStore(path)
    other_window.select(a)
    store.save(pending, replace(synthetic(4, "7.10"), discount=Decimal(0)))
    with pytest.raises(ValueError, match="stale"):
        store.save(pending, Inputs())
    store.select(b)
    store = PortfolioStore(path)
    assert store.list_portfolios() == [
        (a, "Synthetic A", False),
        (b, "Synthetic B", True),
    ]
    assert store.load(a).inputs == legacy
    assert store.load(b).inputs.discount == 0
    # A gains 10 x $10, less $10 prior losses, then 50% discount.
    # B loses 10 x $6. None of that loss reduces A's gain.
    for key, expected in [
        (a, ("100", "45", "0", "12.35")),
        (b, ("0", "0", "60", "7.10")),
    ]:
        report = store.report(key)
        labels = report["capital"]["eofy"]
        actual = [Decimal(labels["label_" + label]) for label in ("18h", "18a", "18v")]
        actual.append(report["income"]["taxable_income"])
        assert actual == list(map(Decimal, expected))
        print(
            store.load(key).owner,
            "SYN | 18H, 18A, 18V, taxable income |",
            *(f"{x:.2f}" for x in actual),
        )


def test_failed_writes_preserve_both_owners(tmp_path):
    path = tmp_path / "private.sqlite"
    store = PortfolioStore(path)
    a = store.create("Synthetic A", synthetic(20, 1))
    b = store.create("Synthetic B", synthetic(4, 2))
    before = [store.load(a), store.load(b)]
    with pytest.raises(KeyError):
        store.select("unknown")
    with pytest.raises(KeyError):
        store.report("unknown")
    with pytest.raises(ValueError):
        store.save(before[0], replace(synthetic(99, 3), income="invalid"))
    with pytest.raises(ValueError):
        store.create("Invalid", Inputs(discount=Decimal("NaN")))
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TRIGGER fail AFTER UPDATE ON portfolios
                      BEGIN SELECT RAISE(FAIL, 'forced failure'); END""")
    db.close()
    with pytest.raises(sqlite3.IntegrityError, match="forced failure"):
        store.save(before[0], synthetic(99, 3))
    reopened = PortfolioStore(path)
    assert [reopened.load(a), reopened.load(b)] == before
    assert reopened.list_portfolios() == [
        (a, "Synthetic A", True),
        (b, "Synthetic B", False),
    ]


def test_consolidated_cost_is_read_only(tmp_path):
    from divvy_ui.portfolio_routes import handle

    store = PortfolioStore(tmp_path / "synthetic.sqlite")
    trades = synthetic(20, "1").trades.splitlines(keepends=True)
    for owner in ("A", "B"):
        store.create(owner, Inputs(trades="".join(trades[:2])))
    before = store.list_portfolios()
    result = handle(store, {"action": "consolidate"})
    assert result == {"cost": "$200.00", "rows": [
        {"owner": owner, "positions": 1, "cost": "$100.00"} for owner in ("A", "B")
    ]}
    assert store.list_portfolios() == before
