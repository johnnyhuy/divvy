"""Local CSV import for CommSec, SelfWealth, Pearler and generic mapped files."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path

from divvy_ui.csv_import import REQUIRED_COLUMNS, validate_csv_text
from divvy_ui.stake import encode, number, replace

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
TRADE_TYPES = ("Buy", "Sell")
US_MARKETS = {"US", "USA", "NASDAQ", "NYSE", "NYSEARCA"}
# A second reference the user confirmed for a fill that is already recorded.
ALIAS = "\x1f"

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
    # Identifies one fill. Order numbers are left out: partial fills share them.
    "reference": (
        "confirmationnumber",
        "reference",
        "tradeid",
        "transactionid",
        "tradereference",
        "contractnotenumber",
    ),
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
        if field not in ALIASES:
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
            text = datetime.fromisoformat(text).date().isoformat()
        except ValueError:
            text = text.split()[0]
    if "/" in text:
        day, month, year = text.split("/")
        if len(year) != 4:
            raise ValueError(f"ambiguous year in {raw!r}; use a four-digit year")
        value = date(int(year), int(month), int(day))
    else:
        value = date.fromisoformat(text[:10])
    if value.year < 1900:
        raise ValueError(f"implausible year in {raw!r}; use a four-digit year")
    return value.isoformat()


def side_of(raw):
    token = label(raw)
    if token in BUY_SIDES:
        return "Buy"
    if token in SELL_SIDES:
        return "Sell"
    if token in SKIP_SIDES:
        return None
    if not token:
        raise ValueError("buy/sell side is blank")
    if "split" in token:
        raise ValueError(
            "Split rows are not supported in broker files; add the split to the ledger"
        )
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
        if len(row) != len(headers) or any(
            value and not header for header, value in zip(headers, row)
        ):
            raise ValueError(
                f"row {offset}: expected {len(headers)} columns, found {len(row)}; "
                "the columns may be shifted (quote values that contain the delimiter)"
            )
        body.append((offset, dict(zip(headers, row))))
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


def split_suspects(path, fmt="auto", user_map=None):
    """Rows where an unquoted thousands separator may have shifted the columns.

    "1,250.00" with a trailing field missing keeps the column count, so it shows
    up only as a short integer followed by exactly three digits.
    """
    first = Path(path).read_text(encoding="utf-8-sig").partition("\n")[0]
    headers, rows = read_rows(path)
    detected = detect_format(headers) if fmt == "auto" else fmt
    if detected == "divvy" or "," not in first:
        return {}
    mapping = resolve_mapping(detected, headers, user_map or {})
    numeric = {
        mapping[field]: field
        for field in ("qty", "price", "brokerage", "fx_rate")
        if field in mapping
    }
    suspects = {}
    for line, raw in rows:
        for left, right in pairwise(headers):
            if left not in numeric or right not in numeric:
                continue
            head = raw[left].lstrip("$-")
            tail = raw[right]
            tail_pattern = r"\d{3}" if numeric[left] == "qty" else r"\d{3}(\.\d*)?"
            if re.fullmatch(r"\d{1,3}", head) and re.fullmatch(tail_pattern, tail):
                suspects[line] = (
                    f"{left} {raw[left]!r} then {right} {tail!r} may be one number "
                    "split by an unquoted thousands separator"
                )
                break
    return suspects


def trades(
    path, fmt="auto", user_map=None, default_fx=None, default_currency=None, say=print
):
    headers, rows = read_rows(path)
    detected = detect_format(headers) if fmt == "auto" else fmt
    if detected not in FORMATS or detected == "auto":
        raise ValueError(f"unknown format {detected!r}")
    mapping = resolve_mapping(detected, headers, user_map or {})
    if detected == "divvy":
        _, errors = validate_csv_text(Path(path).read_text(encoding="utf-8-sig"))
        if errors:
            raise ValueError("; ".join(error["message"] for error in errors))
        for line, raw in rows:
            row = {key: (raw.get(key) or "").strip() for key in REQUIRED_COLUMNS}
            if not any(row.values()):
                continue
            # A blank fee stays blank so a Buy or Sell is refused, not zeroed.
            row["brokerage_currency"] = row["brokerage_currency"] or "AUD"
            yield f"row {line}", row, "", None
        return

    for line, raw in rows:
        location = f"row {line}"
        try:
            side = side_of(cell(raw, mapping, "type"))
        except ValueError as exc:
            raise ValueError(f"{location}: {exc}") from exc
        if side is None:
            say(f"{location}: skipped non-trade activity")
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
        yield location, row, cell(raw, mapping, "reference"), tuple(raw.values())


def plain(value):
    return format(value.normalize(), "f")


def trade_key(row):
    market = row["market"].upper()
    qty = number(row["qty"])
    if row["type"] in TRADE_TYPES:
        qty = abs(qty)
    return "|".join(
        (
            row["code"].upper(),
            "US" if market in US_MARKETS else market,
            row["date"],
            row["type"],
            plain(qty),
            plain(number(row["price"])) if row["price"] else "",
            row["currency"].upper(),
        )
    )


def terms(row):
    """Fees and FX, with the spellings that mean the same thing made equal."""
    fee = number(row["brokerage"] or "0")
    fee_currency = (row["brokerage_currency"] or "AUD") if fee else ""
    fx = number(row["fx_rate"]) if row.get("fx_rate") else None
    if fx is None and row["currency"].upper() == "AUD" and fee_currency != "USD":
        fx = Decimal(1)
    return fee, fee_currency, fx


def match_fills(fills, held, known, decisions=None, questions=None, say=print):
    """Split the file fills of one trade into new ones and ones already held.

    ``held`` is the terms of each matching ledger row and ``known`` the broker
    references already recorded against them; ``known`` is updated in place.
    A fill whose unrecorded reference matches a held row could be that row
    under another reference, or a second execution. It is neither booked nor
    dropped until ``decisions`` says ``new`` or ``same``.
    """
    decisions = decisions or {}
    questions = [] if questions is None else questions
    if not held:
        known.clear()
    claimed = sum(not ref.startswith(ALIAS) for ref in known)
    if len(held) < claimed and any(fill[2] in known for fill in fills):
        raise ValueError(
            "ambiguous: the ledger holds fewer of these fills than were imported; "
            "remove the rest too, or import to a new ledger"
        )
    pool = list(held)
    unmatched = []
    forced = []
    ordered = sorted(
        fills,
        key=lambda item: 0 if item[2] in known else 1 if ALIAS + item[2] in known else 2,
    )
    for fill in ordered:
        location, row, ref = fill
        mine = terms(row)
        if ref and ALIAS + ref in known:
            if mine in pool:
                pool.remove(mine)
            say("duplicate skipped")
            continue
        recorded = ref in known
        if ref and not recorded and mine in held:
            if mine not in pool:
                # The held row is already listed in this file under its own
                # reference, so this is a separate fill.
                unmatched.append(fill)
                continue
            answer = decisions.get(int(location.split()[1]))
            if answer == "same":
                pool.remove(mine)
                known.add(ALIAS + ref if claimed >= len(held) else ref)
                claimed = min(claimed + 1, len(held))
                say("duplicate skipped")
            elif answer == "new":
                known.add(ref)
                claimed += 1
                forced.append(fill)
            else:
                questions.append(
                    {
                        "row": int(location.split()[1]),
                        "choices": ["new", "same"],
                        "reason": f"the ledger already holds this trade, but not under "
                        f"reference {ref!r}",
                    }
                )
            continue
        if (recorded or not ref) and mine in pool:
            pool.remove(mine)
            say("duplicate skipped")
        else:
            unmatched.append(fill)
    new = list(forced)
    for fill in unmatched:
        ref = fill[2]
        if ref in known or (pool and (not ref or len(held) > claimed)):
            raise ValueError("duplicate with conflicting fees or FX")
        if ref:
            known.add(ref)
        new.append(fill)
    return new


def us_market(row, labels):
    """Keep one code under one US market label, or cgt.py would split holdings."""
    market = row["market"].upper()
    if market not in US_MARKETS:
        return row["market"]
    seen = labels.setdefault(row["code"].upper(), set())
    if not seen:
        seen.add(row["market"])
    if len(seen) > 1:
        raise ValueError(
            f"ambiguous market: the ledger holds {row['code']} under "
            + " and ".join(sorted(seen))
            + "; use one label first"
        )
    return next(iter(seen))


def preview(
    source,
    original,
    fmt="auto",
    user_map=None,
    default_fx=None,
    default_currency=None,
    refs=None,
    decisions=None,
    report=None,
    say=print,
):
    """Return the ledger bytes after importing ``source``; write nothing.

    ``report``, if given, is filled with ``rows`` and unanswered ``questions``;
    otherwise an unanswered question is an error.
    """
    refs = {} if refs is None else refs
    decisions = decisions or {}
    questions = []
    status = {}
    text = original.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    fields = reader.fieldnames or list(REQUIRED_COLUMNS)
    if original and (
        validate_csv_text(text)[1] or not set(REQUIRED_COLUMNS) <= set(fields)
    ):
        raise ValueError("Invalid destination CSV")
    held = {}
    labels = {}
    for row in reader:
        held.setdefault(trade_key(row), []).append(terms(row))
        if row["market"].upper() in US_MARKETS:
            labels.setdefault(row["code"].upper(), set()).add(row["market"])
    groups = {}
    lines = {}
    errors = []
    count = 0
    suspects = None
    for location, row, ref, line in trades(
        source, fmt, user_map, default_fx, default_currency, say
    ):
        count += 1
        if suspects is None:
            suspects = split_suspects(source, fmt, user_map) if line else {}
        number_ = int(location.split()[1])
        status[number_] = {**row, "row": number_, "status": "duplicate"}
        if number_ in suspects:
            answer = decisions.get(number_)
            if answer == "reject":
                status[number_]["status"] = "rejected"
                continue
            if answer != "separate":
                status[number_]["status"] = "undecided"
                questions.append(
                    {
                        "row": number_,
                        "choices": ["separate", "reject"],
                        "reason": suspects[number_],
                    }
                )
                continue
        fee = row.get("brokerage", "")
        fx = row.get("fx_rate", "")
        say(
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
            is_trade = row["type"] in TRADE_TYPES
            if not row["code"]:
                raise ValueError("code is required")
            if row["currency"] not in ("AUD", "USD") or row[
                "brokerage_currency"
            ] not in ("AUD", "USD"):
                raise ValueError("unknown trade or fee currency")
            if is_trade and not fee:
                raise ValueError("missing fees")
            fee_value = money(fee) if fee else Decimal(0)
            if fee_value < 0:
                raise ValueError("negative fees")
            row["brokerage"] = str(fee_value) if fee else ""
            row["date"] = trade_date(row["date"])
            if is_trade:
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
            key = trade_key(row)
            if ref and (key, ref) in lines:
                if lines[key, ref] != line:
                    raise ValueError(
                        f"ambiguous: reference {ref!r} is on two different rows"
                    )
                say("duplicate skipped (repeated line)")
                continue
            fills = groups.setdefault(key, [])
            # Every row of a Divvy ledger is its own fill. In a broker file only
            # a reference separates two fills from one row listed twice.
            if line is not None and fills and not (ref and all(f[2] for f in fills)):
                raise ValueError(
                    f"ambiguous: same trade as {fills[0][0]} and no reference tells "
                    "them apart (map a unique id with --map reference=Column)"
                )
            lines[key, ref] = line
            fills.append((location, row, ref))
        except (ValueError, InvalidOperation) as exc:
            errors.append(f"{location}: {exc}")
    if not count:
        raise ValueError("No recognised trades")
    added = set()
    for key, fills in groups.items():
        known = set(refs.get(key, ()))
        try:
            added.update(
                f[0]
                for f in match_fills(
                    fills, held.get(key, []), known, decisions, questions, say
                )
            )
        except ValueError as exc:
            errors.append(f"{fills[0][0]}: {exc}")
        if known:
            refs[key] = sorted(known)
        else:
            refs.pop(key, None)
    pending = []
    ordered = sorted(
        (f for fills in groups.values() for f in fills if f[0] in added),
        key=lambda fill: int(fill[0].split()[1]),
    )
    for location, row, _ in ordered:
        try:
            market = us_market(row, labels)
        except ValueError as exc:
            errors.append(f"{location}: {exc}")
            continue
        if market != row["market"]:
            say(f"{location}: recorded as market {market} to match {row['code']}")
            row["market"] = market
        pending.append(row)
        status[int(location.split()[1])] = {
            **row,
            "row": int(location.split()[1]),
            "status": "new",
        }
    if errors:
        raise ValueError("\n".join(errors))
    for question in questions:
        status[question["row"]]["status"] = "undecided"
    if report is not None:
        report["rows"] = [status[key] for key in sorted(status)]
        report["questions"] = sorted(questions, key=lambda item: item["row"])
    elif questions:
        raise ValueError(
            "\n".join(
                f"row {q['row']}: ambiguous: {q['reason']}; "
                f"decide with --decide {q['row']}={'|'.join(q['choices'])}"
                for q in questions
            )
        )
    say(len(pending), "new trades")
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
    decisions=None,
):
    destination = Path(destination)
    if destination.suffix.lower() != ".csv" or destination.is_symlink():
        raise ValueError("Choose a regular CSV destination")
    receipt = destination.with_suffix(".csv.broker-undo")
    memory = destination.with_suffix(".csv.broker-refs")
    remembered = memory.read_bytes() if memory.exists() else None
    exists = destination.exists()
    before = destination.read_bytes() if exists else b""
    if action == "undo":
        digest, length, previous = receipt.read_text().split()
        if hashlib.sha256(before).hexdigest() != digest:
            raise ValueError("CSV changed since commit, refusing undo")
        if length == "new":
            destination.unlink()
        else:
            replace(destination, before[: int(length)])
        if previous == "-":
            memory.unlink(missing_ok=True)
        else:
            replace(memory, bytes.fromhex(previous))
        receipt.unlink()
        return
    refs = json.loads(remembered) if remembered else {}
    loaded = dict(refs)
    after = preview(
        source,
        before,
        fmt=fmt,
        user_map=parse_map(mapping) if isinstance(mapping, str) else mapping,
        default_fx=fx,
        default_currency=currency,
        refs=refs,
        decisions=decisions,
    )
    if action != "commit":
        return
    if after != before:
        length = str(len(before)) if exists else "new"
        previous = "-" if remembered is None else remembered.hex()
        digest = hashlib.sha256(after).hexdigest()
        replace(receipt, f"{digest} {length} {previous}".encode())
        replace(destination, after)
    if refs != loaded:
        replace(memory, json.dumps(refs, indent=1, sort_keys=True).encode())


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
    parser.add_argument(
        "--decide",
        action="append",
        default=[],
        metavar="ROW=ANSWER",
        help="Answer an ambiguous row: new, same, separate or reject (repeatable)",
    )
    args = parser.parse_args()
    decisions = {}
    for item in args.decide:
        row, _, answer = item.partition("=")
        if not row.isdigit() or answer not in ("new", "same", "separate", "reject"):
            parser.error("--decide takes ROW=new|same|separate|reject")
        decisions[int(row)] = answer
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
            decisions=decisions,
        )
    except (ValueError, OSError, KeyError, InvalidOperation) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
