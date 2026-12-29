"""Australian investment income register. All statement amounts are in AUD."""

import argparse
import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

from cgt import AmountError, D, money_round

INCOME = ("franked", "unfranked", "franking_credit", "foreign_income", "other_income")
COMPONENTS = (*INCOME, "fito", "tfn_withheld")
FIELDS = ("code", "kind", "ex_date", "pay_date", "statement_fy", *COMPONENTS)


def attribution_year(row):
    """Return the June ending year. Ex-date is informational only."""
    if row["ex_date"]:
        date.fromisoformat(row["ex_date"])
    paid = date.fromisoformat(row["pay_date"]) if row["pay_date"] else None
    if row["kind"] == "dividend":
        if not paid or row["statement_fy"]:
            raise ValueError("dividend requires pay_date and blank statement_fy")
        return paid.year + (paid.month >= 7)
    if row["kind"] == "distribution":
        year = row["statement_fy"]
        if len(year) != 4 or not year.isdecimal() or int(year) < 1000:
            raise ValueError("distribution requires four-digit statement_fy")
        return int(year)
    raise ValueError("expected dividend or distribution")


def income_report(stream, fy):
    """Validate the entire CSV and total rounded components for one FY."""
    reader = csv.DictReader(stream, strict=True)
    if reader.fieldnames != list(FIELDS):
        raise ValueError("expected header " + ",".join(FIELDS))
    totals = dict.fromkeys(COMPONENTS, Decimal("0.00"))
    for row in reader:
        try:
            if None in row or None in row.values() or not row["code"].strip():
                raise ValueError("expected a code and all columns")
            year = attribution_year(row)
            for field in COMPONENTS:
                amount = D(row[field] or "0")
                if not amount.is_finite() or amount < 0:
                    raise ValueError(f"expected finite non-negative {field}")
                rounded = money_round(amount)
                if year == fy:
                    totals[field] += rounded
        except (AmountError, ValueError, ArithmeticError) as exc:
            raise ValueError(f"line {reader.line_num}: {exc}") from exc
    totals["taxable_income"] = sum(totals[key] for key in INCOME)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("register", type=Path)
    parser.add_argument("--fy", type=int, required=True, help="June ending year")
    args = parser.parse_args()
    if not 1000 <= args.fy <= 9999:
        parser.error("expected four-digit FY")
    try:
        with args.register.open(encoding="utf-8-sig", newline="") as stream:
            totals = income_report(stream, args.fy)
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    print(f"Investment income for FY ending June {args.fy} (AUD)")
    for field, amount in totals.items():
        print(f"{field}: {amount:.2f}")


if __name__ == "__main__":
    main()
