from decimal import Decimal
from io import StringIO

import pytest

from income import income_report, main

REGISTER = """code,kind,ex_date,pay_date,statement_fy,franked,unfranked,franking_credit,foreign_income,other_income,fito,tfn_withheld
SYN1,dividend,2025-06-25,2025-07-01,,70,10.005,30,,,,2
SYN2,distribution,2026-06-30,2026-07-10,2026,7,1.005,3,50,4,5,1
SYN3,dividend,2026-06-20,2026-06-30,,,8,,,,,
SYN4,dividend,2026-06-20,2026-07-01,,,9,,,,,
SYN5,distribution,,,2025,,,,,12,,
"""


def test_statement_year_and_paid_year():
    assert income_report(StringIO(REGISTER), 2026) == {
        "franked": Decimal(77),
        "unfranked": Decimal("19.02"),
        "franking_credit": Decimal(33),
        "foreign_income": Decimal(50),
        "other_income": Decimal(4),
        "fito": Decimal(5),
        "tfn_withheld": Decimal(3),
        "taxable_income": Decimal("183.02"),
    }
    for year, expected in [(2025, "12"), (2027, "9"), (2028, "0.00")]:
        assert income_report(StringIO(REGISTER), year)["taxable_income"] == Decimal(
            expected
        )


@pytest.mark.parametrize(
    "old,new",
    [
        ("2025-07-01", ""),
        ("2026-07-10,2026", "2026-07-10,"),
        ("70", "NaN"),
        ("70", "-1"),
        ("70", "abc"),
        ("70", "70,1"),
        ("2025-06-25", "2025-02-30"),
        ("dividend", "unknown"),
    ],
)
def test_invalid_register(old, new):
    with pytest.raises(ValueError, match="line"):
        income_report(StringIO(REGISTER.replace(old, new)), 2026)


def test_command(tmp_path, monkeypatch, capsys):
    path = tmp_path / "synthetic.csv"
    path.write_text(REGISTER)
    monkeypatch.setattr("sys.argv", ["income", str(path), "--fy", "2026"])
    main()
    assert "taxable_income: 183.02" in capsys.readouterr().out
