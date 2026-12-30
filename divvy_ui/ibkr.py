"""Import AUD-base IBKR Activity Flex exports. Cash stays outside the CGT ledger."""

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date
from decimal import Decimal, DecimalException
from pathlib import Path
from xml.etree import ElementTree as ET

from divvy_ui.csv_import import REQUIRED_COLUMNS, validate_csv_text
from divvy_ui.stake import encode, identity, replace

CASH = (
    "date",
    "type",
    "code",
    "description",
    "amount",
    "currency",
    "fx_to_aud",
    "transaction_id",
)


def label(key):
    return re.sub("[^a-z0-9]", "", key.lower())


def records(source):
    text = source.read_text(encoding="utf-8-sig").strip()
    if text.startswith("<"):
        if "<!DOCTYPE" in text:
            raise ValueError("Unexpected XML document type")
        for node in ET.fromstring(text).iter():
            tag = node.tag.split("}")[-1]
            if tag in ("Trade", "CashTransaction"):
                yield tag, {label(k): v.strip() for k, v in node.items()}
        return

    fields = None
    for cells in csv.reader(io.StringIO(text), strict=True):
        if not any(cells):
            continue
        if cells[0] in ("BOF", "BOS", "EOS", "EOF"):
            fields = None
            continue
        keys = list(map(label, cells))
        if "buysell" in keys or {"amount", "type"} <= set(keys):
            fields = keys
            if len(set(fields)) != len(fields):
                raise ValueError("Duplicate CSV columns")
            continue
        if not fields or len(fields) != len(cells):
            raise ValueError("Expected Flex header and matching columns")
        yield (
            "Trade" if "buysell" in fields else "CashTransaction",
            dict(zip(fields, map(str.strip, cells))),
        )


def number(raw, field):
    try:
        value = Decimal(raw)
    except DecimalException:
        raise ValueError(f"Missing or invalid {field}") from None
    if not value.is_finite():
        raise ValueError(f"Invalid {field}")
    return value


def convert(tag, row):
    currency = (row.get("currency") or row.get("currencyprimary", "")).upper()
    if not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("Invalid currency")
    if row.get("basecurrency", "AUD").upper() != "AUD":
        raise ValueError("FX requires AUD base currency")
    raw = row.get("fxratetobase", "")
    fx = number(raw, "FX") if raw or currency != "AUD" else Decimal(1)
    if fx <= 0 or (currency == "AUD" and fx != 1):
        raise ValueError("Invalid FX")
    stamp = row.get("tradedate") or row.get("datetime") or row.get("date", "")
    raw_day = re.split("[; T]", stamp)[0]
    if re.fullmatch(r"[0-9]{8}", raw_day):
        raw_day = f"{raw_day[:4]}-{raw_day[4:6]}-{raw_day[6:]}"
    day = date.fromisoformat(raw_day).isoformat()
    code = row.get("symbol", "").upper()
    description = row.get("description", "")
    tid = row.get("transactionid", "")
    if tag == "CashTransaction":
        if not row.get("type"):
            raise ValueError("Missing cash type")
        return {
            "date": day,
            "type": row["type"],
            "code": code,
            "description": description,
            "amount": number(row.get("amount", ""), "amount"),
            "currency": currency,
            "fx_to_aud": fx,
            "transaction_id": tid,
        }

    if row.get("assetcategory", "STK").upper() not in ("STK", "STOCK", "STOCKS"):
        raise ValueError("Only stock trades supported")
    side = row.get("buysell", "").title()
    qty = abs(number(row.get("quantity", ""), "quantity"))
    price = number(row.get("tradeprice", ""), "price")
    market = (row.get("listingexchange") or row.get("exchange", "")).upper()
    if not code or not market or side not in ("Buy", "Sell") or not qty or price <= 0:
        raise ValueError("Invalid stock trade")
    fee = abs(number(row.get("ibcommission", row.get("commission", "")), "fees"))
    unit = row.get("ibcommissioncurrency", row.get("commissioncurrency", "")).upper()
    if unit not in (currency, "AUD"):
        raise ValueError("Missing fee currency or unsupported fee FX")
    if "fees" in row:
        if row.get("feescurrency", unit).upper() != unit:
            raise ValueError("Conflicting fee currencies")
        fee += abs(number(row["fees"], "fees"))
    if currency not in ("AUD", "USD"):
        price *= fx
        if unit == currency:
            fee *= fx
        currency = unit = "AUD"
    return {
        "code": code,
        "market": market,
        "name": description,
        "date": day,
        "type": side,
        "qty": qty if side == "Buy" else -qty,
        "price": price,
        "currency": currency,
        "brokerage": fee,
        "brokerage_currency": unit,
        "fx_rate": 1 / fx if currency == "USD" else "",
        "ibkr_id": row.get("tradeid") or tid,
    }


def append(original, rows, cash):
    if not rows:
        return original
    text = original.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), strict=True)
    required = CASH if cash else REQUIRED_COLUMNS
    fields = reader.fieldnames or (CASH if cash else (*REQUIRED_COLUMNS, "ibkr_id"))
    if not set(required) <= set(fields) or (
        original and not cash and validate_csv_text(text)[1]
    ):
        raise ValueError("Invalid destination CSV")
    seen = {}
    pending = []
    for existing, batch in ((True, reader), (False, rows)):
        for row in batch:
            if not cash and row["type"] not in ("Buy", "Sell"):
                continue
            if cash:
                key = tuple(row[k] for k in CASH[:4]) + (
                    Decimal(row["amount"]),
                    row["currency"],
                )
                details = (Decimal(row["fx_to_aud"]),)
                ref = row["transaction_id"]
            else:
                key = identity({k: str(v) for k, v in row.items()})
                details = (
                    Decimal(row["brokerage"] or "0"),
                    row["brokerage_currency"],
                    Decimal(row["fx_rate"] or "1"),
                )
                ref = row.get("ibkr_id")
                if "ibkr_id" not in fields:
                    row.pop("ibkr_id", None)
                    ref = None
            match = ("id", ref) if ref else key
            if not existing and match in seen:
                if seen[match] != (key, details):
                    raise ValueError("Conflicting duplicate transaction, fees or FX")
                print("duplicate skipped")
                continue
            seen[match] = (key, details)
            if not existing:
                pending.append(row)
    print(len(pending), "new cash transactions" if cash else "new trades")
    if not pending:
        return original
    sep = b"\n" if original and not original.endswith((b"\n", b"\r")) else b""
    return original + sep + encode(pending, fields, not original).encode()


def preview(source, original, cash_original=b""):
    trades, cash = [], []
    for index, (tag, raw) in enumerate(records(source), 1):
        try:
            row = convert(tag, raw)
        except (ValueError, DecimalException) as exc:
            raise ValueError(f"{tag} {index}: {exc}") from exc
        print(
            row["date"],
            row["type"],
            row["code"],
            row["currency"],
            row.get("amount", row.get("qty")),
            "FX to AUD",
            raw.get("fxratetobase") or "n/a",
            "fees",
            row.get("brokerage", "n/a"),
            row.get("brokerage_currency", ""),
        )
        (trades if tag == "Trade" else cash).append(row)
    if not trades and not cash:
        raise ValueError("No recognised Flex records")
    return append(original, trades, False), append(cash_original, cash, True)


def restore(path, data):
    if data is None:
        path.unlink(missing_ok=True)
    else:
        replace(path, data)


def run(action, destination, source=None):
    receipt = destination.with_suffix(".csv.ibkr-undo")
    paths = (destination, destination.with_suffix(".cash.csv"))
    if destination.suffix.lower() != ".csv" or any(
        p.is_symlink() or (p.exists() and not p.is_file()) for p in (*paths, receipt)
    ):
        raise ValueError("Choose regular CSV destinations")
    before = [p.read_bytes() if p.exists() else None for p in paths]
    if action == "undo":
        after = list(before)
        for i, (digest, size) in enumerate(json.loads(receipt.read_text())):
            if digest is None:
                continue
            if before[i] is None or hashlib.sha256(before[i]).hexdigest() != digest:
                raise ValueError("CSV changed since commit, refusing undo")
            after[i] = None if size is None else before[i][:size]
    else:
        if source.resolve() in [p.resolve() for p in (*paths, receipt)]:
            raise ValueError("Source must differ from destinations")
        after = preview(source, *(data or b"" for data in before))
        if action != "commit":
            return
        after = [new or old for old, new in zip(before, after)]
    changes = [i for i in range(2) if before[i] != after[i]]
    if not changes:
        return
    written = []
    try:
        for i in changes:
            restore(paths[i], after[i])
            written.append(i)
        if action == "undo":
            receipt.unlink()
        else:
            entries = [
                (
                    hashlib.sha256(after[i]).hexdigest(),
                    len(before[i]) if before[i] is not None else None,
                )
                if i in changes
                else (None, None)
                for i in range(2)
            ]
            replace(receipt, json.dumps(entries).encode())
    except OSError:
        for i in written:
            restore(paths[i], before[i])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "commit", "undo"])
    parser.add_argument("destination", type=Path)
    parser.add_argument("source", type=Path, nargs="?")
    args = parser.parse_args()
    if (args.action == "undo") != (args.source is None):
        parser.error("Supply a Flex export only for preview or commit")
    try:
        run(**vars(args))
    except (ValueError, OSError, ET.ParseError, csv.Error, DecimalException) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
