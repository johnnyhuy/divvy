"""Reconcile a portfolio's complete local cash ledger against statement rows."""

import argparse
import csv
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

COMMON = ["portfolio", "reference", "date", "account", "currency"]
LEDGER = COMMON + ["kind", "amount", "target"]
STATEMENT = COMMON + ["amount"]
CREDITS = {"deposit", "interest", "income"}
DEBITS = {"withdrawal", "fee"}


def rows(path, fields, portfolio):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != fields:
            raise ValueError(f"expected {','.join(fields)}")
        for raw in reader:
            values = [value.strip() for value in raw]
            if len(values) != len(fields) or not all(values[:5]):
                raise ValueError(f"invalid row {reader.line_num}")
            if values[0] != portfolio:
                continue
            if not re.fullmatch("[A-Z]{3}", values[4]):
                raise ValueError(f"invalid currency on row {reader.line_num}")
            yield (
                values[1],
                date.fromisoformat(values[2]),
                (values[3], values[4]),
                values[5:],
            )


def money(value):
    if not re.fullmatch(r"[+-]?[0-9]{1,15}(?:\.[0-9]{1,2})?", value) or not Decimal(
        value
    ):
        raise ValueError("expected a non-zero amount with at most two decimal places")
    return Decimal(value)


def ledger_entries(path, portfolio):
    events = {}
    reversed_refs = set()
    entries = {}
    for ref, day, account, (kind, value, target) in rows(path, LEDGER, portfolio):
        if ref in events:
            raise ValueError(f"duplicate reference {ref}")
        if kind == "reversal":
            if value or target not in events or target in reversed_refs:
                raise ValueError(f"invalid reversal {ref}")
            original_day, legs = events[target]
            if not legs or day < original_day or account != legs[0][0]:
                raise ValueError(f"invalid reversal {ref}")
            reversed_refs.add(target)
            postings = [(key, -amount) for key, amount in legs]
            events[ref] = (day, None)
        else:
            amount = money(value)
            postings = [(account, amount)]
            if kind == "transfer":
                if not target or target == account[0] or amount >= 0:
                    raise ValueError(f"invalid transfer {ref}")
                postings.append(((target, account[1]), -amount))
            elif target or not (
                kind == "settlement"
                or (kind in CREDITS and amount > 0)
                or (kind in DEBITS and amount < 0)
            ):
                raise ValueError(f"invalid kind, sign or target for {ref}")
            events[ref] = (day, postings)
        for key, amount in postings:
            entries[key, ref] = day, amount
    if not entries:
        raise ValueError("no ledger entries for portfolio")
    return entries


def reconcile(ledger, portfolio, statement=None):
    expected = ledger_entries(ledger, portfolio)
    actual = {}
    if statement is not None:
        for ref, day, account, (value,) in rows(statement, STATEMENT, portfolio):
            if (account, ref) in actual:
                raise ValueError(f"duplicate statement reference {ref}")
            actual[account, ref] = day, money(value)

    balances = defaultdict(Decimal)
    differences = []
    for key in sorted(expected.keys() | actual.keys()):
        account, ref = key
        balances[account] += expected[key][1] if key in expected else Decimal(0)
        if statement is None or expected.get(key) == actual.get(key):
            continue
        reason = (
            "unexpected"
            if key not in expected
            else "missing"
            if key not in actual
            else "mismatch"
        )
        differences.append(f"{reason} {' '.join(account)} {ref}")
    return dict(balances), differences


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--portfolio", required=True)
    parser.add_argument("--statement", type=Path)
    args = parser.parse_args(argv)
    try:
        balances, differences = reconcile(
            args.ledger, args.portfolio.strip(), args.statement
        )
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    for (account, currency), amount in balances.items():
        print(account, currency, f"{amount:.2f}")
    if args.statement:
        for difference in differences:
            print(difference)
        print(
            "1 discrepancy"
            if len(differences) == 1
            else f"{len(differences)} discrepancies"
        )
    return int(bool(differences))


if __name__ == "__main__":
    raise SystemExit(main())
