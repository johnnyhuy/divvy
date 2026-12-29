"""Parse and validate a trades CSV before it reaches the CGT engine.

Validation lives here so invalid rows can be reported with line numbers.
Successful parses are handed to ``cgt.load_trades`` so Decimal conversion
and trade shaping stay in the existing calculator.
"""
from __future__ import annotations

import csv
import io
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from cgt import load_trades

REQUIRED_COLUMNS = (
    "code",
    "market",
    "name",
    "date",
    "type",
    "qty",
    "price",
    "currency",
    "brokerage",
    "brokerage_currency",
    "fx_rate",
)
VALID_TYPES = ("Buy", "Sell", "Split", "Adjustment")
MAX_CSV_BYTES = 2 * 1024 * 1024


class CsvImportError(Exception):
    """Raised when a CSV cannot be imported. ``errors`` lists row problems."""

    def __init__(self, message, errors=None):
        super().__init__(message)
        self.message = message
        self.errors = errors or []


def _strip_bom(text):
    if text.startswith("\ufeff"):
        return text[1:]
    return text


def _cell(row, key):
    value = row.get(key)
    if value is None:
        return ""
    return str(value).strip()


def _parse_decimal(raw, field, line, errors, allow_empty=False):
    if raw == "":
        if allow_empty:
            return None
        errors.append({"line": line, "field": field, "message": f"{field} is required"})
        return None
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        errors.append(
            {"line": line, "field": field, "message": f"{field} must be a number, got {raw!r}"}
        )
        return None
    if not value.is_finite():
        errors.append(
            {
                "line": line,
                "field": field,
                "message": f"{field} must be a finite number, got {raw!r}",
            }
        )
        return None
    return value


def validate_csv_text(text):
    """Return ``(normalised_csv, errors)``.

    ``errors`` is a list of ``{line, field, message}`` dicts. Line 1 is the
    header. Data rows start at line 2. An empty error list means the CSV is
    structurally valid; it may still contain zero trade rows.
    """
    errors = []
    if text is None:
        return "", [{"line": 0, "field": "file", "message": "No CSV content was provided"}]
    if not isinstance(text, str):
        return "", [{"line": 0, "field": "file", "message": "CSV content must be text"}]
    if len(text.encode("utf-8")) > MAX_CSV_BYTES:
        return "", [
            {
                "line": 0,
                "field": "file",
                "message": f"CSV is larger than the {MAX_CSV_BYTES} byte local limit",
            }
        ]

    text = _strip_bom(text).replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return "", [{"line": 0, "field": "file", "message": "CSV file is empty"}]

    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return "", [{"line": 1, "field": "header", "message": "CSV header row is missing"}]

    headers = [((h or "").strip()) for h in reader.fieldnames]
    missing = [col for col in REQUIRED_COLUMNS if col not in headers]
    if missing:
        errors.append(
            {
                "line": 1,
                "field": "header",
                "message": "Missing required columns: " + ", ".join(missing),
            }
        )
        return "", errors

    normalised_rows = []
    for index, raw_row in enumerate(reader, start=2):
        if raw_row is None:
            continue
        row = {(k or "").strip(): (v if v is not None else "") for k, v in raw_row.items()}
        if not any(_cell(row, col) for col in REQUIRED_COLUMNS):
            continue
        line_errors_before = len(errors)

        code = _cell(row, "code")
        market = _cell(row, "market")
        name = _cell(row, "name")
        date_raw = _cell(row, "date")
        trade_type = _cell(row, "type")
        qty_raw = _cell(row, "qty")
        price_raw = _cell(row, "price")
        currency = _cell(row, "currency")
        brokerage_raw = _cell(row, "brokerage")
        brokerage_currency = _cell(row, "brokerage_currency")
        fx_raw = _cell(row, "fx_rate")

        if not code:
            errors.append({"line": index, "field": "code", "message": "code is required"})
        if not market:
            errors.append({"line": index, "field": "market", "message": "market is required"})
        if not date_raw:
            errors.append({"line": index, "field": "date", "message": "date is required"})
        else:
            try:
                date.fromisoformat(date_raw)
            except ValueError:
                errors.append(
                    {
                        "line": index,
                        "field": "date",
                        "message": f"date must be YYYY-MM-DD, got {date_raw!r}",
                    }
                )
        if trade_type not in VALID_TYPES:
            errors.append(
                {
                    "line": index,
                    "field": "type",
                    "message": (
                        f"type must be one of {', '.join(VALID_TYPES)}, got {trade_type!r}"
                    ),
                }
            )

        qty = _parse_decimal(qty_raw, "qty", index, errors)
        price = _parse_decimal(
            price_raw, "price", index, errors, allow_empty=(trade_type == "Split")
        )
        brokerage = _parse_decimal(
            brokerage_raw, "brokerage", index, errors, allow_empty=True
        )
        fx = _parse_decimal(fx_raw, "fx_rate", index, errors, allow_empty=True)

        if not currency:
            errors.append({"line": index, "field": "currency", "message": "currency is required"})
        if brokerage is not None and brokerage != 0 and not brokerage_currency:
            errors.append(
                {
                    "line": index,
                    "field": "brokerage_currency",
                    "message": "brokerage_currency is required when brokerage is non-zero",
                }
            )

        if brokerage is not None and brokerage < 0:
            errors.append(
                {
                    "line": index,
                    "field": "brokerage",
                    "message": "brokerage cannot be negative",
                }
            )
        if price is not None and trade_type in ("Buy", "Sell") and price < 0:
            errors.append(
                {"line": index, "field": "price", "message": "price cannot be negative"}
            )

        if trade_type in ("Buy", "Sell"):
            if qty is not None and qty == 0:
                errors.append(
                    {"line": index, "field": "qty", "message": "qty must be non-zero for Buy/Sell"}
                )
            if trade_type == "Buy" and qty is not None and qty < 0:
                errors.append(
                    {"line": index, "field": "qty", "message": "Buy qty must be positive"}
                )
            needs_fx = currency != "AUD" or (
                brokerage is not None
                and brokerage != 0
                and brokerage_currency == "USD"
            )
            if needs_fx and fx is None:
                errors.append(
                    {
                        "line": index,
                        "field": "fx_rate",
                        "message": (
                            "fx_rate is required for non-AUD Buy/Sell so AUD amounts "
                            "are not guessed"
                        ),
                    }
                )
            elif fx is not None and fx <= 0:
                errors.append(
                    {
                        "line": index,
                        "field": "fx_rate",
                        "message": "fx_rate must be positive",
                    }
                )
        elif trade_type == "Split":
            if qty is not None and qty <= 0:
                errors.append(
                    {"line": index, "field": "qty", "message": "qty must be positive for Split"}
                )
        elif trade_type == "Adjustment" and qty is not None and qty != 0:
            errors.append(
                {
                    "line": index,
                    "field": "qty",
                    "message": "Adjustment rows must use qty 0",
                }
            )

        if len(errors) == line_errors_before:
            normalised_rows.append(
                {
                    "code": code,
                    "market": market,
                    "name": name,
                    "date": date_raw,
                    "type": trade_type,
                    "qty": qty_raw,
                    "price": price_raw,
                    "currency": currency,
                    "brokerage": brokerage_raw if brokerage_raw else "0",
                    "brokerage_currency": brokerage_currency or "AUD",
                    "fx_rate": fx_raw,
                }
            )

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(REQUIRED_COLUMNS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(normalised_rows)
    return output.getvalue(), errors


def load_trades_from_csv_text(text):
    """Validate CSV text, then load trades through ``cgt.load_trades``.

    The temporary file is created outside the repository and deleted before
    this function returns. Raises ``CsvImportError`` when validation fails.
    """
    normalised, errors = validate_csv_text(text)
    if errors:
        raise CsvImportError("CSV import failed validation", errors)

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".csv",
            prefix="divvy-import-",
            delete=False,
        ) as handle:
            handle.write(normalised)
            tmp_path = handle.name
        return load_trades(tmp_path)
    except CsvImportError:
        raise
    except Exception as exc:
        raise CsvImportError(
            "CSV passed validation but the calculator could not load it",
            [{"line": 0, "field": "file", "message": str(exc)}],
        ) from exc
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
