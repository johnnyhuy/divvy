"""User-mapped Sharesight-style trade and taxable income XLSX migration.

Clean-room, file-first local importer and CLI for migrating trade and taxable
income spreadsheets (.xlsx) into Divvy's trades CSV and income register CSV.

- Never requests account access, credentials, or network calls.
- Uses explicit user column/sheet/section mappings or clean-room public header
  defaults, never proprietary schemas.
- Supports preview, strict currency/FX/fee validation, duplicate detection,
  counts and amounts reconciliation, atomic commit, and guarded undo.
- Uses Decimal arithmetic only, with ROUND_HALF_UP cent rounding matching
  ``cgt.py`` and ``income.py``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from cgt import AmountError, D, aud_amount, money_round, read_xlsx
from divvy_ui.csv_import import (
    REQUIRED_COLUMNS as TRADE_FIELDS,
)
from divvy_ui.csv_import import (
    load_trades_from_csv_text,
    validate_csv_text,
)
from income import (
    COMPONENTS as INCOME_COMPONENTS,
)
from income import (
    FIELDS as INCOME_FIELDS,
)
from income import (
    INCOME as INCOME_TAXABLE_FIELDS,
)
from income import (
    attribution_year,
    income_report,
)

UNDO_SUFFIX = ".sharesight-undo"
UNDO_VERSION = 1

TRADE_CANONICAL_COLUMNS = (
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

INCOME_CANONICAL_COLUMNS = (
    "code",
    "kind",
    "ex_date",
    "pay_date",
    "statement_fy",
    "franked",
    "unfranked",
    "franking_credit",
    "foreign_income",
    "other_income",
    "fito",
    "tfn_withheld",
    "currency",
    "fx_rate",
)

DEFAULT_TRADE_ALIASES: dict[str, tuple[str, ...]] = {
    "code": ("code", "symbol", "ticker", "securitycode", "stockcode", "instrument"),
    "market": ("market", "exchange", "marketcode", "exchangecode"),
    "name": ("name", "securityname", "company", "companyname", "holding"),
    "date": ("date", "tradedate", "transactiondate", "activitydate", "settlementdate"),
    "type": (
        "type",
        "tradetype",
        "transactiontype",
        "activitytype",
        "side",
        "action",
        "transaction",
    ),
    "qty": ("qty", "quantity", "units", "shares", "noofshares", "volume"),
    "price": ("price", "unitprice", "shareprice", "pricepershare", "tradeprice"),
    "currency": ("currency", "tradecurrency", "pricecurrency", "instrumentcurrency"),
    "brokerage": (
        "brokerage",
        "fees",
        "fee",
        "commission",
        "totalfees",
        "brokeragefees",
    ),
    "brokerage_currency": (
        "brokeragecurrency",
        "feecurrency",
        "feescurrency",
        "commissioncurrency",
    ),
    "fx_rate": (
        "fx",
        "fxrate",
        "exchangerate",
        "exchrate",
        "usdperaud",
        "foreignperaud",
    ),
}

DEFAULT_INCOME_ALIASES: dict[str, tuple[str, ...]] = {
    "code": ("code", "symbol", "ticker", "holding", "securitycode", "instrument"),
    "kind": ("kind", "incometype", "category", "incomecategory", "classification"),
    "ex_date": ("exdate", "exdividenddate", "exdivdate"),
    "pay_date": ("paydate", "datepaid", "paymentdate", "paiddate", "date"),
    "statement_fy": (
        "statementfy",
        "financialyear",
        "taxyear",
        "fy",
        "attributionfy",
        "incomeyear",
    ),
    "franked": ("franked", "frankedamount", "frankeddividend", "frankedincome"),
    "unfranked": (
        "unfranked",
        "unfrankedamount",
        "unfrankeddividend",
        "unfrankedincome",
    ),
    "franking_credit": (
        "frankingcredit",
        "frankingcredits",
        "imputationcredit",
        "imputationcredits",
    ),
    "foreign_income": (
        "foreignincome",
        "foreignsourceincome",
        "grossforeignincome",
        "overseasincome",
    ),
    "other_income": (
        "otherincome",
        "othertrustincome",
        "otherassessableincome",
        "ordinarytrustincome",
        "nonprimaryproductionincome",
    ),
    "fito": (
        "fito",
        "foreignincometaxoffset",
        "foreigntaxpaid",
        "foreigntaxwithheld",
        "foreignwithholdingtax",
    ),
    "tfn_withheld": (
        "tfnwithheld",
        "tfnwithholding",
        "tfnabnwithholding",
        "tfntaxwithheld",
    ),
    "currency": ("currency", "incomecurrency", "paymentcurrency"),
    "fx_rate": ("fx", "fxrate", "exchangerate", "exchrate", "foreignperaud"),
}

DEFAULT_TRADE_TYPES: dict[str, str] = {
    "buy": "Buy",
    "bought": "Buy",
    "purchase": "Buy",
    "sell": "Sell",
    "sold": "Sell",
    "sale": "Sell",
    "split": "Split",
    "stocksplit": "Split",
    "sharesplit": "Split",
    "adjustment": "Adjustment",
    "costbaseadjustment": "Adjustment",
    "amitadjustment": "Adjustment",
}

DEFAULT_SKIP_TRADE_TYPES = frozenset(
    {
        "dividend",
        "distribution",
        "cash",
        "cashdeposit",
        "cashwithdrawal",
        "deposit",
        "withdrawal",
        "interest",
        "openingbalance",
        "transfer",
        "returnofcapital",
    }
)

DEFAULT_INCOME_KINDS: dict[str, str] = {
    "dividend": "dividend",
    "dividends": "dividend",
    "div": "dividend",
    "nontrust": "dividend",
    "nontrustincome": "dividend",
    "localdividend": "dividend",
    "localdividends": "dividend",
    "foreigndividend": "dividend",
    "foreigndividends": "dividend",
    "foreignincome": "dividend",
    "distribution": "distribution",
    "distributions": "distribution",
    "dist": "distribution",
    "trust": "distribution",
    "trustincome": "distribution",
    "trustdistribution": "distribution",
    "trustdistributions": "distribution",
    "managedfund": "distribution",
    "managedfunddistribution": "distribution",
    "amit": "distribution",
    "etfdistribution": "distribution",
}

DEFAULT_INCOME_SECTIONS: dict[str, str] = {
    "nontrustincome": "dividend",
    "dividends": "dividend",
    "localdividends": "dividend",
    "foreigndividends": "dividend",
    "foreignincome": "dividend",
    "trustincome": "distribution",
    "distributions": "distribution",
    "trustdistributions": "distribution",
    "managedfunddistributions": "distribution",
}

SUMMARY_LABELS = frozenset({"total", "totals", "subtotal", "grandtotal"})

US_MARKETS = frozenset({"US", "USA", "NASDAQ", "NYSE", "AMEX", "ARCA"})
AU_MARKETS = frozenset({"ASX", "CXA", "AU", "AUS"})
SUPPORTED_EQUITY_CURRENCIES = frozenset({"AUD", "USD"})
SUPPORTED_FEE_CURRENCIES = frozenset({"AUD", "USD"})
KNOWN_CURRENCY_UNITS = frozenset(
    {"AUD", "USD", "NZD", "GBP", "EUR", "CAD", "JPY", "HKD", "SGD", "CHF"}
)

TRADE_MAPPING_KEYS = frozenset(
    {
        "kind",
        "sheet",
        "sheets",
        "columns",
        "defaults",
        "type_map",
        "skip_types",
        "fx_convention",
    }
)
INCOME_MAPPING_KEYS = frozenset(
    {
        "kind",
        "sheet",
        "sheets",
        "columns",
        "defaults",
        "sections",
        "kind_map",
        "fx_convention",
    }
)

TRADE_ALLOWED_DEFAULTS = frozenset(
    {"market", "currency", "brokerage_currency", "name"}
)
INCOME_ALLOWED_DEFAULTS = frozenset({"currency", "kind", "statement_fy"})
FX_CONVENTIONS = frozenset({"foreign_per_aud", "aud_per_foreign"})

_UNIT_SUFFIX_RE = re.compile(r"^(.*?)(?:\s*\(([A-Za-z]{3})\)|\s+([A-Za-z]{3}))$")
_NUMBER_COMMA_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
_DMY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[T\s].*)?$")
_NAMED_MONTH_RE = re.compile(r"^(\d{1,2})[\s-]+([A-Za-z]{3,9})[\s-]+(\d{4})$")
_MONTH_MAP = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_ZERO_CENT = Decimal("0.00")


class MigrationError(ValueError):
    """Raised when spreadsheet migration fails validation or safety checks."""

    def __init__(self, message: str, errors: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.message = message
        self.errors = errors or []


def normalise_label(value: Any) -> str:
    """Normalise header/type/section labels to lowercase alphanumeric text."""
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def format_decimal(value: Decimal) -> str:
    """Format a finite Decimal as a plain base-10 string without scientific notation."""
    if value == 0:
        return "0"
    normalised = value.normalize()
    text = format(normalised, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def format_cents(value: Decimal) -> str:
    """Format a Decimal quantized to cents with ROUND_HALF_UP."""
    return f"{money_round(value):.2f}"


def parse_decimal(raw: Any, field: str = "value") -> Decimal:
    """Parse a finite Decimal from spreadsheet text, rejecting floats and bad format."""
    if isinstance(raw, (bool, float)):
        raise AmountError(f"{field} cannot be {type(raw).__name__}")
    text = str(raw if raw is not None else "").strip()
    if not text:
        raise ValueError(f"{field} is required")
    if "," in text:
        if not _NUMBER_COMMA_RE.match(text):
            raise ValueError(f"{field} is not a valid number: {raw!r}")
        text = text.replace(",", "")
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} is not a valid number: {raw!r}") from exc
    if not value.is_finite():
        raise ValueError(f"{field} must be a finite number: {raw!r}")
    return value


def parse_spreadsheet_date(raw: Any, field: str = "date") -> str:
    """Parse ISO, DD/MM/YYYY, named-month, or Excel 1900 serial dates to YYYY-MM-DD."""
    text = str(raw if raw is not None else "").strip()
    if not text:
        raise ValueError(f"{field} is required")
    if re.fullmatch(r"\d{1,5}(?:\.\d+)?", text):
        serial = int(Decimal(text))
        if not 1 <= serial <= 100000:
            raise ValueError(f"{field} serial out of range: {raw!r}")
        return (date(1899, 12, 30) + timedelta(days=serial)).isoformat()
    iso_match = _ISO_PREFIX_RE.match(text)
    if iso_match:
        return date.fromisoformat(iso_match.group(1)).isoformat()
    dmy_match = _DMY_RE.match(text)
    if dmy_match:
        day, month, year = map(int, dmy_match.groups())
        return date(year, month, day).isoformat()
    named_match = _NAMED_MONTH_RE.match(text)
    if named_match:
        day_s, month_name, year_s = named_match.groups()
        month = _MONTH_MAP.get(month_name.lower())
        if month is not None:
            return date(int(year_s), month, int(day_s)).isoformat()
    raise ValueError(f"{field} must be a valid date, got {raw!r}")


def _extract_header_unit(header: str) -> tuple[str, str | None]:
    """Split an optional trailing ISO currency unit like ``Price (USD)``."""
    stripped = (header or "").strip()
    match = _UNIT_SUFFIX_RE.match(stripped)
    if not match:
        return stripped, None
    base = match.group(1).strip()
    unit = (match.group(2) or match.group(3) or "").upper()
    if not base or unit not in KNOWN_CURRENCY_UNITS:
        return stripped, None
    return base, unit


def _validate_statement_fy(raw: Any) -> str:
    text = str(raw if raw is not None else "").strip()
    if re.fullmatch(r"\d{4}(?:\.0+)?", text):
        text = text.split(".", 1)[0]
    if len(text) != 4 or not text.isdecimal() or not 1000 <= int(text) <= 9999:
        raise ValueError(f"statement_fy must be a four-digit year, got {raw!r}")
    return text


def _validate_fx_rate(raw: Any, fx_convention: str, field: str = "fx_rate") -> Decimal:
    rate = parse_decimal(raw, field)
    if rate <= 0:
        raise ValueError(f"{field} must be positive, got {raw!r}")
    if fx_convention == "aud_per_foreign":
        return Decimal(1) / rate
    return rate


def load_mapping(
    kind: str,
    *,
    mapping_path: Path | None = None,
    mapping: dict[str, Any] | None = None,
    sheets: list[str] | None = None,
    col_overrides: list[str] | None = None,
    section_overrides: list[str] | None = None,
    statement_fy: str | None = None,
    fx_convention: str | None = None,
) -> dict[str, Any]:
    """Load, merge, and validate a user mapping configuration."""
    if kind not in ("trades", "income"):
        raise MigrationError(f"Unsupported migration kind: {kind!r}")

    if mapping_path is not None and mapping is not None:
        raise MigrationError("Pass either mapping_path or mapping, not both")

    raw_map: dict[str, Any] = {}
    if mapping_path is not None:
        try:
            loaded = json.loads(Path(mapping_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MigrationError(f"Cannot read mapping file {mapping_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise MigrationError("Mapping file must contain a JSON object")
        raw_map = dict(loaded)
    elif mapping is not None:
        if not isinstance(mapping, dict):
            raise MigrationError("Mapping must be a dict")
        raw_map = dict(mapping)

    allowed_keys = TRADE_MAPPING_KEYS if kind == "trades" else INCOME_MAPPING_KEYS
    unknown_keys = sorted(set(raw_map) - allowed_keys)
    if unknown_keys:
        raise MigrationError(
            f"Unknown mapping keys for {kind}: {', '.join(unknown_keys)}"
        )

    if "kind" in raw_map and raw_map["kind"] != kind:
        raise MigrationError(
            f"Mapping kind {raw_map['kind']!r} does not match requested kind {kind!r}"
        )

    canonical_fields = (
        TRADE_CANONICAL_COLUMNS if kind == "trades" else INCOME_CANONICAL_COLUMNS
    )
    allowed_defaults = (
        TRADE_ALLOWED_DEFAULTS if kind == "trades" else INCOME_ALLOWED_DEFAULTS
    )

    # Sheets selection
    selected_sheets: list[str] = []
    if raw_map.get("sheet") and raw_map.get("sheets"):
        raise MigrationError("Specify either 'sheet' or 'sheets' in mapping, not both")
    if raw_map.get("sheet"):
        if not isinstance(raw_map["sheet"], str) or not raw_map["sheet"].strip():
            raise MigrationError("Mapping 'sheet' must be a non-empty string")
        selected_sheets = [raw_map["sheet"].strip()]
    elif raw_map.get("sheets"):
        if not isinstance(raw_map["sheets"], list) or not all(
            isinstance(s, str) and s.strip() for s in raw_map["sheets"]
        ):
            raise MigrationError("Mapping 'sheets' must be a list of non-empty strings")
        selected_sheets = [s.strip() for s in raw_map["sheets"]]
    if sheets:
        selected_sheets = [s.strip() for s in sheets if s and s.strip()]

    # Columns mapping
    columns: dict[str, list[str]] = {}
    raw_columns = raw_map.get("columns") or {}
    if not isinstance(raw_columns, dict):
        raise MigrationError("Mapping 'columns' must be an object")
    for field, header in raw_columns.items():
        if field not in canonical_fields:
            raise MigrationError(
                f"Unknown {kind} column mapping {field!r}; expected one of: "
                + ", ".join(canonical_fields)
            )
        if isinstance(header, str) and header.strip():
            columns[field] = [header.strip()]
        elif (
            isinstance(header, list)
            and header
            and all(isinstance(h, str) and h.strip() for h in header)
        ):
            columns[field] = [h.strip() for h in header]
        else:
            raise MigrationError(
                f"Column mapping for {field!r} must be a non-empty string or list"
            )

    for item in col_overrides or []:
        if "=" not in item:
            raise MigrationError(
                f"Invalid --col override {item!r}; expected canonical=Header"
            )
        field, header = item.split("=", 1)
        field, header = field.strip(), header.strip()
        if field not in canonical_fields:
            raise MigrationError(
                f"Unknown --col field {field!r}; expected one of: "
                + ", ".join(canonical_fields)
            )
        if not header:
            raise MigrationError(f"Empty header in --col override for {field!r}")
        columns[field] = [header]

    # Defaults
    defaults: dict[str, str] = {}
    raw_defaults = raw_map.get("defaults") or {}
    if not isinstance(raw_defaults, dict):
        raise MigrationError("Mapping 'defaults' must be an object")
    for key, val in raw_defaults.items():
        if key not in allowed_defaults:
            raise MigrationError(
                f"Unsupported default {key!r} for {kind}; allowed: "
                + ", ".join(sorted(allowed_defaults))
            )
        if val is None or str(val).strip() == "":
            continue
        defaults[key] = str(val).strip()

    if statement_fy is not None:
        if kind != "income":
            raise MigrationError("--statement-fy is only valid for income migration")
        defaults["statement_fy"] = _validate_statement_fy(statement_fy)
    elif "statement_fy" in defaults:
        defaults["statement_fy"] = _validate_statement_fy(defaults["statement_fy"])

    if kind == "income" and "kind" in defaults:
        norm_kind = DEFAULT_INCOME_KINDS.get(normalise_label(defaults["kind"]))
        if norm_kind not in ("dividend", "distribution"):
            raise MigrationError(
                f"defaults.kind must be 'dividend' or 'distribution', got {defaults['kind']!r}"
            )
        defaults["kind"] = norm_kind

    # FX convention
    resolved_fx = fx_convention or raw_map.get("fx_convention") or "foreign_per_aud"
    if resolved_fx not in FX_CONVENTIONS:
        raise MigrationError(
            f"Unsupported fx_convention {resolved_fx!r}; expected one of: "
            + ", ".join(sorted(FX_CONVENTIONS))
        )

    config: dict[str, Any] = {
        "kind": kind,
        "sheets": selected_sheets,
        "columns": columns,
        "defaults": defaults,
        "fx_convention": resolved_fx,
    }

    if kind == "trades":
        type_map = dict(DEFAULT_TRADE_TYPES)
        raw_type_map = raw_map.get("type_map") or {}
        if not isinstance(raw_type_map, dict):
            raise MigrationError("Mapping 'type_map' must be an object")
        for src_label, target in raw_type_map.items():
            if target not in ("Buy", "Sell", "Split", "Adjustment"):
                raise MigrationError(
                    f"Invalid type_map target {target!r} for {src_label!r}"
                )
            type_map[normalise_label(src_label)] = target
        raw_skip = raw_map.get("skip_types") or []
        if not isinstance(raw_skip, list) or not all(
            isinstance(x, str) for x in raw_skip
        ):
            raise MigrationError("Mapping 'skip_types' must be a list of strings")
        skip_types = set(DEFAULT_SKIP_TRADE_TYPES) | {
            normalise_label(x) for x in raw_skip if x.strip()
        }
        config["type_map"] = type_map
        config["skip_types"] = skip_types
    else:
        sections = dict(DEFAULT_INCOME_SECTIONS)
        raw_sections = raw_map.get("sections") or {}
        if not isinstance(raw_sections, dict):
            raise MigrationError("Mapping 'sections' must be an object")
        for sec_label, target in raw_sections.items():
            if target not in ("dividend", "distribution"):
                raise MigrationError(
                    f"Invalid section target {target!r} for {sec_label!r}; "
                    "expected 'dividend' or 'distribution'"
                )
            sections[normalise_label(sec_label)] = target
        for item in section_overrides or []:
            if "=" not in item:
                raise MigrationError(
                    f"Invalid --section override {item!r}; expected Label=dividend|distribution"
                )
            sec_label, target = item.split("=", 1)
            target = target.strip().lower()
            if target not in ("dividend", "distribution"):
                raise MigrationError(
                    f"Invalid --section target {target!r}; expected dividend or distribution"
                )
            sections[normalise_label(sec_label)] = target

        kind_map = dict(DEFAULT_INCOME_KINDS)
        raw_kind_map = raw_map.get("kind_map") or {}
        if not isinstance(raw_kind_map, dict):
            raise MigrationError("Mapping 'kind_map' must be an object")
        for k_label, target in raw_kind_map.items():
            if target not in ("dividend", "distribution"):
                raise MigrationError(
                    f"Invalid kind_map target {target!r} for {k_label!r}"
                )
            kind_map[normalise_label(k_label)] = target
        config["sections"] = sections
        config["kind_map"] = kind_map

    return config


def _match_headers(
    cells: list[Any],
    canonical_fields: tuple[str, ...],
    default_aliases: dict[str, tuple[str, ...]],
    user_columns: dict[str, list[str]],
    unit_eligible_fields: frozenset[str],
) -> tuple[dict[str, int], dict[str, str], list[str]]:
    """Match a candidate header row to canonical fields and optional header units.

    Returns ``(column_indices, column_units, missing_explicit_fields)``.
    Raises ``MigrationError`` on ambiguous column matches.
    """
    raw_headers = [str(c).strip() if c is not None else "" for c in cells]
    norm_full = [normalise_label(h) for h in raw_headers]
    base_and_unit = [_extract_header_unit(h) for h in raw_headers]
    norm_base = [normalise_label(b) for b, _ in base_and_unit]

    matched: dict[str, list[int]] = {}
    units: dict[str, str] = {}
    missing_explicit: list[str] = []

    for field in canonical_fields:
        explicit = field in user_columns
        targets = (
            tuple(normalise_label(h) for h in user_columns[field])
            if explicit
            else default_aliases.get(field, ())
        )
        target_bases = (
            tuple(normalise_label(_extract_header_unit(h)[0]) for h in user_columns[field])
            if explicit
            else targets
        )
        indices: list[int] = []
        for idx, (full_h, base_h, (_, unit)) in enumerate(
            zip(norm_full, norm_base, base_and_unit)
        ):
            if not full_h:
                continue
            if full_h in targets:
                indices.append(idx)
                if unit and field in unit_eligible_fields:
                    units[field] = unit
            elif (
                field in unit_eligible_fields
                and unit
                and base_h in target_bases
            ):
                indices.append(idx)
                units[field] = unit
        if len(indices) > 1:
            raise MigrationError(
                f"Ambiguous column match for {field!r}: columns "
                + ", ".join(repr(raw_headers[i]) for i in indices)
            )
        if indices:
            matched[field] = indices
        elif explicit:
            missing_explicit.append(field)

    column_indices = {field: idxs[0] for field, idxs in matched.items()}
    return column_indices, units, missing_explicit


def _is_row_blank(cells: list[Any]) -> bool:
    return not any(str(c).strip() for c in cells if c is not None)


def _is_summary_row(cells: list[Any], code_value: str = "") -> bool:
    if normalise_label(code_value) in SUMMARY_LABELS:
        return True
    for cell in cells:
        text = str(cell or "").strip()
        if text:
            return normalise_label(text) in SUMMARY_LABELS
    return False


def _detect_section_row(
    cells: list[Any], sections: dict[str, str]
) -> tuple[str, str] | None:
    """Return ``(raw_label, canonical_kind)`` when a row is a section heading."""
    non_empty = [str(c).strip() for c in cells if c is not None and str(c).strip()]
    if len(non_empty) != 1:
        return None
    label_norm = normalise_label(non_empty[0])
    if label_norm in sections:
        return non_empty[0], sections[label_norm]
    return None


def inspect_workbook(source: Path | io.BytesIO) -> dict[str, Any]:
    """Inspect an XLSX workbook and suggest clean-room user mappings."""
    sheets_data = read_xlsx(source)
    sheet_reports: list[dict[str, Any]] = []
    for name, rows in sheets_data.items():
        non_blank = [(idx, r) for idx, r in enumerate(rows, 1) if not _is_row_blank(r)]
        detected_kind = "unknown"
        header_row_num = None
        headers: list[str] = []
        suggested_columns: dict[str, str] = {}
        found_sections: dict[str, str] = {}

        for idx, cells in non_blank:
            sec = _detect_section_row(cells, DEFAULT_INCOME_SECTIONS)
            if sec:
                found_sections[sec[0]] = sec[1]

            if header_row_num is None:
                try:
                    t_cols, _, _ = _match_headers(
                        cells,
                        TRADE_CANONICAL_COLUMNS,
                        DEFAULT_TRADE_ALIASES,
                        {},
                        frozenset({"price", "brokerage"}),
                    )
                except MigrationError:
                    t_cols = {}
                if {"code", "date", "type", "qty"} <= set(t_cols):
                    detected_kind = "trades"
                    header_row_num = idx
                    headers = [str(c or "").strip() for c in cells]
                    suggested_columns = {
                        k: headers[i] for k, i in t_cols.items() if i < len(headers)
                    }
                    continue

                try:
                    i_cols, _, _ = _match_headers(
                        cells,
                        INCOME_CANONICAL_COLUMNS,
                        DEFAULT_INCOME_ALIASES,
                        {},
                        frozenset(INCOME_COMPONENTS),
                    )
                except MigrationError:
                    i_cols = {}
                if "code" in i_cols and (set(i_cols) & set(INCOME_COMPONENTS)):
                    detected_kind = "income"
                    header_row_num = idx
                    headers = [str(c or "").strip() for c in cells]
                    suggested_columns = {
                        k: headers[i] for k, i in i_cols.items() if i < len(headers)
                    }

        if header_row_num is None and non_blank:
            for idx, cells in non_blank:
                clean = [str(c or "").strip() for c in cells]
                if sum(1 for c in clean if c) >= 2:
                    header_row_num = idx
                    headers = clean
                    break

        suggestion: dict[str, Any] = {"sheet": name, "columns": suggested_columns}
        if detected_kind in ("trades", "income"):
            suggestion["kind"] = detected_kind
        if detected_kind == "income" and found_sections:
            suggestion["sections"] = found_sections

        sheet_reports.append(
            {
                "name": name,
                "non_blank_rows": len(non_blank),
                "detected_kind": detected_kind,
                "header_row": header_row_num,
                "headers": headers,
                "sections": found_sections,
                "suggested_mapping": suggestion,
            }
        )

    return {"sheets": sheet_reports}


def _select_sheets(
    sheets_data: dict[str, list[list[Any]]], requested: list[str]
) -> list[tuple[str, list[list[Any]]]]:
    if not requested:
        return list(sheets_data.items())
    missing = [name for name in requested if name not in sheets_data]
    if missing:
        available = ", ".join(sheets_data.keys()) or "(none)"
        raise MigrationError(
            f"Requested sheet(s) not found: {', '.join(missing)}. "
            f"Available sheets: {available}"
        )
    return [(name, sheets_data[name]) for name in requested]


def _encode_csv(
    rows: list[dict[str, str]], fields: list[str], include_header: bool
) -> str:
    stream = io.StringIO()
    writer = csv.DictWriter(
        stream,
        fieldnames=fields,
        lineterminator="\n",
        extrasaction="ignore",
        restval="",
    )
    if include_header:
        writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def _append_csv_bytes(
    original: bytes, new_rows: list[dict[str, str]], fields: list[str]
) -> bytes:
    if not new_rows:
        return original
    separator = b"\n" if original and not original.endswith((b"\n", b"\r")) else b""
    chunk = _encode_csv(new_rows, fields, include_header=not original).encode("utf-8")
    return original + separator + chunk


def _replace_atomic(path: Path, content: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(content)
        tmp_name = tmp.name
    try:
        os.replace(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def _check_destination_path(destination: Path) -> Path:
    if destination.suffix.lower() != ".csv" or destination.is_symlink():
        raise MigrationError("Destination must be a regular .csv file (not a symlink)")
    receipt = Path(f"{destination}{UNDO_SUFFIX}")
    if receipt.is_symlink():
        raise MigrationError("Undo receipt cannot be a symlink")
    return receipt


# ---------------------------------------------------------------------------
# Trades migration
# ---------------------------------------------------------------------------


def _trade_identity(row: dict[str, str]) -> tuple[Any, ...]:
    trade_type = row["type"]
    code = row["code"].upper()
    market = row["market"].upper()
    day = row["date"]
    if trade_type == "Split":
        return (code, market, day, "Split", parse_decimal(row["qty"], "qty"))
    if trade_type == "Adjustment":
        return (
            code,
            market,
            day,
            "Adjustment",
            parse_decimal(row["price"], "price"),
            row["currency"].upper(),
        )
    return (
        code,
        market,
        day,
        trade_type,
        abs(parse_decimal(row["qty"], "qty")),
        parse_decimal(row["price"], "price"),
        row["currency"].upper(),
    )


def _trade_fees_fx_signature(row: dict[str, str]) -> tuple[Decimal, str, Decimal | None]:
    brokerage = (
        parse_decimal(row["brokerage"], "brokerage")
        if row.get("brokerage", "").strip()
        else Decimal(0)
    )
    brokerage_currency = (row.get("brokerage_currency") or row.get("currency") or "AUD").upper()
    fx_raw = (row.get("fx_rate") or "").strip()
    fx_val = parse_decimal(fx_raw, "fx_rate") if fx_raw else None
    if (
        row["currency"].upper() == "AUD"
        and (brokerage == 0 or brokerage_currency == "AUD")
        and fx_val == Decimal(1)
    ):
        # Pure AUD trade: blank FX and FX=1 are economically equivalent.
        fx_val = None
    return (brokerage, brokerage_currency, fx_val)


def _summarise_trade_rows(rows: list[dict[str, str]]) -> dict[str, Any]:
    by_type: dict[str, int] = defaultdict(int)
    by_currency: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {
            "buy_principal": Decimal(0),
            "sell_principal": Decimal(0),
            "fees": Decimal(0),
        }
    )
    buy_cost_aud = Decimal(0)
    sell_proceeds_aud = Decimal(0)
    brokerage_aud = Decimal(0)
    adjustments_aud = Decimal(0)
    buy_qty = Decimal(0)
    sell_qty = Decimal(0)
    split_qty = Decimal(0)

    for row in rows:
        t_type = row["type"]
        by_type[t_type] += 1
        qty = abs(D(row["qty"]))
        currency = row["currency"].upper()
        brokerage = D(row.get("brokerage") or "0")
        b_cur = (row.get("brokerage_currency") or currency or "AUD").upper()
        fx_raw = (row.get("fx_rate") or "").strip()
        fx = D(fx_raw) if fx_raw else None

        if t_type == "Buy":
            price = D(row["price"])
            buy_qty += qty
            by_currency[currency]["buy_principal"] += qty * price
            by_currency[b_cur]["fees"] += brokerage
            buy_cost_aud += aud_amount(qty, price, currency, brokerage, b_cur, fx, True)
            brokerage_aud += brokerage / fx if b_cur == "USD" else brokerage
        elif t_type == "Sell":
            price = D(row["price"])
            sell_qty += qty
            by_currency[currency]["sell_principal"] += qty * price
            by_currency[b_cur]["fees"] += brokerage
            sell_proceeds_aud += aud_amount(
                qty, price, currency, brokerage, b_cur, fx, False
            )
            brokerage_aud += brokerage / fx if b_cur == "USD" else brokerage
        elif t_type == "Split":
            split_qty += qty
        elif t_type == "Adjustment":
            adjustments_aud += D(row["price"])

    return {
        "row_count": len(rows),
        "by_type": dict(sorted(by_type.items())),
        "quantities": {
            "buy_qty": format_decimal(buy_qty),
            "sell_qty": format_decimal(sell_qty),
            "split_qty": format_decimal(split_qty),
        },
        "by_currency": {
            cur: {k: format_cents(v) for k, v in vals.items()}
            for cur, vals in sorted(by_currency.items())
        },
        "aud": {
            "buy_cost_aud": format_cents(buy_cost_aud),
            "sell_proceeds_aud": format_cents(sell_proceeds_aud),
            "brokerage_aud": format_cents(brokerage_aud),
            "adjustments_aud": format_cents(adjustments_aud),
        },
    }


def _check_trade_workbook_totals(
    sheet: str,
    total_cells: list[Any],
    columns: dict[str, int],
    sheet_parsed_rows: list[dict[str, str]],
    raw_qty_sum: Decimal,
) -> dict[str, Any]:
    checks: dict[str, dict[str, str]] = {}
    status = "matched"
    for field, actual in (
        ("brokerage", sum((D(r["brokerage"]) for r in sheet_parsed_rows), Decimal(0))),
        ("qty", raw_qty_sum),
    ):
        idx = columns.get(field)
        if idx is None or idx >= len(total_cells):
            continue
        raw = str(total_cells[idx] or "").strip()
        if not raw:
            continue
        try:
            expected = parse_decimal(raw, field)
        except ValueError:
            continue
        delta = actual - expected
        if money_round(delta) != _ZERO_CENT:
            status = "mismatch"
        checks[field] = {
            "expected": format_decimal(expected),
            "actual": format_decimal(actual),
            "delta": format_decimal(delta),
        }
    return {
        "sheet": sheet,
        "status": status if checks else "not_numeric",
        "fields": checks,
    }


def _normalise_trade_row(
    location: str,
    raw_row: dict[str, str],
    units: dict[str, str],
    config: dict[str, Any],
) -> tuple[dict[str, str] | None, dict[str, Any] | None]:
    """Validate and normalise a single trade row.

    Returns ``(normalised_row, skipped_info)`` or raises ``ValueError``.
    """
    defaults = config["defaults"]
    type_map = config["type_map"]
    skip_types = config["skip_types"]
    fx_convention = config["fx_convention"]

    raw_type = raw_row.get("type", "").strip()
    norm_type = normalise_label(raw_type)
    if norm_type in skip_types:
        return None, {
            "location": location,
            "reason": f"non-trade activity ({raw_type})",
        }
    trade_type = type_map.get(norm_type)
    if trade_type is None:
        raise ValueError(f"unrecognised trade type {raw_type!r}")

    code = raw_row.get("code", "").strip().upper()
    if not code:
        raise ValueError("missing security code")

    market = (raw_row.get("market", "").strip() or defaults.get("market", "")).upper()
    if not market:
        raise ValueError("missing market/exchange")

    name = raw_row.get("name", "").strip() or defaults.get("name", "")
    iso_date = parse_spreadsheet_date(raw_row.get("date", ""), "date")

    # Resolve trade currency with strict header-unit conflict check.
    currency = raw_row.get("currency", "").strip().upper()
    price_unit = units.get("price")
    if price_unit:
        if currency and currency != price_unit:
            raise ValueError(
                f"currency column ({currency}) conflicts with price header unit ({price_unit})"
            )
        currency = price_unit
    if not currency:
        currency = defaults.get("currency", "").upper()
    if not currency and trade_type == "Split":
        currency = "AUD"
    if not currency:
        raise ValueError("missing trade currency")

    # Resolve brokerage currency with strict header-unit conflict check.
    b_cur = raw_row.get("brokerage_currency", "").strip().upper()
    fee_unit = units.get("brokerage")
    if fee_unit:
        if b_cur and b_cur != fee_unit:
            raise ValueError(
                f"brokerage_currency column ({b_cur}) conflicts with fee header unit ({fee_unit})"
            )
        b_cur = fee_unit
    if not b_cur:
        b_cur = defaults.get("brokerage_currency", "").upper()

    # Validate market/currency compatibility.
    is_crypto = market == "CRYPTO"
    if is_crypto:
        if currency not in ("AUD", code):
            raise ValueError(
                f"CRYPTO trade currency must be 'AUD' or coin code {code!r}, got {currency!r}"
            )
    else:
        if currency not in SUPPORTED_EQUITY_CURRENCIES:
            raise ValueError(
                f"unsupported trade currency {currency!r}; Divvy supports AUD, USD, or CRYPTO"
            )
        if market in AU_MARKETS and currency != "AUD":
            raise ValueError(f"currency {currency!r} conflicts with Australian market {market!r}")
        if market in US_MARKETS and currency != "USD":
            raise ValueError(f"currency {currency!r} conflicts with US market {market!r}")

    qty_val = parse_decimal(raw_row.get("qty", ""), "qty")

    if trade_type in ("Buy", "Sell"):
        if qty_val == 0:
            raise ValueError("qty must be non-zero for Buy/Sell")
        if trade_type == "Buy" and qty_val < 0:
            raise ValueError("Buy qty must be positive")
        stored_qty = -abs(qty_val) if trade_type == "Sell" else qty_val

        price_val = parse_decimal(raw_row.get("price", ""), "price")
        if price_val < 0:
            raise ValueError("price cannot be negative")
        if is_crypto and currency == code and price_val != Decimal(1):
            raise ValueError(
                f"CRYPTO trade priced in coin {code!r} requires price=1 with fx_rate=AUD per coin"
            )

        raw_fee = raw_row.get("brokerage", "").strip()
        if not raw_fee:
            raise ValueError("missing brokerage/fees (enter 0 explicitly if zero)")
        fee_val = parse_decimal(raw_fee, "brokerage")
        if fee_val < 0:
            raise ValueError("brokerage cannot be negative")

        if not b_cur:
            b_cur = "AUD" if is_crypto else currency
        if b_cur not in SUPPORTED_FEE_CURRENCIES:
            raise ValueError(
                f"unsupported brokerage_currency {b_cur!r}; expected AUD or USD"
            )
        if is_crypto and currency == code and b_cur != "AUD":
            raise ValueError(
                "CRYPTO trades quoted by coin FX require AUD brokerage_currency"
            )

        raw_fx = raw_row.get("fx_rate", "").strip()
        needs_fx = currency != "AUD" or (fee_val > 0 and b_cur == "USD")
        if needs_fx:
            if not raw_fx:
                raise ValueError(
                    f"missing fx_rate for {currency} trade / {b_cur} fees"
                )
            if is_crypto and currency == code:
                # For crypto, fx_rate is always AUD per coin.
                fx_val = parse_decimal(raw_fx, "fx_rate")
                if fx_val <= 0:
                    raise ValueError("fx_rate must be positive")
            else:
                fx_val = _validate_fx_rate(raw_fx, fx_convention, "fx_rate")
            fx_text = format_decimal(fx_val)
        else:
            if raw_fx:
                fx_val = _validate_fx_rate(raw_fx, fx_convention, "fx_rate")
                if fx_val != Decimal(1):
                    raise ValueError(
                        f"AUD trade with AUD fees cannot have non-1 fx_rate ({raw_fx!r})"
                    )
                fx_text = "1"
            else:
                fx_text = ""

        return (
            {
                "code": code,
                "market": market,
                "name": name,
                "date": iso_date,
                "type": trade_type,
                "qty": format_decimal(stored_qty),
                "price": format_decimal(price_val),
                "currency": currency,
                "brokerage": format_decimal(fee_val),
                "brokerage_currency": b_cur,
                "fx_rate": fx_text,
            },
            None,
        )

    if trade_type == "Split":
        if qty_val <= 0:
            raise ValueError("Split qty must be positive")
        raw_price = raw_row.get("price", "").strip()
        if raw_price and parse_decimal(raw_price, "price") != 0:
            raise ValueError("Split price must be blank or 0")
        raw_fee = raw_row.get("brokerage", "").strip()
        if raw_fee and parse_decimal(raw_fee, "brokerage") != 0:
            raise ValueError("Split brokerage must be 0")
        return (
            {
                "code": code,
                "market": market,
                "name": name,
                "date": iso_date,
                "type": "Split",
                "qty": format_decimal(qty_val),
                "price": "",
                "currency": currency,
                "brokerage": "0",
                "brokerage_currency": b_cur or "AUD",
                "fx_rate": "",
            },
            None,
        )

    # Adjustment
    if qty_val != 0:
        raise ValueError("Adjustment qty must be 0")
    if currency != "AUD":
        raise ValueError("Adjustment currency must be AUD")
    price_val = parse_decimal(raw_row.get("price", ""), "price")
    raw_fee = raw_row.get("brokerage", "").strip()
    if raw_fee and parse_decimal(raw_fee, "brokerage") != 0:
        raise ValueError("Adjustment brokerage must be 0")
    return (
        {
            "code": code,
            "market": market,
            "name": name,
            "date": iso_date,
            "type": "Adjustment",
            "qty": "0",
            "price": format_decimal(price_val),
            "currency": "AUD",
            "brokerage": "0",
            "brokerage_currency": "AUD",
            "fx_rate": "",
        },
        None,
    )


def preview_trades(
    source: Path | io.BytesIO,
    original: bytes = b"",
    *,
    config: dict[str, Any] | None = None,
    verify_totals: bool = False,
) -> dict[str, Any]:
    """Preview a trade XLSX migration without writing files.

    Returns a structured report containing ``after_bytes``, ``new_rows``,
    ``duplicate_rows``, ``skipped_rows``, ``reconciliation``, and ``errors``.
    Raises ``MigrationError`` if validation or duplicate-conflict errors occur.
    """
    cfg = config or load_mapping("trades")
    text = original.decode("utf-8-sig") if original else ""
    existing_rows: list[dict[str, str]] = []
    fields = list(TRADE_FIELDS)
    if original:
        _, csv_errors = validate_csv_text(text)
        if csv_errors:
            raise MigrationError(
                "Invalid existing destination trades CSV: "
                + "; ".join(e["message"] for e in csv_errors)
            )
        reader = csv.DictReader(io.StringIO(text))
        fields = list(reader.fieldnames or TRADE_FIELDS)
        for row in reader:
            clean = {k: (v or "").strip() for k, v in row.items() if k is not None}
            if any(clean.values()):
                existing_rows.append(clean)

    seen: dict[tuple[Any, ...], dict[str, str]] = {}
    for row in existing_rows:
        seen[_trade_identity(row)] = row

    sheets_data = read_xlsx(source)
    selected = _select_sheets(sheets_data, cfg["sheets"])

    total_data_rows = 0
    matched_sheets = 0
    missing_explicit_notes: list[str] = []
    parsed_rows: list[dict[str, str]] = []
    new_rows: list[dict[str, str]] = []
    duplicate_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    workbook_total_checks: list[dict[str, Any]] = []

    for sheet_name, rows in selected:
        columns: dict[str, int] | None = None
        units: dict[str, str] = {}
        sheet_parsed: list[dict[str, str]] = []
        sheet_raw_qty_sum = Decimal(0)
        sheet_total_row: list[Any] | None = None

        for row_idx, cells in enumerate(rows, 1):
            if _is_row_blank(cells):
                continue
            if columns is None:
                matched_cols, matched_units, missing_explicit = _match_headers(
                    cells,
                    TRADE_CANONICAL_COLUMNS,
                    DEFAULT_TRADE_ALIASES,
                    cfg["columns"],
                    frozenset({"price", "brokerage"}),
                )
                if {"code", "date", "type", "qty"} <= set(matched_cols) and not missing_explicit:
                    columns = matched_cols
                    units = matched_units
                    matched_sheets += 1
                    continue
                if missing_explicit and any(
                    k in matched_cols for k in ("code", "date", "type", "qty")
                ):
                    msg = (
                        f"Sheet {sheet_name!r} is missing user-mapped column(s): "
                        + ", ".join(missing_explicit)
                    )
                    if cfg["sheets"]:
                        raise MigrationError(msg)
                    missing_explicit_notes.append(msg)
                continue

            total_data_rows += 1
            location = f"{sheet_name} row {row_idx}"
            raw_row = {
                field: (str(cells[i]).strip() if i < len(cells) and cells[i] is not None else "")
                for field, i in columns.items()
            }
            if _is_summary_row(cells, raw_row.get("code", "")):
                sheet_total_row = cells
                skipped_rows.append(
                    {"location": location, "reason": "workbook summary/total row"}
                )
                continue

            try:
                norm_row, skip_info = _normalise_trade_row(location, raw_row, units, cfg)
                if skip_info is not None or norm_row is None:
                    if skip_info is not None:
                        skipped_rows.append(skip_info)
                    continue
                _, row_issues = validate_csv_text(_encode_csv([norm_row], list(TRADE_FIELDS), True))
                if row_issues:
                    raise ValueError("; ".join(i["message"] for i in row_issues))
                raw_qty_val = parse_decimal(raw_row.get("qty", "0"), "qty")
                key = _trade_identity(norm_row)
                if key in seen:
                    old = seen[key]
                    if _trade_fees_fx_signature(old) != _trade_fees_fx_signature(norm_row):
                        raise ValueError("duplicate trade with conflicting fees or FX")
                    parsed_rows.append(norm_row)
                    sheet_parsed.append(norm_row)
                    sheet_raw_qty_sum += raw_qty_val
                    duplicate_rows.append(
                        {"location": location, "row": norm_row, "reason": "exact duplicate"}
                    )
                    continue
                seen[key] = norm_row
                parsed_rows.append(norm_row)
                sheet_parsed.append(norm_row)
                sheet_raw_qty_sum += raw_qty_val
                new_rows.append(norm_row)
            except (ValueError, InvalidOperation, AmountError) as exc:
                errors.append({"location": location, "field": "row", "message": str(exc)})

        if columns is not None and sheet_total_row is not None:
            workbook_total_checks.append(
                _check_trade_workbook_totals(
                    sheet_name,
                    sheet_total_row,
                    columns,
                    sheet_parsed,
                    sheet_raw_qty_sum,
                )
            )

    if matched_sheets == 0:
        if missing_explicit_notes:
            raise MigrationError("; ".join(missing_explicit_notes))
        raise MigrationError(
            "No worksheet matched the trade headers/mapping "
            "(required columns: code, date, type, qty)"
        )
    if not parsed_rows and not errors:
        raise MigrationError("No trade rows were found in the matched worksheet(s)")

    if verify_totals:
        for check in workbook_total_checks:
            if check["status"] == "mismatch":
                errors.append(
                    {
                        "location": f"{check['sheet']} Total",
                        "field": "total",
                        "message": f"workbook Total row mismatch: {check['fields']}",
                    }
                )

    if errors:
        summary = "\n".join(f"{e['location']}: {e['message']}" for e in errors)
        raise MigrationError(summary, errors=errors)

    after_bytes = _append_csv_bytes(original, new_rows, fields)
    after_text = after_bytes.decode("utf-8-sig")
    if after_text.strip():
        # Round-trip verify with Divvy's CSV validator and cgt.load_trades.
        load_trades_from_csv_text(after_text)

    resulting_rows = existing_rows + new_rows
    existing_summary = _summarise_trade_rows(existing_rows)
    incoming_summary = _summarise_trade_rows(parsed_rows)
    new_summary = _summarise_trade_rows(new_rows)
    dup_summary = _summarise_trade_rows([d["row"] for d in duplicate_rows])
    resulting_summary = _summarise_trade_rows(resulting_rows)

    # Check exact AUD delta reconciliation (existing + new == resulting).
    delta_matches = all(
        money_round(D(existing_summary["aud"][k]) + D(new_summary["aud"][k]))
        == D(resulting_summary["aud"][k])
        for k in existing_summary["aud"]
    )

    reconciliation = {
        "kind": "trades",
        "counts": {
            "total_data_rows": total_data_rows,
            "parsed_rows": len(parsed_rows),
            "new_rows": len(new_rows),
            "duplicate_rows": len(duplicate_rows),
            "skipped_rows": len(skipped_rows),
            "error_rows": len(errors),
            "accounted_exact": total_data_rows
            == len(new_rows) + len(duplicate_rows) + len(skipped_rows) + len(errors),
            "existing_destination_rows": len(existing_rows),
            "resulting_destination_rows": len(resulting_rows),
        },
        "amounts": {
            "existing_destination": existing_summary,
            "incoming_all": incoming_summary,
            "new_batch": new_summary,
            "duplicates_skipped": dup_summary,
            "resulting_destination": resulting_summary,
            "destination_delta_matches": delta_matches,
        },
        "workbook_total_checks": workbook_total_checks,
    }

    return {
        "kind": "trades",
        "after_bytes": after_bytes,
        "new_rows": new_rows,
        "duplicate_rows": duplicate_rows,
        "skipped_rows": skipped_rows,
        "errors": errors,
        "reconciliation": reconciliation,
    }


# ---------------------------------------------------------------------------
# Taxable income migration
# ---------------------------------------------------------------------------


def _income_identity(row: dict[str, str]) -> tuple[str, str, str, str, str]:
    return (
        row["code"].upper(),
        row["kind"],
        row["ex_date"],
        row["pay_date"],
        row["statement_fy"],
    )


def _income_amounts_tuple(row: dict[str, str]) -> tuple[Decimal, ...]:
    return tuple(money_round(D(row.get(f) or "0")) for f in INCOME_COMPONENTS)


def _summarise_income_rows(rows: list[dict[str, str]]) -> dict[str, Any]:
    totals = dict.fromkeys(INCOME_COMPONENTS, Decimal("0.00"))
    by_kind: dict[str, int] = defaultdict(int)
    by_fy: dict[int, dict[str, Decimal]] = defaultdict(
        lambda: dict.fromkeys(INCOME_COMPONENTS, Decimal("0.00"))
    )

    for row in rows:
        by_kind[row["kind"]] += 1
        fy = attribution_year(row)
        for field in INCOME_COMPONENTS:
            val = money_round(D(row.get(field) or "0"))
            totals[field] += val
            by_fy[fy][field] += val

    totals_out = {k: format_cents(v) for k, v in totals.items()}
    totals_out["taxable_income"] = format_cents(
        sum((totals[k] for k in INCOME_TAXABLE_FIELDS), Decimal("0.00"))
    )

    by_fy_out: dict[str, dict[str, str]] = {}
    for fy in sorted(by_fy):
        fy_map = {k: format_cents(v) for k, v in by_fy[fy].items()}
        fy_map["taxable_income"] = format_cents(
            sum((by_fy[fy][k] for k in INCOME_TAXABLE_FIELDS), Decimal("0.00"))
        )
        by_fy_out[str(fy)] = fy_map

    return {
        "row_count": len(rows),
        "by_kind": dict(sorted(by_kind.items())),
        "totals": totals_out,
        "by_fy": by_fy_out,
    }


def _check_income_workbook_totals(
    sheet: str,
    section_label: str | None,
    total_cells: list[Any],
    columns: dict[str, int],
    parsed_entries: list[tuple[dict[str, str], dict[str, Decimal], str]],
) -> dict[str, Any]:
    currencies = {cur for _, _, cur in parsed_entries}
    if len(currencies) > 1:
        return {
            "sheet": sheet,
            "section": section_label or "",
            "status": "skipped_mixed_currency",
            "fields": {},
        }
    use_source_amounts = bool(currencies) and currencies != {"AUD"}
    checks: dict[str, dict[str, str]] = {}
    status = "matched"
    for field in INCOME_COMPONENTS:
        idx = columns.get(field)
        if idx is None or idx >= len(total_cells):
            continue
        raw = str(total_cells[idx] or "").strip()
        if not raw:
            continue
        try:
            expected = money_round(parse_decimal(raw, field))
        except ValueError:
            continue
        if use_source_amounts:
            actual = sum(
                (money_round(src_amounts[field]) for _, src_amounts, _ in parsed_entries),
                Decimal("0.00"),
            )
        else:
            actual = sum(
                (money_round(D(row.get(field) or "0")) for row, _, _ in parsed_entries),
                Decimal("0.00"),
            )
        delta = actual - expected
        if delta != _ZERO_CENT:
            status = "mismatch"
        checks[field] = {
            "expected": format_cents(expected),
            "actual": format_cents(actual),
            "delta": format_cents(delta),
        }
    return {
        "sheet": sheet,
        "section": section_label or "",
        "status": status if checks else "not_numeric",
        "fields": checks,
    }


def _normalise_income_row(
    raw_row: dict[str, str],
    units: dict[str, str],
    current_section_kind: str | None,
    config: dict[str, Any],
) -> tuple[dict[str, str], dict[str, Decimal], str]:
    defaults = config["defaults"]
    kind_map = config["kind_map"]
    fx_convention = config["fx_convention"]

    code = raw_row.get("code", "").strip().upper()
    if not code:
        raise ValueError("missing security code")

    raw_kind = raw_row.get("kind", "").strip()
    if raw_kind:
        kind = kind_map.get(normalise_label(raw_kind))
        if kind is None:
            raise ValueError(
                f"unrecognised income kind {raw_kind!r}; expected dividend or distribution"
            )
    elif current_section_kind:
        kind = current_section_kind
    elif "kind" in defaults:
        kind = defaults["kind"]
    else:
        raise ValueError("missing income kind (dividend or distribution)")

    ex_raw = raw_row.get("ex_date", "").strip()
    ex_date = parse_spreadsheet_date(ex_raw, "ex_date") if ex_raw else ""

    pay_raw = raw_row.get("pay_date", "").strip()
    pay_date = parse_spreadsheet_date(pay_raw, "pay_date") if pay_raw else ""

    fy_raw = raw_row.get("statement_fy", "").strip()
    if kind == "dividend":
        if not pay_date:
            raise ValueError("dividend requires pay_date")
        if fy_raw:
            stated_fy = _validate_statement_fy(fy_raw)
            paid = date.fromisoformat(pay_date)
            paid_fy = str(paid.year + (paid.month >= 7))
            if stated_fy != paid_fy:
                raise ValueError(
                    f"dividend statement_fy ({stated_fy}) conflicts with pay_date FY ({paid_fy})"
                )
        statement_fy = ""
    else:
        if fy_raw:
            statement_fy = _validate_statement_fy(fy_raw)
        elif "statement_fy" in defaults:
            statement_fy = defaults["statement_fy"]
        else:
            raise ValueError(
                "distribution requires explicit statement_fy (or --statement-fy)"
            )

    # Validate currency & optional FX conversion to AUD.
    row_currency = raw_row.get("currency", "").strip().upper()
    header_units = {u for f, u in units.items() if f in INCOME_COMPONENTS}
    if len(header_units) > 1:
        raise ValueError(
            "mixed currency units across income headers: "
            + ", ".join(sorted(header_units))
        )
    header_unit = next(iter(header_units), "")
    if header_unit and row_currency and header_unit != row_currency:
        raise ValueError(
            f"currency column ({row_currency}) conflicts with header unit ({header_unit})"
        )
    currency = row_currency or header_unit or defaults.get("currency", "AUD").upper()

    raw_fx = raw_row.get("fx_rate", "").strip()
    fx_rate: Decimal | None = None
    if currency != "AUD":
        if not raw_fx:
            raise ValueError(
                f"missing fx_rate for non-AUD ({currency}) income row"
            )
        fx_rate = _validate_fx_rate(raw_fx, fx_convention, "fx_rate")
    elif raw_fx:
        fx_check = _validate_fx_rate(raw_fx, fx_convention, "fx_rate")
        if fx_check != Decimal(1):
            raise ValueError(
                f"AUD income row cannot have non-1 fx_rate ({raw_fx!r})"
            )

    amounts: dict[str, str] = {}
    source_amounts: dict[str, Decimal] = {}
    for field in INCOME_COMPONENTS:
        raw_val = raw_row.get(field, "").strip()
        if not raw_val:
            amounts[field] = ""
            source_amounts[field] = Decimal(0)
            continue
        amount = parse_decimal(raw_val, field)
        if amount < 0:
            raise ValueError(f"{field} cannot be negative")
        source_amounts[field] = amount
        if currency != "AUD" and fx_rate is not None:
            amount = amount / fx_rate
        rounded = money_round(amount)
        amounts[field] = format_cents(rounded) if rounded > 0 else ""

    result = {
        "code": code,
        "kind": kind,
        "ex_date": ex_date,
        "pay_date": pay_date,
        "statement_fy": statement_fy,
        **amounts,
    }
    # Validate attribution rules via income.attribution_year.
    attribution_year(result)
    return result, source_amounts, currency


def preview_income(
    source: Path | io.BytesIO,
    original: bytes = b"",
    *,
    config: dict[str, Any] | None = None,
    verify_totals: bool = False,
) -> dict[str, Any]:
    """Preview a taxable income XLSX migration without writing files."""
    cfg = config or load_mapping("income")
    text = original.decode("utf-8-sig") if original else ""
    existing_rows: list[dict[str, str]] = []
    if original:
        reader = csv.DictReader(io.StringIO(text), strict=True)
        if reader.fieldnames != list(INCOME_FIELDS):
            raise MigrationError(
                "Invalid existing destination income CSV header; expected: "
                + ",".join(INCOME_FIELDS)
            )
        # Validate existing CSV through income.income_report.
        try:
            income_report(io.StringIO(text), 2026)
        except ValueError as exc:
            raise MigrationError(f"Invalid existing destination income CSV: {exc}") from exc
        for row in reader:
            existing_rows.append({k: (v or "").strip() for k, v in row.items()})

    seen: dict[tuple[str, str, str, str, str], dict[str, str]] = {}
    for row in existing_rows:
        seen[_income_identity(row)] = row

    sheets_data = read_xlsx(source)
    selected = _select_sheets(sheets_data, cfg["sheets"])

    total_data_rows = 0
    matched_sheets = 0
    missing_explicit_notes: list[str] = []
    parsed_rows: list[dict[str, str]] = []
    new_rows: list[dict[str, str]] = []
    duplicate_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    workbook_total_checks: list[dict[str, Any]] = []

    for sheet_name, rows in selected:
        columns: dict[str, int] | None = None
        units: dict[str, str] = {}
        current_section_label: str | None = None
        current_section_kind: str | None = None
        sheet_entries: list[tuple[dict[str, str], dict[str, Decimal], str]] = []
        section_entries: list[tuple[dict[str, str], dict[str, Decimal], str]] = []
        sheet_matched = False

        for row_idx, cells in enumerate(rows, 1):
            if _is_row_blank(cells):
                continue

            sec = _detect_section_row(cells, cfg["sections"])
            if sec is not None:
                current_section_label, current_section_kind = sec
                section_entries = []
                continue

            # Check if this row is a header row (either initial or repeated per section).
            try:
                matched_cols, matched_units, missing_explicit = _match_headers(
                    cells,
                    INCOME_CANONICAL_COLUMNS,
                    DEFAULT_INCOME_ALIASES,
                    cfg["columns"],
                    frozenset(INCOME_COMPONENTS),
                )
            except MigrationError:
                if columns is None:
                    raise
                matched_cols, matched_units, missing_explicit = {}, {}, []

            is_header_candidate = (
                "code" in matched_cols
                and bool(set(matched_cols) & set(INCOME_COMPONENTS))
                and not missing_explicit
            )
            if is_header_candidate:
                columns = matched_cols
                units = matched_units
                if not sheet_matched:
                    sheet_matched = True
                    matched_sheets += 1
                continue

            if columns is None:
                if missing_explicit and "code" in matched_cols:
                    msg = (
                        f"Sheet {sheet_name!r} is missing user-mapped column(s): "
                        + ", ".join(missing_explicit)
                    )
                    if cfg["sheets"]:
                        raise MigrationError(msg)
                    missing_explicit_notes.append(msg)
                continue

            total_data_rows += 1
            location = f"{sheet_name} row {row_idx}"
            raw_row = {
                field: (str(cells[i]).strip() if i < len(cells) and cells[i] is not None else "")
                for field, i in columns.items()
            }
            if _is_summary_row(cells, raw_row.get("code", "")):
                is_grand = normalise_label(raw_row.get("code", "") or str(cells[0] or "")) == "grandtotal"
                scope_entries = sheet_entries if is_grand else section_entries
                workbook_total_checks.append(
                    _check_income_workbook_totals(
                        sheet_name,
                        "Grand Total" if is_grand else current_section_label,
                        cells,
                        columns,
                        scope_entries,
                    )
                )
                skipped_rows.append(
                    {"location": location, "reason": "workbook summary/total row"}
                )
                continue

            try:
                norm_row, src_amounts, row_cur = _normalise_income_row(
                    raw_row, units, current_section_kind, cfg
                )
                entry = (norm_row, src_amounts, row_cur)
                key = _income_identity(norm_row)
                if key in seen:
                    old = seen[key]
                    if _income_amounts_tuple(old) != _income_amounts_tuple(norm_row):
                        raise ValueError("duplicate income row with conflicting amounts")
                    parsed_rows.append(norm_row)
                    sheet_entries.append(entry)
                    section_entries.append(entry)
                    duplicate_rows.append(
                        {"location": location, "row": norm_row, "reason": "exact duplicate"}
                    )
                    continue
                seen[key] = norm_row
                parsed_rows.append(norm_row)
                sheet_entries.append(entry)
                section_entries.append(entry)
                new_rows.append(norm_row)
            except (ValueError, InvalidOperation, AmountError) as exc:
                errors.append({"location": location, "field": "row", "message": str(exc)})

    if matched_sheets == 0:
        if missing_explicit_notes:
            raise MigrationError("; ".join(missing_explicit_notes))
        raise MigrationError(
            "No worksheet matched the income headers/mapping "
            "(required: code and at least one income component column)"
        )
    if not parsed_rows and not errors:
        raise MigrationError("No income rows were found in the matched worksheet(s)")

    if verify_totals:
        for check in workbook_total_checks:
            if check["status"] == "mismatch":
                errors.append(
                    {
                        "location": f"{check['sheet']} {check['section'] or 'Total'}",
                        "field": "total",
                        "message": f"workbook Total row mismatch: {check['fields']}",
                    }
                )

    if errors:
        summary = "\n".join(f"{e['location']}: {e['message']}" for e in errors)
        raise MigrationError(summary, errors=errors)

    after_bytes = _append_csv_bytes(original, new_rows, list(INCOME_FIELDS))
    after_text = after_bytes.decode("utf-8-sig")

    resulting_rows = existing_rows + new_rows
    existing_summary = _summarise_income_rows(existing_rows)
    incoming_summary = _summarise_income_rows(parsed_rows)
    new_summary = _summarise_income_rows(new_rows)
    dup_summary = _summarise_income_rows([d["row"] for d in duplicate_rows])
    resulting_summary = _summarise_income_rows(resulting_rows)

    # Round-trip verify resulting CSV against income.income_report for every FY.
    engine_verified = True
    for fy_str, expected_totals in resulting_summary["by_fy"].items():
        reported = income_report(io.StringIO(after_text), int(fy_str))
        for key, exp_val in expected_totals.items():
            if format_cents(reported[key]) != exp_val:
                engine_verified = False

    delta_matches = all(
        money_round(
            D(existing_summary["totals"][k]) + D(new_summary["totals"][k])
        )
        == D(resulting_summary["totals"][k])
        for k in existing_summary["totals"]
    )

    reconciliation = {
        "kind": "income",
        "counts": {
            "total_data_rows": total_data_rows,
            "parsed_rows": len(parsed_rows),
            "new_rows": len(new_rows),
            "duplicate_rows": len(duplicate_rows),
            "skipped_rows": len(skipped_rows),
            "error_rows": len(errors),
            "accounted_exact": total_data_rows
            == len(new_rows) + len(duplicate_rows) + len(skipped_rows) + len(errors),
            "existing_destination_rows": len(existing_rows),
            "resulting_destination_rows": len(resulting_rows),
        },
        "amounts": {
            "existing_destination": existing_summary,
            "incoming_all": incoming_summary,
            "new_batch": new_summary,
            "duplicates_skipped": dup_summary,
            "resulting_destination": resulting_summary,
            "destination_delta_matches": delta_matches,
            "income_report_verified": engine_verified,
        },
        "workbook_total_checks": workbook_total_checks,
    }

    return {
        "kind": "income",
        "after_bytes": after_bytes,
        "new_rows": new_rows,
        "duplicate_rows": duplicate_rows,
        "skipped_rows": skipped_rows,
        "errors": errors,
        "reconciliation": reconciliation,
    }


# ---------------------------------------------------------------------------
# Commit & Undo orchestration
# ---------------------------------------------------------------------------


def run_migration(
    kind: str,
    action: str,
    destination: Path,
    source: Path | io.BytesIO | None = None,
    *,
    config: dict[str, Any] | None = None,
    verify_totals: bool = False,
) -> dict[str, Any]:
    """Execute ``preview``, ``commit``, or ``undo`` for ``trades`` or ``income``."""
    if kind not in ("trades", "income"):
        raise MigrationError(f"Unsupported migration kind: {kind!r}")
    if action not in ("preview", "commit", "undo"):
        raise MigrationError(f"Unsupported action: {action!r}")

    destination = Path(destination)
    receipt = _check_destination_path(destination)
    exists = destination.exists()
    before = destination.read_bytes() if exists else b""

    if action == "undo":
        if not receipt.exists():
            raise MigrationError(f"No undo receipt found for {destination}")
        try:
            meta = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MigrationError(f"Invalid undo receipt: {exc}") from exc
        if meta.get("version") != UNDO_VERSION or meta.get("kind") != kind:
            raise MigrationError(
                f"Undo receipt is for {meta.get('kind')!r}, not {kind!r}"
            )
        if not exists or hashlib.sha256(before).hexdigest() != meta.get("after_sha256"):
            raise MigrationError("CSV changed since commit, refusing undo")
        if not meta.get("before_exists"):
            destination.unlink()
            restored_state = "removed_new_file"
        else:
            before_length = int(meta["before_length"])
            restored = before[:before_length]
            if hashlib.sha256(restored).hexdigest() != meta.get("before_sha256"):
                raise MigrationError("CSV prefix integrity check failed, refusing undo")
            _replace_atomic(destination, restored)
            restored_state = "restored_previous_bytes"
        receipt.unlink()
        return {
            "kind": kind,
            "action": "undo",
            "destination": str(destination),
            "status": restored_state,
            "reverted_rows": int(meta.get("added_rows", 0)),
        }

    if source is None:
        raise MigrationError("Supply an XLSX source for preview or commit")

    cfg = config or load_mapping(kind)
    preview_fn = preview_trades if kind == "trades" else preview_income
    result = preview_fn(source, before, config=cfg, verify_totals=verify_totals)
    after = result["after_bytes"]

    committed = False
    if action == "commit" and after != before:
        receipt_payload = {
            "version": UNDO_VERSION,
            "kind": kind,
            "after_sha256": hashlib.sha256(after).hexdigest(),
            "before_sha256": hashlib.sha256(before).hexdigest() if exists else None,
            "before_exists": exists,
            "before_length": len(before),
            "added_rows": len(result["new_rows"]),
        }
        _replace_atomic(receipt, json.dumps(receipt_payload, indent=2).encode("utf-8"))
        _replace_atomic(destination, after)
        committed = True

    return {
        "kind": kind,
        "action": action,
        "destination": str(destination),
        "committed": committed,
        "new_rows": result["new_rows"],
        "duplicate_rows": result["duplicate_rows"],
        "skipped_rows": result["skipped_rows"],
        "reconciliation": result["reconciliation"],
    }


# ---------------------------------------------------------------------------
# Human-readable formatting & CLI
# ---------------------------------------------------------------------------


def format_report_text(result: dict[str, Any]) -> str:
    """Format an inspect, preview, commit, or undo result for terminal output."""
    if "sheets" in result:
        lines = ["Workbook inspection:"]
        for sh in result["sheets"]:
            lines.append(
                f"  Sheet {sh['name']!r}: kind={sh['detected_kind']} "
                f"rows={sh['non_blank_rows']} header_row={sh['header_row']}"
            )
            if sh["headers"]:
                lines.append("    headers: " + ", ".join(h for h in sh["headers"] if h))
            if sh["sections"]:
                sec_text = ", ".join(f"{k}->{v}" for k, v in sh["sections"].items())
                lines.append(f"    sections: {sec_text}")
        return "\n".join(lines)

    if result.get("action") == "undo":
        return (
            f"Undo {result['kind']} complete for {result['destination']}: "
            f"{result['status']} (reverted {result['reverted_rows']} row(s))"
        )

    rec = result["reconciliation"]
    counts = rec["counts"]
    action = result["action"].upper()
    kind = result["kind"]
    lines = [
        f"[{action}] {kind} migration -> {result['destination']}",
        (
            f"Counts: data={counts['total_data_rows']} "
            f"new={counts['new_rows']} duplicates={counts['duplicate_rows']} "
            f"skipped={counts['skipped_rows']} errors={counts['error_rows']} "
            f"accounted_exact={counts['accounted_exact']}"
        ),
        (
            f"Destination rows: {counts['existing_destination_rows']} -> "
            f"{counts['resulting_destination_rows']}"
        ),
    ]

    if kind == "trades":
        new_aud = rec["amounts"]["new_batch"]["aud"]
        res_aud = rec["amounts"]["resulting_destination"]["aud"]
        lines.append(
            f"New batch AUD: buy_cost=${new_aud['buy_cost_aud']} "
            f"sell_proceeds=${new_aud['sell_proceeds_aud']} "
            f"brokerage=${new_aud['brokerage_aud']} "
            f"adjustments=${new_aud['adjustments_aud']}"
        )
        lines.append(
            f"Resulting AUD: buy_cost=${res_aud['buy_cost_aud']} "
            f"sell_proceeds=${res_aud['sell_proceeds_aud']} "
            f"brokerage=${res_aud['brokerage_aud']} "
            f"adjustments=${res_aud['adjustments_aud']} "
            f"delta_matches={rec['amounts']['destination_delta_matches']}"
        )
    else:
        new_tot = rec["amounts"]["new_batch"]["totals"]
        res_tot = rec["amounts"]["resulting_destination"]["totals"]
        lines.append(
            f"New batch AUD: taxable=${new_tot['taxable_income']} "
            f"(franked=${new_tot['franked']} unfranked=${new_tot['unfranked']} "
            f"credits=${new_tot['franking_credit']} foreign=${new_tot['foreign_income']} "
            f"other=${new_tot['other_income']} fito=${new_tot['fito']} "
            f"tfn=${new_tot['tfn_withheld']})"
        )
        lines.append(
            f"Resulting AUD: taxable=${res_tot['taxable_income']} "
            f"delta_matches={rec['amounts']['destination_delta_matches']} "
            f"engine_verified={rec['amounts']['income_report_verified']}"
        )
        for fy, fy_tot in rec["amounts"]["resulting_destination"]["by_fy"].items():
            lines.append(
                f"  FY{fy}: taxable=${fy_tot['taxable_income']} "
                f"fito=${fy_tot['fito']} tfn=${fy_tot['tfn_withheld']}"
            )

    for dup in result["duplicate_rows"]:
        lines.append(f"  duplicate skipped: {dup['location']}")
    for skip in result["skipped_rows"]:
        lines.append(f"  skipped: {skip['location']} ({skip['reason']})")
    for chk in rec["workbook_total_checks"]:
        label = f"{chk['sheet']} {chk.get('section', '')}".strip()
        lines.append(f"  workbook total check ({label}): {chk['status']}")

    if result["action"] == "commit":
        status = "committed" if result["committed"] else "no changes (already up to date)"
        lines.append(f"Commit status: {status}")
    return "\n".join(lines)


def _add_common_migration_args(parser: argparse.ArgumentParser, is_income: bool) -> None:
    parser.add_argument("action", choices=["preview", "commit", "undo"])
    parser.add_argument("destination", type=Path, help="Target Divvy CSV file path")
    parser.add_argument(
        "source", type=Path, nargs="?", help="Source XLSX workbook (preview/commit)"
    )
    parser.add_argument(
        "--map", dest="mapping_path", type=Path, help="User mapping JSON file"
    )
    parser.add_argument(
        "--sheet",
        dest="sheets",
        action="append",
        help="Target worksheet name (repeatable)",
    )
    parser.add_argument(
        "--col",
        dest="col_overrides",
        action="append",
        help="Override column mapping as canonical=Header (repeatable)",
    )
    parser.add_argument(
        "--fx-convention",
        choices=sorted(FX_CONVENTIONS),
        help="FX rate quote convention (default: foreign_per_aud)",
    )
    parser.add_argument(
        "--verify-totals",
        action="store_true",
        help="Fail if a workbook Total row does not match parsed row sums",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")
    if is_income:
        parser.add_argument(
            "--section",
            dest="section_overrides",
            action="append",
            help="Map section heading as Label=dividend|distribution (repeatable)",
        )
        parser.add_argument(
            "--statement-fy",
            help="Explicit four-digit FY for trust distribution rows without a statement_fy column",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m divvy_ui.sharesight",
        description="User-mapped trade and taxable income XLSX migration for Divvy.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    inspect_p = sub.add_parser(
        "inspect", help="Inspect XLSX sheets, headers, and generate a starter mapping"
    )
    inspect_p.add_argument("source", type=Path, help="Source XLSX workbook")
    inspect_p.add_argument(
        "--json", dest="as_json", action="store_true", help="Emit JSON"
    )

    trades_p = sub.add_parser(
        "trades", help="Preview, commit, or undo a trade XLSX migration"
    )
    _add_common_migration_args(trades_p, is_income=False)

    income_p = sub.add_parser(
        "income", help="Preview, commit, or undo a taxable income XLSX migration"
    )
    _add_common_migration_args(income_p, is_income=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            result = inspect_workbook(args.source)
        else:
            if (args.action == "undo") != (args.source is None):
                parser.error("Supply an XLSX source only for preview or commit")
            config = None
            if args.action != "undo":
                config = load_mapping(
                    args.command,
                    mapping_path=args.mapping_path,
                    sheets=args.sheets,
                    col_overrides=args.col_overrides,
                    section_overrides=getattr(args, "section_overrides", None),
                    statement_fy=getattr(args, "statement_fy", None),
                    fx_convention=args.fx_convention,
                )
            result = run_migration(
                args.command,
                args.action,
                args.destination,
                args.source,
                config=config,
                verify_totals=args.verify_totals,
            )
    except (
        MigrationError,
        ValueError,
        OSError,
        BadZipFile,
        ParseError,
        KeyError,
        IndexError,
        InvalidOperation,
    ) as exc:
        parser.error(str(exc))

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(format_report_text(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
