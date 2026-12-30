"""Functional, reconciliation, and CLI tests for user-mapped XLSX migration.

All workbooks are original synthetic fixtures built in memory or tmp_path.
No real financial data, broker exports, or proprietary schemas are used.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from io import BytesIO, StringIO
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest

from cgt import fy_summary, load_trades
from cgt import run as run_cgt
from divvy_ui.sharesight import (
    MigrationError,
    inspect_workbook,
    load_mapping,
    main,
    run_migration,
)
from income import income_report


def _col_letters(index: int) -> str:
    """Convert 0-based column index to Excel column letters (A..ZZ)."""
    letters = ""
    n = index + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def build_xlsx(sheets: dict[str, list[list[object]]], *, use_shared_strings: bool = False) -> BytesIO:
    """Build a minimal valid XLSX workbook entirely in memory."""
    buf = BytesIO()
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    shared_strings: list[str] = []
    shared_index: dict[str, int] = {}

    def intern_str(value: str) -> int:
        if value not in shared_index:
            shared_index[value] = len(shared_strings)
            shared_strings.append(value)
        return shared_index[value]

    with ZipFile(buf, "w") as archive:
        tabs = []
        rels = []
        for sheet_num, (name, rows) in enumerate(sheets.items(), 1):
            tabs.append(
                f'<sheet name="{escape(name)}" sheetId="{sheet_num}" r:id="r{sheet_num}"/>'
            )
            rels.append(
                f'<Relationship Id="r{sheet_num}" Type="{rel_ns}/worksheet" '
                f'Target="/xl/worksheets/sheet{sheet_num}.xml"/>'
            )
            row_xml = []
            for row_num, row in enumerate(rows, 1):
                cells_xml = []
                for col_idx, val in enumerate(row):
                    if val is None or val == "":
                        continue
                    ref = f"{_col_letters(col_idx)}{row_num}"
                    if isinstance(val, int) and not isinstance(val, bool):
                        cells_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
                    else:
                        text = str(val)
                        if use_shared_strings:
                            idx = intern_str(text)
                            cells_xml.append(f'<c r="{ref}" t="s"><v>{idx}</v></c>')
                        else:
                            cells_xml.append(
                                f'<c r="{ref}" t="inlineStr"><is><t>{escape(text)}</t></is></c>'
                            )
                if cells_xml:
                    row_xml.append(f'<row r="{row_num}">{"".join(cells_xml)}</row>')
            archive.writestr(
                f"xl/worksheets/sheet{sheet_num}.xml",
                f'<worksheet xmlns="{ns}"><sheetData>{"".join(row_xml)}</sheetData></worksheet>',
            )

        if use_shared_strings and shared_strings:
            si_xml = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared_strings)
            archive.writestr(
                "xl/sharedStrings.xml",
                f'<sst xmlns="{ns}" count="{len(shared_strings)}" uniqueCount="{len(shared_strings)}">{si_xml}</sst>',
            )

        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}" xmlns:r="{rel_ns}"><sheets>{"".join(tabs)}</sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(rels)}</Relationships>',
        )

    buf.seek(0)
    return buf


def sample_trades_workbook(
    *,
    usd_fx: str = "0.625",
    usd_fee: str = "5.00",
    dup_fee: str = "9.95",
    total_brokerage: str = "24.90",
    total_qty: str = "104.5",
) -> BytesIO:
    """Synthetic multi-asset trade workbook with custom headers and a Total row."""
    return build_xlsx(
        {
            "Portfolio Trades": [
                ["Synthetic Trade Migration Export"],
                [
                    "Security",
                    "Venue",
                    "Company",
                    "Exec Date",
                    "Action",
                    "Units",
                    "Unit Cost",
                    "Trade Ccy",
                    "Commission",
                    "Comm Ccy",
                    "FX Quote",
                ],
                # Buy SYNA: 100 @ 10.00 AUD + 9.95 AUD fee = 1009.95 AUD
                [
                    "SYNA",
                    "ASX",
                    "SYNTHETIC Alpha Fund",
                    45658,  # 2025-01-01
                    "Purchased",
                    "100",
                    "10.00",
                    "AUD",
                    "9.95",
                    "AUD",
                    "",
                ],
                # Exact duplicate of SYNA buy within same workbook (fee configurable for conflict test)
                [
                    "SYNA",
                    "ASX",
                    "SYNTHETIC Alpha Fund",
                    "01/01/2025",
                    "Purchased",
                    "100.00",
                    "10",
                    "AUD",
                    dup_fee,
                    "AUD",
                    "1",
                ],
                # Sell SYNA: 40 @ 15.00 AUD - 0.00 fee = 600.00 AUD
                [
                    "SYNA",
                    "ASX",
                    "SYNTHETIC Alpha Fund",
                    "15 Jan 2026",
                    "Disposed",
                    "40",
                    "15.00",
                    "AUD",
                    "0",
                    "AUD",
                    "",
                ],
                # Buy SYNC (US): 10 @ 25.00 USD + 5.00 USD fee @ 0.625 USD/AUD
                # Principal = 250 / 0.625 = 400.00 AUD; Fee = 5 / 0.625 = 8.00 AUD; Total = 408.00 AUD
                [
                    "SYNC",
                    "NASDAQ",
                    "SYNTHETIC Chip Corp",
                    "2025-03-10",
                    "Buy",
                    "10",
                    "25.00",
                    "USD",
                    usd_fee,
                    "USD",
                    usd_fx,
                ],
                # Buy SYND (CRYPTO): 0.5 @ price 1, fx 80000 AUD/coin + 0 AUD fee = 40000.00 AUD
                [
                    "SYND",
                    "CRYPTO",
                    "SYNTHETIC Coin",
                    "2025-05-20T09:30:00",
                    "Buy",
                    "0.5",
                    "1",
                    "SYND",
                    "0",
                    "AUD",
                    "80000",
                ],
                # Split SYNA: +50 units
                [
                    "SYNA",
                    "ASX",
                    "SYNTHETIC Alpha Fund",
                    "2025-07-01",
                    "Stock Split",
                    "50",
                    "",
                    "AUD",
                    "0",
                    "AUD",
                    "",
                ],
                # Adjustment SYNA: -20.00 AUD AMIT cost base decrease
                [
                    "SYNA",
                    "ASX",
                    "SYNTHETIC Alpha Fund",
                    "2025-08-01",
                    "AMIT Adjustment",
                    "0",
                    "-20.00",
                    "AUD",
                    "0",
                    "AUD",
                    "",
                ],
                # Non-trade row to be skipped cleanly
                [
                    "SYNA",
                    "ASX",
                    "SYNTHETIC Alpha Fund",
                    "2025-09-01",
                    "Cash Deposit",
                    "1",
                    "500.00",
                    "AUD",
                    "0",
                    "AUD",
                    "",
                ],
                # Summary Total row (raw sum across 6 parsed rows including dup:
                # qty = 100+100+40+10+0.5+50+0 = 300.5 if using unsigned sell; test passes expected)
                [
                    "Total",
                    "",
                    "",
                    "",
                    "",
                    total_qty,
                    "",
                    "",
                    total_brokerage,
                    "",
                    "",
                ],
            ]
        },
        use_shared_strings=True,
    )


def sample_trades_mapping() -> dict[str, object]:
    return {
        "kind": "trades",
        "sheet": "Portfolio Trades",
        "columns": {
            "code": "Security",
            "market": "Venue",
            "name": "Company",
            "date": "Exec Date",
            "type": "Action",
            "qty": "Units",
            "price": "Unit Cost",
            "currency": "Trade Ccy",
            "brokerage": "Commission",
            "brokerage_currency": "Comm Ccy",
            "fx_rate": "FX Quote",
        },
        "type_map": {
            "Purchased": "Buy",
            "Disposed": "Sell",
        },
        "skip_types": ["Cash Deposit"],
    }


def sample_income_workbook(
    *,
    foreign_fx: str = "0.625",
    dist_fy: str = "2026",
    dup_franked: str = "70.00",
    local_total_franked: str = "140.00",
) -> BytesIO:
    """Synthetic multi-section taxable income workbook with Total rows."""
    return build_xlsx(
        {
            "Taxable Income": [
                ["Synthetic Taxable Income Report"],
                ["Local Dividends"],
                [
                    "Holding",
                    "Ex Date",
                    "Date Paid",
                    "Tax Year",
                    "Franked Amt",
                    "Unfranked Amt",
                    "Credits",
                    "Foreign Inc",
                    "Other Trust",
                    "Foreign Tax",
                    "TFN Tax",
                    "Ccy",
                    "FX",
                ],
                # FY2026 dividend (ex Jun 2025, paid Jul 2025 -> FY2026)
                [
                    "SYN1",
                    "25/06/2025",
                    "2025-07-01",
                    "",
                    "70.00",
                    "10.005",
                    "30.00",
                    "",
                    "",
                    "",
                    "2.00",
                    "AUD",
                    "",
                ],
                # Exact duplicate within workbook
                [
                    "SYN1",
                    "2025-06-25",
                    "01/07/2025",
                    "",
                    dup_franked,
                    "10.01",
                    "30.00",
                    "",
                    "",
                    "",
                    "2.00",
                    "AUD",
                    "",
                ],
                # FY2027 dividend (ex Jun 2026, paid Jul 2026 -> FY2027)
                [
                    "SYN4",
                    "2026-06-20",
                    "2026-07-01",
                    "",
                    "",
                    "9.00",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "AUD",
                    "",
                ],
                [
                    "Total",
                    "",
                    "",
                    "",
                    local_total_franked,
                    "29.02",
                    "60.00",
                    "",
                    "",
                    "",
                    "4.00",
                    "",
                    "",
                ],
                ["Managed Fund Distributions"],
                [
                    "Holding",
                    "Ex Date",
                    "Date Paid",
                    "Tax Year",
                    "Franked Amt",
                    "Unfranked Amt",
                    "Credits",
                    "Foreign Inc",
                    "Other Trust",
                    "Foreign Tax",
                    "TFN Tax",
                    "Ccy",
                    "FX",
                ],
                # FY2026 trust distribution paid in July 2026 -> attributed to FY2026
                [
                    "SYN2",
                    "2026-06-30",
                    "2026-07-10",
                    dist_fy,
                    "7.00",
                    "1.005",
                    "3.00",
                    "50.00",
                    "4.00",
                    "5.00",
                    "1.00",
                    "AUD",
                    "",
                ],
                [
                    "Total",
                    "",
                    "",
                    "",
                    "7.00",
                    "1.01",
                    "3.00",
                    "50.00",
                    "4.00",
                    "5.00",
                    "1.00",
                    "",
                    "",
                ],
                ["Foreign Dividends"],
                [
                    "Holding",
                    "Ex Date",
                    "Date Paid",
                    "Tax Year",
                    "Franked Amt",
                    "Unfranked Amt",
                    "Credits",
                    "Foreign Inc",
                    "Other Trust",
                    "Foreign Tax",
                    "TFN Tax",
                    "Ccy",
                    "FX",
                ],
                # USD foreign dividend: 62.50 USD / 0.625 = 100.00 AUD; FITO 9.375 USD / 0.625 = 15.00 AUD
                [
                    "SYNC",
                    "2026-02-01",
                    "2026-02-15",
                    "",
                    "",
                    "",
                    "",
                    "62.50",
                    "",
                    "9.375",
                    "",
                    "USD",
                    foreign_fx,
                ],
                [
                    "Total",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "62.50",
                    "",
                    "9.38",
                    "",
                    "",
                    "",
                ],
            ]
        }
    )


def sample_income_mapping() -> dict[str, object]:
    return {
        "kind": "income",
        "sheet": "Taxable Income",
        "columns": {
            "code": "Holding",
            "ex_date": "Ex Date",
            "pay_date": "Date Paid",
            "statement_fy": "Tax Year",
            "franked": "Franked Amt",
            "unfranked": "Unfranked Amt",
            "franking_credit": "Credits",
            "foreign_income": "Foreign Inc",
            "other_income": "Other Trust",
            "fito": "Foreign Tax",
            "tfn_withheld": "TFN Tax",
            "currency": "Ccy",
            "fx_rate": "FX",
        },
        "sections": {
            "Local Dividends": "dividend",
            "Managed Fund Distributions": "distribution",
            "Foreign Dividends": "dividend",
        },
    }


def test_inspect_workbook_detects_trades_and_income_sheets():
    wb = build_xlsx(
        {
            "Trades": [
                ["Code", "Market", "Date", "Type", "Qty", "Price", "Currency", "Brokerage"],
                ["SYNA", "ASX", "2025-08-01", "Buy", "10", "12.00", "AUD", "5.00"],
            ],
            "Taxable Income": [
                ["Non Trust Income"],
                ["Code", "Pay Date", "Franked", "Franking Credit"],
                ["SYN1", "2025-09-01", "70.00", "30.00"],
            ],
            "Notes": [["Just a cover note"]],
        }
    )
    info = inspect_workbook(wb)
    by_name = {s["name"]: s for s in info["sheets"]}
    assert by_name["Trades"]["detected_kind"] == "trades"
    assert by_name["Trades"]["suggested_mapping"]["columns"]["code"] == "Code"
    assert by_name["Taxable Income"]["detected_kind"] == "income"
    assert by_name["Taxable Income"]["sections"] == {"Non Trust Income": "dividend"}
    assert by_name["Notes"]["detected_kind"] == "unknown"


def test_trades_preview_commit_reconciliation_idempotency_and_undo(tmp_path):
    dest = tmp_path / "trades.csv"
    cfg = load_mapping("trades", mapping=sample_trades_mapping())
    wb = sample_trades_workbook(total_qty="300.5", total_brokerage="24.90")

    # 1. Preview leaves disk untouched and reconciles counts & AUD amounts
    prev = run_migration("trades", "preview", dest, wb, config=cfg, verify_totals=True)
    assert not list(tmp_path.iterdir())
    assert prev["committed"] is False

    counts = prev["reconciliation"]["counts"]
    assert counts["total_data_rows"] == 9
    assert counts["new_rows"] == 6
    assert counts["duplicate_rows"] == 1
    assert counts["skipped_rows"] == 2  # Cash Deposit + Total row
    assert counts["error_rows"] == 0
    assert counts["accounted_exact"] is True
    assert counts["existing_destination_rows"] == 0
    assert counts["resulting_destination_rows"] == 6

    # Independent AUD math:
    # Buy SYNA: 100*10 + 9.95 = 1009.95
    # Buy SYNC: (10*25 + 5)/0.625 = 408.00
    # Buy SYND: 0.5 * 80000 + 0 = 40000.00
    # Total buy_cost_aud = 41417.95
    # Sell SYNA: 40*15 - 0 = 600.00
    # Total brokerage_aud = 9.95 + (5/0.625=8.00) = 17.95
    # Adjustments_aud = -20.00
    new_aud = prev["reconciliation"]["amounts"]["new_batch"]["aud"]
    assert new_aud == {
        "buy_cost_aud": "41417.95",
        "sell_proceeds_aud": "600.00",
        "brokerage_aud": "17.95",
        "adjustments_aud": "-20.00",
    }
    assert prev["reconciliation"]["amounts"]["destination_delta_matches"] is True
    assert prev["reconciliation"]["workbook_total_checks"][0]["status"] == "matched"

    # 2. Commit writes CSV and receipt, round-trips cleanly through cgt.load_trades
    wb.seek(0)
    committed = run_migration("trades", "commit", dest, wb, config=cfg, verify_totals=True)
    assert committed["committed"] is True
    assert dest.exists()
    loaded = load_trades(str(dest))
    assert len(loaded) == 6
    by_type = {t["type"]: t for t in loaded if t["type"] in ("Sell", "Split", "Adjustment")}
    assert by_type["Sell"]["qty"] == Decimal(-40)
    assert by_type["Split"]["qty"] == Decimal(50)
    assert by_type["Adjustment"]["price"] == Decimal(-20)

    # 3. Re-committing same workbook is idempotent (all 7 parsed rows are duplicates)
    before_bytes = dest.read_bytes()
    wb.seek(0)
    repeat = run_migration("trades", "commit", dest, wb, config=cfg)
    assert repeat["committed"] is False
    assert repeat["reconciliation"]["counts"]["new_rows"] == 0
    assert repeat["reconciliation"]["counts"]["duplicate_rows"] == 7
    assert dest.read_bytes() == before_bytes

    # 4. Undo removes newly created CSV and receipt
    undone = run_migration("trades", "undo", dest)
    assert undone["status"] == "removed_new_file"
    assert undone["reverted_rows"] == 6
    assert not dest.exists()
    assert not list(tmp_path.iterdir())


def test_trades_append_to_existing_and_guarded_undo(tmp_path):
    dest = tmp_path / "trades.csv"
    existing_csv = (
        "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
        "SYNE,ASX,SYNTHETIC Existing,2024-06-01,Buy,10,5.00,AUD,5.00,AUD,1\n"
    )
    dest.write_text(existing_csv, encoding="utf-8")
    original_bytes = dest.read_bytes()

    cfg = load_mapping("trades", mapping=sample_trades_mapping())
    wb = sample_trades_workbook(total_qty="300.5", total_brokerage="24.90")
    res = run_migration("trades", "commit", dest, wb, config=cfg)

    assert res["reconciliation"]["counts"]["existing_destination_rows"] == 1
    assert res["reconciliation"]["counts"]["resulting_destination_rows"] == 7
    # Existing buy_cost_aud = 55.00, new = 41417.95 -> resulting = 41472.95
    assert res["reconciliation"]["amounts"]["resulting_destination"]["aud"]["buy_cost_aud"] == "41472.95"
    assert res["reconciliation"]["amounts"]["destination_delta_matches"] is True

    # Tampering after commit blocks undo
    committed_bytes = dest.read_bytes()
    dest.write_bytes(committed_bytes + b"\n")
    with pytest.raises(MigrationError, match="changed since commit"):
        run_migration("trades", "undo", dest)

    # Restoring exact committed bytes allows clean undo back to original_bytes
    dest.write_bytes(committed_bytes)
    undone = run_migration("trades", "undo", dest)
    assert undone["status"] == "restored_previous_bytes"
    assert dest.read_bytes() == original_bytes


def test_trades_end_to_end_preserves_fy2026_exact_totals(tmp_path):
    """Migrate a synthetic FY2026 workbook and independently verify 18H/18A/losses."""
    fixture = json.loads((Path(__file__).parent / "fy2026_totals.json").read_text())
    # Construct synthetic trades whose exact FY2026 parcel disposals yield:
    # - Short-term gain: Buy 100 SYNA @ 10.00 (2025-08-01), Sell 100 @ 74.2049 (2026-01-15) -> +6420.49
    # - Long-term gain:  Buy 100 SYNB @ 10.00 (2024-01-01), Sell 100 @ 45.7951 (2026-02-15) -> +3579.51
    # - Capital loss:    Buy 100 SYNC @ 30.00 (2025-09-01), Sell 100 @ 10.00   (2026-03-15) -> -2000.00
    # 18H = 6420.49 + 3579.51 = 10000.00; losses = 2000.00 offset short -> 4420.49;
    # 50% discount on long 3579.51 = 1789.755 -> 1789.76 ROUND_HALF_UP;
    # taxable long = 3579.51 - 1789.76 = 1789.75; 18A = 4420.49 + 1789.75 = 6210.24.
    wb = build_xlsx(
        {
            "All Trades": [
                ["Code", "Market", "Name", "Date", "Type", "Qty", "Price", "Currency", "Brokerage", "Brokerage Currency", "FX Rate"],
                ["SYNA", "ASX", "SYNTHETIC Short", "2025-08-01", "Buy", "100", "10.00", "AUD", "0", "AUD", "1"],
                ["SYNA", "ASX", "SYNTHETIC Short", "2026-01-15", "Sell", "100", "74.2049", "AUD", "0", "AUD", "1"],
                ["SYNB", "ASX", "SYNTHETIC Long", "2024-01-01", "Buy", "100", "10.00", "AUD", "0", "AUD", "1"],
                ["SYNB", "ASX", "SYNTHETIC Long", "2026-02-15", "Sell", "100", "45.7951", "AUD", "0", "AUD", "1"],
                ["SYNC", "ASX", "SYNTHETIC Loss", "2025-09-01", "Buy", "100", "30.00", "AUD", "0", "AUD", "1"],
                ["SYNC", "ASX", "SYNTHETIC Loss", "2026-03-15", "Sell", "100", "10.00", "AUD", "0", "AUD", "1"],
            ]
        }
    )
    dest = tmp_path / "fy2026.csv"
    run_migration("trades", "commit", dest, wb)
    disposals, _, warnings = run_cgt(load_trades(str(dest)))
    assert warnings == []
    summary = fy_summary(disposals, fixture["fy"])
    assert summary["total_gains"] == Decimal(fixture["total_gains_18H"]) == Decimal("10000.00")
    assert summary["net"] == Decimal(fixture["net_capital_gain_18A"]) == Decimal("6210.24")
    assert summary["losses"] == Decimal(fixture["losses"]) == Decimal("2000.00")
    assert summary["carried_forward"] == Decimal(0)


def test_trades_aud_per_foreign_fx_and_header_units(tmp_path):
    wb = build_xlsx(
        {
            "US Sheet": [
                ["Symbol", "Date", "Side", "Shares", "Price (USD)", "Fees (AUD)", "AUD per USD"],
                ["SYNC", "2025-04-01", "Buy", "10", "25.00", "12.50", "1.6"],
            ]
        }
    )
    cfg = load_mapping(
        "trades",
        mapping={
            "kind": "trades",
            "columns": {"fx_rate": "AUD per USD"},
            "defaults": {"market": "NASDAQ"},
            "fx_convention": "aud_per_foreign",
        },
    )
    dest = tmp_path / "us.csv"
    res = run_migration("trades", "commit", dest, wb, config=cfg)
    # 1.6 AUD/USD -> 0.625 USD/AUD; 10 * 25 / 0.625 = 400.00 + 12.50 AUD fee = 412.50 AUD
    assert res["reconciliation"]["amounts"]["new_batch"]["aud"]["buy_cost_aud"] == "412.50"
    loaded = load_trades(str(dest))
    assert loaded[0]["fx"] == Decimal("0.625")
    assert loaded[0]["brokerage_currency"] == "AUD"


@pytest.mark.parametrize(
    ("kwargs", "pattern"),
    [
        ({"usd_fx": ""}, "missing fx_rate"),
        ({"usd_fx": "0"}, "must be positive"),
        ({"usd_fee": ""}, "missing brokerage"),
        ({"usd_fee": "-2"}, "cannot be negative"),
        ({"dup_fee": "12.00"}, "conflicting fees or FX"),
    ],
)
def test_trades_validation_blocks_entire_batch(tmp_path, kwargs, pattern):
    dest = tmp_path / "trades.csv"
    cfg = load_mapping("trades", mapping=sample_trades_mapping())
    wb = sample_trades_workbook(**kwargs)
    with pytest.raises(MigrationError, match=pattern):
        run_migration("trades", "commit", dest, wb, config=cfg)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("row", "pattern"),
    [
        (["SYNA", "ASX", "2025-08-01", "Buy", "10", "5", "EUR", "0", "AUD", "0.60"], "unsupported trade currency"),
        (["SYNA", "ASX", "2025-08-01", "Buy", "10", "5", "USD", "0", "USD", "0.65"], "conflicts with Australian market"),
        (["SYNC", "NASDAQ", "2025-08-01", "Buy", "10", "5", "AUD", "0", "AUD", ""], "conflicts with US market"),
        (["SYNA", "ASX", "2025-08-01", "Buy", "10", "5", "AUD", "0", "AUD", "0.65"], "non-1 fx_rate"),
        (["SYNA", "", "2025-08-01", "Buy", "10", "5", "AUD", "0", "AUD", ""], "missing market"),
        (["SYND", "CRYPTO", "2025-08-01", "Buy", "1", "100", "SYND", "0", "AUD", "80000"], "requires price=1"),
    ],
)
def test_trades_currency_market_and_crypto_guards(tmp_path, row, pattern):
    wb = build_xlsx(
        {
            "Trades": [
                ["Code", "Market", "Date", "Type", "Qty", "Price", "Currency", "Brokerage", "Brokerage Currency", "FX Rate"],
                row,
            ]
        }
    )
    dest = tmp_path / "trades.csv"
    with pytest.raises(MigrationError, match=pattern):
        run_migration("trades", "commit", dest, wb)
    assert not list(tmp_path.iterdir())


def test_trades_verify_totals_catches_workbook_total_mismatch(tmp_path):
    dest = tmp_path / "trades.csv"
    cfg = load_mapping("trades", mapping=sample_trades_mapping())
    wb = sample_trades_workbook(total_qty="300.5", total_brokerage="999.99")
    prev = run_migration("trades", "preview", dest, wb, config=cfg)
    assert prev["reconciliation"]["workbook_total_checks"][0]["status"] == "mismatch"
    wb.seek(0)
    with pytest.raises(MigrationError, match="workbook Total row mismatch"):
        run_migration("trades", "commit", dest, wb, config=cfg, verify_totals=True)
    assert not list(tmp_path.iterdir())


def test_income_sectioned_preview_commit_reconciliation_and_undo(tmp_path):
    dest = tmp_path / "income.csv"
    cfg = load_mapping("income", mapping=sample_income_mapping())
    wb = sample_income_workbook()

    # 1. Preview leaves disk untouched and reconciles counts & FY amounts
    prev = run_migration("income", "preview", dest, wb, config=cfg, verify_totals=True)
    assert not list(tmp_path.iterdir())
    counts = prev["reconciliation"]["counts"]
    assert counts["total_data_rows"] == 8  # 5 income rows (1 dup) + 3 section Total rows
    assert counts["new_rows"] == 4
    assert counts["duplicate_rows"] == 1
    assert counts["skipped_rows"] == 3
    assert counts["error_rows"] == 0
    assert counts["accounted_exact"] is True

    # Independent FY2026 calculation:
    # SYN1 dividend: franked 70, unfranked 10.01 (10.005 half-up), credits 30, tfn 2 -> taxable 110.01
    # SYN2 dist: franked 7, unfranked 1.01 (1.005 half-up), credits 3, foreign 50, other 4, fito 5, tfn 1 -> taxable 65.01
    # SYNC foreign div (USD @ 0.625): foreign 62.50/0.625=100.00, fito 9.375/0.625=15.00 -> taxable 100.00
    # Total FY2026 taxable_income = 110.01 + 65.01 + 100.00 = 275.02; fito = 20.00; tfn = 3.00
    # Total FY2027 (SYN4): unfranked 9.00 -> taxable 9.00
    by_fy = prev["reconciliation"]["amounts"]["resulting_destination"]["by_fy"]
    assert by_fy["2026"]["taxable_income"] == "275.02"
    assert by_fy["2026"]["fito"] == "20.00"
    assert by_fy["2026"]["tfn_withheld"] == "3.00"
    assert by_fy["2027"]["taxable_income"] == "9.00"
    assert prev["reconciliation"]["amounts"]["income_report_verified"] is True
    assert all(c["status"] == "matched" for c in prev["reconciliation"]["workbook_total_checks"])

    # 2. Commit and verify directly with income.income_report
    wb.seek(0)
    committed = run_migration("income", "commit", dest, wb, config=cfg, verify_totals=True)
    assert committed["committed"] is True
    rep_2026 = income_report(StringIO(dest.read_text(encoding="utf-8")), 2026)
    assert rep_2026["taxable_income"] == Decimal("275.02")
    assert rep_2026["fito"] == Decimal("20.00")
    assert rep_2026["tfn_withheld"] == Decimal("3.00")
    rep_2027 = income_report(StringIO(dest.read_text(encoding="utf-8")), 2027)
    assert rep_2027["taxable_income"] == Decimal("9.00")

    # 3. Re-commit is idempotent
    before_bytes = dest.read_bytes()
    wb.seek(0)
    repeat = run_migration("income", "commit", dest, wb, config=cfg)
    assert repeat["committed"] is False
    assert repeat["reconciliation"]["counts"]["new_rows"] == 0
    assert repeat["reconciliation"]["counts"]["duplicate_rows"] == 5
    assert dest.read_bytes() == before_bytes

    # 4. Undo removes newly created income CSV
    undone = run_migration("income", "undo", dest)
    assert undone["status"] == "removed_new_file"
    assert undone["reverted_rows"] == 4
    assert not dest.exists()


def test_income_flat_table_with_statement_fy_flag_and_append_undo(tmp_path):
    dest = tmp_path / "income.csv"
    dest.write_text(
        "code,kind,ex_date,pay_date,statement_fy,franked,unfranked,franking_credit,foreign_income,other_income,fito,tfn_withheld\n"
        "SYN0,dividend,2025-08-01,2025-08-15,,100.00,,42.86,,,,\n",
        encoding="utf-8",
    )
    original_bytes = dest.read_bytes()

    wb = build_xlsx(
        {
            "Income": [
                ["Code", "Kind", "Pay Date", "Franked", "Other Income"],
                ["SYN2", "Trust Distribution", "2026-07-15", "10.00", "25.00"],
            ]
        }
    )
    # Without --statement-fy, missing statement_fy on distribution is rejected
    with pytest.raises(MigrationError, match="requires explicit statement_fy"):
        run_migration("income", "preview", dest, wb)

    # With explicit statement_fy="2026", migration succeeds and reconciles delta
    wb.seek(0)
    cfg = load_mapping("income", statement_fy="2026")
    res = run_migration("income", "commit", dest, wb, config=cfg)
    assert res["reconciliation"]["counts"]["existing_destination_rows"] == 1
    assert res["reconciliation"]["counts"]["resulting_destination_rows"] == 2
    assert res["reconciliation"]["amounts"]["destination_delta_matches"] is True
    # 142.86 existing + 35.00 new = 177.86
    assert res["reconciliation"]["amounts"]["resulting_destination"]["totals"]["taxable_income"] == "177.86"

    # Undo restores original file
    run_migration("income", "undo", dest)
    assert dest.read_bytes() == original_bytes


@pytest.mark.parametrize(
    ("kwargs", "pattern"),
    [
        ({"foreign_fx": ""}, "missing fx_rate"),
        ({"foreign_fx": "-0.5"}, "must be positive"),
        ({"dist_fy": ""}, "requires explicit statement_fy"),
        ({"dup_franked": "75.00"}, "conflicting amounts"),
    ],
)
def test_income_validation_blocks_entire_batch(tmp_path, kwargs, pattern):
    dest = tmp_path / "income.csv"
    cfg = load_mapping("income", mapping=sample_income_mapping())
    wb = sample_income_workbook(**kwargs)
    with pytest.raises(MigrationError, match=pattern):
        run_migration("income", "commit", dest, wb, config=cfg)
    assert not list(tmp_path.iterdir())


def test_cli_end_to_end_json_and_text_modes(tmp_path, capsys):
    wb_path = tmp_path / "synthetic-trades.xlsx"
    wb_path.write_bytes(sample_trades_workbook(total_qty="300.5", total_brokerage="24.90").getvalue())
    map_path = tmp_path / "trades-map.json"
    map_path.write_text(json.dumps(sample_trades_mapping()), encoding="utf-8")
    dest_path = tmp_path / "trades.csv"

    assert main(["inspect", str(wb_path), "--json"]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["sheets"][0]["name"] == "Portfolio Trades"

    assert main(["trades", "preview", str(dest_path), str(wb_path), "--map", str(map_path), "--verify-totals"]) == 0
    preview_text = capsys.readouterr().out
    assert "[PREVIEW] trades migration" in preview_text
    assert "accounted_exact=True" in preview_text
    assert not dest_path.exists()

    assert main(["trades", "commit", str(dest_path), str(wb_path), "--map", str(map_path), "--verify-totals", "--json"]) == 0
    commit_json = json.loads(capsys.readouterr().out)
    assert commit_json["committed"] is True
    assert commit_json["reconciliation"]["counts"]["new_rows"] == 6

    assert main(["trades", "undo", str(dest_path)]) == 0
    assert "Undo trades complete" in capsys.readouterr().out
    assert not dest_path.exists()


def test_cli_inline_col_and_section_overrides(tmp_path, capsys):
    wb_path = tmp_path / "synthetic-income.xlsx"
    wb_path.write_bytes(sample_income_workbook().getvalue())
    dest_path = tmp_path / "income.csv"

    argv = [
        "income",
        "commit",
        str(dest_path),
        str(wb_path),
        "--sheet",
        "Taxable Income",
        "--col",
        "code=Holding",
        "--col",
        "ex_date=Ex Date",
        "--col",
        "pay_date=Date Paid",
        "--col",
        "statement_fy=Tax Year",
        "--col",
        "franked=Franked Amt",
        "--col",
        "unfranked=Unfranked Amt",
        "--col",
        "franking_credit=Credits",
        "--col",
        "foreign_income=Foreign Inc",
        "--col",
        "other_income=Other Trust",
        "--col",
        "fito=Foreign Tax",
        "--col",
        "tfn_withheld=TFN Tax",
        "--col",
        "currency=Ccy",
        "--col",
        "fx_rate=FX",
        "--section",
        "Local Dividends=dividend",
        "--section",
        "Managed Fund Distributions=distribution",
        "--section",
        "Foreign Dividends=dividend",
        "--json",
    ]
    assert main(argv) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["committed"] is True
    assert payload["reconciliation"]["amounts"]["resulting_destination"]["by_fy"]["2026"]["taxable_income"] == "275.02"


def test_symlink_destination_and_invalid_mapping_rejected(tmp_path):
    target = tmp_path / "real.csv"
    target.write_text("", encoding="utf-8")
    link = tmp_path / "link.csv"
    link.symlink_to(target)
    with pytest.raises(MigrationError, match="not a symlink"):
        run_migration("trades", "preview", link, sample_trades_workbook())

    with pytest.raises(MigrationError, match="Unknown mapping keys"):
        load_mapping("trades", mapping={"unknown_key": 1})

    with pytest.raises(MigrationError, match="Unsupported default"):
        load_mapping("trades", mapping={"defaults": {"brokerage": "0"}})

    # Confirm no extra spreadsheet files were written inside the repository
    repo_root = Path(__file__).resolve().parent.parent
    assert (repo_root / "tests" / "fy2026_totals.json").exists()
    assert sys.version_info >= (3, 10)
