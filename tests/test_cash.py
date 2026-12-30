import subprocess
import sys
from decimal import Decimal

import pytest

from cash import reconcile

LEDGER = """portfolio,reference,date,account,currency,kind,amount,target
A,D,2026-01-01,broker,AUD,deposit,500,
A,W,2026-01-02,broker,AUD,withdrawal,-10,
A,B,2026-01-03,broker,AUD,settlement,-100.25,
A,S,2026-01-04,broker,AUD,settlement,20,
A,T,2026-01-05,broker,AUD,transfer,-50,reserve
A,I,2026-01-06,broker,AUD,interest,0.05,
A,F,2026-01-07,broker,AUD,fee,-2,
A,P,2026-01-08,broker,USD,income,12.34,
B,D,2026-01-01,broker,AUD,deposit,999,
"""
REVERSAL = "A,R,2026-01-09,broker,AUD,reversal,,T\n"
STATEMENT = """portfolio,reference,date,account,currency,amount
A,D,2026-01-01,broker,AUD,500.00
A,W,2026-01-02,broker,AUD,-10
A,B,2026-01-03,broker,AUD,-100.25
A,S,2026-01-04,broker,AUD,20
A,T,2026-01-05,reserve,AUD,50
A,T,2026-01-05,broker,AUD,-50
A,I,2026-01-06,broker,AUD,0.05
A,F,2026-01-07,broker,AUD,-2
A,P,2026-01-08,broker,USD,12.34
A,R,2026-01-09,broker,AUD,50
A,R,2026-01-09,reserve,AUD,-50
"""


def test_cash_cli(tmp_path):
    ledger = tmp_path / "ledger.csv"
    statement = tmp_path / "statement.csv"
    ledger.write_text(LEDGER)
    command = [sys.executable, "-m", "cash", ledger]
    assert subprocess.run(command, check=False).returncode == 2
    command.extend(["--portfolio", "A"])
    assert subprocess.check_output(command, text=True).splitlines() == [
        "broker AUD 357.80",
        "broker USD 12.34",
        "reserve AUD 50.00",
    ]
    assert reconcile(ledger, "B") == ({("broker", "AUD"): Decimal(999)}, [])
    ledger.write_text(LEDGER + REVERSAL)
    statement.write_text(STATEMENT)
    command.extend(["--statement", statement])
    expected = ["broker AUD 407.80", "broker USD 12.34", "reserve AUD 0.00"]
    assert subprocess.check_output(command, text=True).splitlines() == expected + [
        "0 discrepancies"
    ]
    statement.write_text(
        STATEMENT.replace("01-03", "01-02")
        .replace(",F,", ",Z,")
        .replace("12.34", "12.33")
    )
    result = subprocess.run(command, check=False, text=True, capture_output=True)
    assert result.returncode == 1
    assert result.stdout.splitlines() == expected + [
        "mismatch broker AUD B",
        "missing broker AUD F",
        "unexpected broker AUD Z",
        "mismatch broker USD P",
        "4 discrepancies",
    ]
    assert ledger.read_text() == LEDGER + REVERSAL


@pytest.mark.parametrize(
    "extra",
    [
        "D,2026-01-09,broker,AUD,income,500,",
        "X,2026-01-09,broker,AUD,reversal,,T",
        "X,2026-01-09,broker,AUD,reversal,,R",
        "X,2026-01-09,broker,USD,reversal,,B",
        "X,2026-01-02,broker,AUD,reversal,,B",
        "X,2026-01-09,broker,AUD,transfer,-1,broker",
        "X,2026-01-09,broker,AUD,fee,1,",
        "X,2026-01-09,broker,AUD,deposit,1.005,",
        "X,2026-01-09,broker,AUD,deposit,NaN,",
    ],
)
def test_invalid_event(tmp_path, extra):
    ledger = tmp_path / "ledger.csv"
    ledger.write_text(LEDGER + REVERSAL + "A," + extra)
    with pytest.raises(ValueError):
        reconcile(ledger, "A")


def test_duplicate_statement(tmp_path):
    ledger = tmp_path / "ledger.csv"
    statement = tmp_path / "statement.csv"
    ledger.write_text(LEDGER)
    statement.write_text(STATEMENT + STATEMENT.splitlines()[1])
    with pytest.raises(ValueError, match="duplicate statement"):
        reconcile(ledger, "A", statement)
