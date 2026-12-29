"""Local Stake Investment Activity import into a Divvy trades CSV."""

import argparse
import csv
import hashlib
import io
import os
import re
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from cgt import read_xlsx
from divvy_ui.csv_import import REQUIRED_COLUMNS, validate_csv_text


def label(value):
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


COLUMNS = {
    "date": ("date", "tradedate", "transactiondate", "activitydate"),
    "type": (
        "type",
        "side",
        "action",
        "transaction",
        "activity",
        "tradetype",
        "transactiontype",
        "activitytype",
        "buysell",
    ),
    "code": ("symbol", "ticker", "code", "stockcode", "securitycode"),
    "name": ("name", "securityname", "company"),
    "qty": ("qty", "quantity", "units", "shares", "noofshares"),
    "price": ("price", "unitprice", "shareprice", "pricepershare", "tradeprice"),
    "currency": ("currency", "tradecurrency"),
    "market": ("market", "exchange"),
    "brokerage": ("brokerage", "fees", "fee", "commission", "totalfees"),
    "brokerage_currency": ("brokeragecurrency", "feecurrency", "feescurrency"),
    "fx_rate": ("fx", "fxrate", "exchangerate", "usdperaud", "audusd"),
}


def number(raw):
    value = Decimal(raw)
    if not value.is_finite():
        raise ValueError("non-finite number")
    return value


def trade_date(raw):
    if re.fullmatch(r"\d{1,5}(\.\d+)?", raw):
        return (date(1899, 12, 30) + timedelta(days=int(Decimal(raw)))).isoformat()
    if "/" in raw:
        day, month, year = map(int, raw.split("/"))
        return date(year, month, day).isoformat()
    return datetime.fromisoformat(raw).date().isoformat()


def trades(path):
    for sheet, rows in read_xlsx(path).items():
        columns = None
        units = {}
        for index, cells in enumerate(rows, 1):
            if columns is None:
                headers = [label(c) for c in cells]
                units = {}
                for i, header in enumerate(headers):
                    if header.endswith(("aud", "usd")) and header[:-3] in (
                        COLUMNS["price"] + COLUMNS["brokerage"]
                    ):
                        units[i] = header[-3:].upper()
                        headers[i] = header[:-3]
                mapping = {
                    key: [i for i, h in enumerate(headers) if h in aliases]
                    for key, aliases in COLUMNS.items()
                }
                if not all(
                    mapping[k] for k in ("code", "date", "type", "qty", "price")
                ):
                    continue
                if any(len(indices) > 1 for indices in mapping.values()):
                    raise ValueError(f"{sheet}: ambiguous trade columns (check fees)")
                columns = {k: v[0] for k, v in mapping.items() if v}
                continue
            row = {
                k: (cells[i] or "").strip() if i < len(cells) else ""
                for k, i in columns.items()
            }
            side = label(row["type"])
            if side not in ("buy", "sell", "bought", "sold", "purchase", "sale"):
                if any(row.values()):
                    print(
                        f"{sheet} record {index}: skipped non-trade or unknown activity"
                    )
                continue
            row["type"] = "Sell" if side in ("sell", "sold", "sale") else "Buy"
            for key, column in (
                ("currency", "price"),
                ("brokerage_currency", "brokerage"),
            ):
                unit = units.get(columns.get(column))
                if unit:
                    if row.get(key) and row[key].upper() != unit:
                        raise ValueError(f"{sheet} record {index}: conflicting {key}")
                    row[key] = unit
            market = row.get("market", "").upper()
            currency = row.get("currency", "").upper()
            region = label(market or sheet)
            if "wallst" in region or region in ("us", "usa", "nasdaq", "nyse"):
                currency = currency or "USD"
                market = market if market in ("NASDAQ", "NYSE") else "US"
            elif "aus" in region or region.startswith("asx") or region == "au":
                currency = currency or "AUD"
                market = "ASX"
            elif not market:
                market = {"USD": "US", "AUD": "ASX"}.get(currency, "")
            if (market == "ASX" and currency != "AUD") or (
                market in ("US", "NYSE", "NASDAQ") and currency != "USD"
            ):
                raise ValueError(
                    f"{sheet} record {index}: currency conflicts with market"
                )
            row.update(code=row["code"].upper(), market=market, currency=currency)
            row["brokerage_currency"] = (
                row.get("brokerage_currency") or currency
            ).upper()
            yield f"{sheet} record {index}", row
        if columns is None:
            print(f"{sheet}: skipped sheet without recognised trade headers")


def identity(row):
    return (
        row["code"].upper(),
        row["market"].upper(),
        row["date"],
        row["type"],
        abs(number(row["qty"])),
        number(row["price"]),
        row["currency"].upper(),
    )


def encode(rows, fields, header=False):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fields)
    if header:
        writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def preview(source, original):
    text = original.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    fields = reader.fieldnames or list(REQUIRED_COLUMNS)
    if original and (
        validate_csv_text(text)[1] or not set(REQUIRED_COLUMNS) <= set(fields)
    ):
        raise ValueError("Invalid destination CSV")
    seen = {identity(r): r for r in reader if r["type"] in ("Buy", "Sell")}
    pending = []
    errors = []
    count = 0
    for location, row in trades(source):
        count += 1
        fee = row.get("brokerage", "")
        fx = row.get("fx_rate", "")
        print(
            location,
            row["date"],
            row["type"],
            row["code"],
            row["market"],
            row["qty"],
            "@",
            row["price"],
            row["currency"],
            "fees",
            fee or "MISSING",
            row["brokerage_currency"],
            "FX",
            fx
            or (
                "MISSING"
                if "USD" in (row["currency"], row["brokerage_currency"])
                else "n/a"
            ),
        )
        try:
            if row["currency"] not in ("AUD", "USD") or row[
                "brokerage_currency"
            ] not in ("AUD", "USD"):
                raise ValueError("unknown trade or fee currency")
            if not fee or number(fee) < 0:
                raise ValueError("missing or negative fees")
            row["date"] = trade_date(row["date"])
            if row["type"] == "Sell":
                row["qty"] = str(-abs(number(row["qty"])))
            if number(row["price"]) <= 0:
                raise ValueError("price must be positive")
            _, issues = validate_csv_text(encode([row], REQUIRED_COLUMNS, True))
            if issues:
                raise ValueError(", ".join(e["message"] for e in issues))
            key = identity(row)
            if key in seen:
                old = seen[key]
                if (
                    number(old["brokerage"] or "0") != number(fee)
                    or old["brokerage_currency"] != row["brokerage_currency"]
                    or (old.get("fx_rate", "") and number(old["fx_rate"]))
                    != (fx and number(fx))
                ):
                    raise ValueError("duplicate with conflicting fees or FX")
                print("duplicate skipped")
                continue
            seen[key] = row
            pending.append(row)
        except (ValueError, InvalidOperation) as exc:
            errors.append(f"{location}: {exc}")
    if not count:
        raise ValueError("No recognised Stake trades")
    if errors:
        raise ValueError("\n".join(errors))
    print(len(pending), "new trades")
    if not pending:
        return original
    separator = b"\n" if original and not original.endswith((b"\n", b"\r")) else b""
    return original + separator + encode(pending, fields, not original).encode()


def replace(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def run(action, destination, source=None):
    if destination.suffix.lower() != ".csv" or destination.is_symlink():
        raise ValueError("Choose a regular CSV destination")
    receipt = destination.with_suffix(".csv.stake-undo")
    exists = destination.exists()
    before = destination.read_bytes() if exists else b""
    if action == "undo":
        digest, length = receipt.read_text().split()
        if hashlib.sha256(before).hexdigest() != digest:
            raise ValueError("CSV changed since commit, refusing undo")
        if length == "new":
            destination.unlink()
        else:
            replace(destination, before[: int(length)])
        receipt.unlink()
        return
    after = preview(source, before)
    if action == "commit" and after != before:
        length = str(len(before)) if exists else "new"
        replace(receipt, f"{hashlib.sha256(after).hexdigest()} {length}".encode())
        replace(destination, after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "commit", "undo"])
    parser.add_argument("destination", type=Path)
    parser.add_argument("source", type=Path, nargs="?")
    args = parser.parse_args()
    if (args.action == "undo") != (args.source is None):
        parser.error("Supply an XLSX only for preview or commit")
    try:
        run(**vars(args))
    except (
        ValueError,
        OSError,
        BadZipFile,
        ParseError,
        KeyError,
        IndexError,
        InvalidOperation,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
