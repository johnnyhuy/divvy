"""Local CSV import for CommSec, SelfWealth, Pearler and generic mapped files."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
from datetime import date, datetime
from decimal import InvalidOperation
from pathlib import Path

from divvy_ui.csv_import import REQUIRED_COLUMNS, validate_csv_text
from divvy_ui.stake import encode, identity, number, replace

FORMATS = ("auto", "commsec", "selfwealth", "pearler", "generic", "divvy")
BUY_SIDES = {"b", "buy", "bought", "purchase", "buytrade"}
SELL_SIDES = {"s", "sell", "sold", "sale", "selltrade"}
SKIP_SIDES = {
    "transferin",
    "transferout",
    "dividend",
    "deposit",
    "withdrawal",
    "interest",
    "fee",
}

ALIASES = {
    "date": (
        "date",
        "tradedate",
        "transactiondate",
        "confirmationdate",
        "contractdate",
    ),
    "type": (
        "type",
        "side",
        "action",
        "buysell",
        "tradetype",
        "transactiontype",
    ),
    "code": ("code", "symbol", "ticker", "security", "stockcode", "securitycode"),
    "name": ("name", "company", "securityname", "description"),
    "qty": ("qty", "quantity", "units", "shares", "noofshares"),
    "price": (
        "price",
        "unitprice",
        "averageprice",
        "shareprice",
        "tradeprice",
        "pricepershare",
    ),
    "currency": ("currency", "tradecurrency"),
    "market": ("market", "exchange"),
    "brokerage": (
        "brokerage",
        "brokeragefee",
        "brokerageincgst",
        "brokeragegst",
        "fees",
        "fee",
        "commission",
        "totalfees",
    ),
    "brokerage_currency": ("brokeragecurrency", "feecurrency", "feescurrency"),
    "fx_rate": ("fx", "fxrate", "exchangerate", "usdperaud"),
}

PRESETS = {
    "commsec": {
        "date": ("tradedate", "date"),
        "type": ("buysell", "type"),
        "code": ("security", "code"),
        "name": ("company",),
        "qty": ("units", "quantity"),
        "price": ("averageprice", "unitprice"),
        "brokerage": ("brokerageincgst", "brokeragegst", "brokerage"),
    },
    "selfwealth": {
        "date": ("tradedate",),
        "type": ("action",),
        "code": ("code",),
        "qty": ("units",),
        "price": ("averageprice",),
        "brokerage": ("brokerage",),
        "currency": ("currency",),
        "market": ("market", "exchange"),
        "fx_rate": ("fxrate", "fx"),
    },
    "pearler": {
        "date": ("tradedate",),
        "type": ("tradetype",),
        "code": ("symbol",),
        "qty": ("quantity",),
        "price": ("price",),
        "market": ("exchange",),
        "brokerage": ("brokeragefee",),
        "currency": ("currency",),
        "fx_rate": ("fxrate", "fx"),
    },
}


def label(value):
    return "".join(ch for ch in (value or "").lower() if ch.isalnum())


def parse_map(raw):
    mapping = {}
    if not raw:
        return mapping
    for part in raw.split(","):
        if not part.strip():
            continue
        if "=" not in part:
            raise ValueError(f"mapping entry must be field=Column, got {part!r}")
        field, column = part.split("=", 1)
        field = field.strip()
        column = column.strip()
        if field not in REQUIRED_COLUMNS:
            raise ValueError(f"unknown mapping field {field!r}")
        if not column:
            raise ValueError(f"mapping for {field} is empty")
        mapping[field] = column
    return mapping


def money(raw):
    text = (raw or "").strip().replace(",", "").replace("$", "")
    if text.endswith("%"):
        raise ValueError("percentage is not a money amount")
    return number(text)


def trade_date(raw):
    text = (raw or "").strip()
    if not text:
        raise ValueError("date is required")
    if "T" in text or " " in text:
        text = text.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text).date().isoformat()
        except ValueError:
            text = text.split()[0]
    if "/" in text:
        day, month, year = text.split("/")
        return date(int(year), int(month), int(day)).isoformat()
    return date.fromisoformat(text[:10]).isoformat()


def side_of(raw):
    token = label(raw)
    if token in BUY_SIDES:
        return "Buy"
    if token in SELL_SIDES:
        return "Sell"
    if token in SKIP_SIDES or not token:
        return None
    raise ValueError(f"unknown trade side {raw!r}")


def read_rows(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise ValueError("CSV file is empty")
    header_index = 0
    for index, row in enumerate(rows[:12]):
        labels = {label(cell) for cell in row}
        if labels & {"tradedate", "date", "code", "symbol", "security"}:
            header_index = index
            break
    headers = rows[header_index]
    if len({label(h) for h in headers if h}) != len([h for h in headers if h]):
        raise ValueError("CSV header has duplicate column names")
    body = []
    for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        padded = row + [""] * (len(headers) - len(row))
        body.append((offset, dict(zip(headers, padded[: len(headers)]))))
    return headers, body


def detect_format(headers):
    labels = {label(h) for h in headers}
    if set(REQUIRED_COLUMNS) <= set(headers):
        return "divvy"
    matches = []
    if {"tradedate", "buysell", "security", "units"} <= labels or (
        {"code", "date", "type", "quantity"} <= labels
        and labels & {"unitprice", "averageprice"}
        and labels & {"brokeragegst", "brokerageincgst", "brokerage"}
    ):
        matches.append("commsec")
    if {"tradedate", "action", "code", "units", "averageprice"} <= labels:
        matches.append("selfwealth")
    if {"tradedate", "tradetype", "symbol", "quantity", "price"} <= labels:
        matches.append("pearler")
    if len(matches) > 1:
        raise ValueError("CSV matches more than one broker format; pass --format")
    if matches:
        return matches[0]
    return "generic"


def column_index(headers):
    index = {}
    for header in headers:
        key = label(header)
        if key and key not in index:
            index[key] = header
        if header not in index:
            index[header] = header
    return index


def resolve_mapping(fmt, headers, user_map):
    lookup = column_index(headers)
    resolved = {}
    if fmt == "divvy":
        return {field: field for field in REQUIRED_COLUMNS if field in headers}

    preset = PRESETS.get(fmt, {})
    for field, aliases in ALIASES.items():
        if field in user_map:
            column = user_map[field]
            if column not in headers and label(column) not in lookup:
                raise ValueError(f"mapped column {column!r} is not in the CSV header")
            resolved[field] = lookup.get(column, lookup.get(label(column)))
            continue
        candidates = preset.get(field, ()) + aliases
        for alias in candidates:
            if alias in lookup:
                resolved[field] = lookup[alias]
                break
            if label(alias) in lookup:
                resolved[field] = lookup[label(alias)]
                break
    missing = [field for field in ("date", "type", "code", "qty", "price") if field not in resolved]
    if missing:
        raise ValueError(
            "CSV is missing required columns: "
            + ", ".join(missing)
            + ". Pass --map field=Column for a generic file."
        )
    if "brokerage" not in resolved:
        raise ValueError(
            "CSV is missing a brokerage column. Missing fees are never assumed to be zero."
        )
    return resolved


def cell(row, mapping, field):
    column = mapping.get(field)
    if not column:
        return ""
    return (row.get(column) or "").strip()


def default_market_currency(fmt, market, currency):
    market = (market or "").upper()
    currency = (currency or "").upper()
    if market in {"ASX", "AX", "AU"}:
        market = "ASX"
        currency = currency or "AUD"
    elif market in {"US", "USA", "NASDAQ", "NYSE", "NYSEARCA"}:
        currency = currency or "USD"
        if market in {"US", "USA"}:
            market = "US"
    elif not market:
        if fmt in {"commsec", "selfwealth"} and not currency:
            market, currency = "ASX", "AUD"
        elif currency == "USD":
            market = "US"
        elif currency in {"", "AUD"}:
            market, currency = "ASX", currency or "AUD"
    if not currency:
        currency = {"ASX": "AUD", "US": "USD", "NASDAQ": "USD", "NYSE": "USD"}.get(
            market, ""
        )
    return market, currency


def trades(path, fmt="auto", user_map=None, default_fx=None, default_currency=None):
    headers, rows = read_rows(path)
    detected = detect_format(headers) if fmt == "auto" else fmt
    if detected not in FORMATS or detected == "auto":
        raise ValueError(f"unknown format {detected!r}")
    mapping = resolve_mapping(detected, headers, user_map or {})
    if detected == "divvy":
        text = Path(path).read_text(encoding="utf-8-sig")
        normalised, errors = validate_csv_text(text)
        if errors:
            raise ValueError("; ".join(error["message"] for error in errors))
        reader = csv.DictReader(io.StringIO(normalised))
        for index, row in enumerate(reader, start=2):
            yield f"row {index}", {key: (row.get(key) or "").strip() for key in REQUIRED_COLUMNS}
        return

    for line, raw in rows:
        location = f"row {line}"
        try:
            side = side_of(cell(raw, mapping, "type"))
        except ValueError as exc:
            raise ValueError(f"{location}: {exc}") from exc
        if side is None:
            if any(raw.values()):
                print(f"{location}: skipped non-trade or unknown activity")
            continue
        market, currency = default_market_currency(
            detected,
            cell(raw, mapping, "market"),
            cell(raw, mapping, "currency") or (default_currency or ""),
        )
        brokerage_currency = (
            cell(raw, mapping, "brokerage_currency") or currency
        ).upper()
        fx = cell(raw, mapping, "fx_rate")
        if not fx and default_fx and currency != "AUD":
            fx = default_fx
        row = {
            "code": cell(raw, mapping, "code").upper(),
            "market": market,
            "name": cell(raw, mapping, "name"),
            "date": cell(raw, mapping, "date"),
            "type": side,
            "qty": cell(raw, mapping, "qty"),
            "price": cell(raw, mapping, "price"),
            "currency": currency,
            "brokerage": cell(raw, mapping, "brokerage"),
            "brokerage_currency": brokerage_currency,
            "fx_rate": fx or ("1" if currency == "AUD" else ""),
        }
        yield location, row


def preview(
    source,
    original,
    fmt="auto",
    user_map=None,
    default_fx=None,
    default_currency=None,
):
    text = original.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    fields = reader.fieldnames or list(REQUIRED_COLUMNS)
    if original and (
        validate_csv_text(text)[1] or not set(REQUIRED_COLUMNS) <= set(fields)
    ):
        raise ValueError("Invalid destination CSV")
    seen = {identity(row): row for row in reader if row["type"] in ("Buy", "Sell")}
    pending = []
    errors = []
    count = 0
    for location, row in trades(
        source, fmt, user_map, default_fx, default_currency
    ):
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
            if not row["code"]:
                raise ValueError("code is required")
            if row["currency"] not in ("AUD", "USD") or row[
                "brokerage_currency"
            ] not in ("AUD", "USD"):
                raise ValueError("unknown trade or fee currency")
            if not fee:
                raise ValueError("missing fees")
            fee_value = money(fee)
            if fee_value < 0:
                raise ValueError("negative fees")
            row["brokerage"] = str(fee_value)
            row["date"] = trade_date(row["date"])
            qty = money(row["qty"])
            price = money(row["price"])
            if price <= 0:
                raise ValueError("price must be positive")
            row["price"] = str(price)
            if row["type"] == "Sell":
                row["qty"] = str(-abs(qty))
            else:
                if qty <= 0:
                    raise ValueError("Buy qty must be positive")
                row["qty"] = str(qty)
            if row["currency"] != "AUD" or (
                fee_value and row["brokerage_currency"] != "AUD"
            ):
                if not row.get("fx_rate"):
                    raise ValueError("fx_rate is required for non-AUD amounts")
                if money(row["fx_rate"]) <= 0:
                    raise ValueError("fx_rate must be positive")
            _, issues = validate_csv_text(encode([row], REQUIRED_COLUMNS, True))
            if issues:
                raise ValueError(", ".join(error["message"] for error in issues))
            key = identity(row)
            if key in seen:
                old = seen[key]
                if (
                    number(old["brokerage"] or "0") != fee_value
                    or old["brokerage_currency"] != row["brokerage_currency"]
                    or (old.get("fx_rate", "") and number(old["fx_rate"]))
                    != (row.get("fx_rate") and number(row["fx_rate"]))
                ):
                    raise ValueError("duplicate with conflicting fees or FX")
                print("duplicate skipped")
                continue
            seen[key] = row
            pending.append(row)
        except (ValueError, InvalidOperation) as exc:
            errors.append(f"{location}: {exc}")
    if not count:
        raise ValueError("No recognised trades")
    if errors:
        raise ValueError("\n".join(errors))
    print(len(pending), "new trades")
    if not pending:
        return original
    separator = b"\n" if original and not original.endswith((b"\n", b"\r")) else b""
    return original + separator + encode(pending, fields, not original).encode()


def run(
    action,
    destination,
    source=None,
    fmt="auto",
    mapping=None,
    fx=None,
    currency=None,
):
    destination = Path(destination)
    if destination.suffix.lower() != ".csv" or destination.is_symlink():
        raise ValueError("Choose a regular CSV destination")
    receipt = destination.with_suffix(".csv.broker-undo")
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
    after = preview(
        source,
        before,
        fmt=fmt,
        user_map=parse_map(mapping) if isinstance(mapping, str) else mapping,
        default_fx=fx,
        default_currency=currency,
    )
    if action == "commit" and after != before:
        length = str(len(before)) if exists else "new"
        replace(receipt, f"{hashlib.sha256(after).hexdigest()} {length}".encode())
        replace(destination, after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "commit", "undo"])
    parser.add_argument("destination", type=Path)
    parser.add_argument("source", type=Path, nargs="?")
    parser.add_argument("--format", choices=FORMATS, default="auto")
    parser.add_argument(
        "--map",
        dest="mapping",
        help="Generic column map, e.g. date=Trade Date,code=Symbol,type=Side,qty=Qty,price=Price,brokerage=Fee",
    )
    parser.add_argument(
        "--fx",
        help="USD per AUD applied only when a non-AUD row has no FX column",
    )
    parser.add_argument(
        "--currency",
        help="Trade currency when the file has no currency column",
    )
    args = parser.parse_args()
    if (args.action == "undo") != (args.source is None):
        parser.error("Supply a CSV only for preview or commit")
    try:
        run(
            args.action,
            args.destination,
            args.source,
            fmt=args.format,
            mapping=args.mapping,
            fx=args.fx,
            currency=args.currency,
        )
    except (ValueError, OSError, KeyError, InvalidOperation) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
