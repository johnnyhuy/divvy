import io
import json
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cgt import (
    AmountError,
    D,
    TradeError,
    aud_amount,
    fy_summary,
    income_summary,
    load_trades,
    main,
    money,
    money_round,
    read_xlsx,
    run,
)

FIXTURE = Path(__file__).parent / "fy2026_totals.json"


def trade(code, day, typ, qty, price="0", **kwargs):
    row = {
        "code": code,
        "market": kwargs.get("market", "ASX"),
        "name": kwargs.get("name", "SYN"),
        "date": day if isinstance(day, date) else date.fromisoformat(day),
        "type": typ,
        "qty": D(qty),
        "price": D(price) if price is not None else None,
        "currency": kwargs.get("currency", "AUD"),
        "brokerage": D(kwargs.get("brokerage", 0)),
        "brokerage_currency": kwargs.get("brokerage_currency", "AUD"),
        "fx": D(kwargs.get("fx", 1)),
    }
    return row


class TestFy2026Fixture(unittest.TestCase):
    def test_fy2026_totals_fixture(self):
        fx = json.loads(FIXTURE.read_text())
        # Synthetic aggregate disposals (not personal trades) chosen so
        # 18H and 18A reproduce the validated totals exactly:
        # short 6420.49 + long 3579.51 = 10000.00;
        # losses 2000.00 offset short first, 50% discount on long
        # (1789.755 -> 1789.76 ROUND_HALF_UP), net 6210.24.
        disposals = [
            {"sale_date": date(2026, 1, 15), "gain": Decimal("6420.49"), "long_term": False},
            {"sale_date": date(2026, 2, 15), "gain": Decimal("3579.51"), "long_term": True},
            {"sale_date": date(2026, 3, 15), "gain": Decimal("-2000.00"), "long_term": False},
        ]
        s = fy_summary(disposals, fx["fy"])
        self.assertEqual(s["total_gains"], Decimal(fx["total_gains_18H"]))
        self.assertEqual(s["discount_amount"], Decimal("1789.76"))
        self.assertEqual(s["net"], Decimal(fx["net_capital_gain_18A"]))
        self.assertEqual(s["net"], Decimal("6210.24"))
        self.assertEqual(s["losses"], Decimal(fx["losses"]))
        self.assertEqual(s["carried_forward"], 0)
        self.assertEqual(s["short"] + s["long"], s["total_gains"])
        self.assertEqual(fx["total_gains_18H"], "10000.00")
        self.assertEqual(fx["net_capital_gain_18A"], "6210.24")


class TestDecimalParsing(unittest.TestCase):
    def test_parses_text_int_and_decimal_exactly(self):
        self.assertEqual(D("1.10"), Decimal("1.10"))
        self.assertEqual(D(3), Decimal(3))
        self.assertEqual(D(Decimal("0.01")), Decimal("0.01"))
        self.assertEqual(D(None), Decimal(0))
        self.assertEqual(D(""), Decimal(0))
        self.assertEqual(D(), Decimal(0))

    def test_rejects_unparseable_amount(self):
        with self.assertRaises(AmountError):
            D("not-a-number")

    def test_rejects_float_and_bool(self):
        with self.assertRaises(AmountError):
            D(1.1)
        with self.assertRaises(AmountError):
            D(True)

    def test_load_trades_csv_parses_amounts_as_decimal(self):
        csv_text = (
            "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
            "SYN,ASX,Synthetic,2025-08-01,Buy,1.5,10.10,AUD,1.00,AUD,1\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
            handle.write(csv_text)
            path = handle.name
        try:
            trades = load_trades(path)
        finally:
            Path(path).unlink()
        self.assertEqual(len(trades), 1)
        self.assertIsInstance(trades[0]["qty"], Decimal)
        self.assertEqual(trades[0]["qty"], Decimal("1.5"))
        self.assertEqual(trades[0]["price"], Decimal("10.10"))
        self.assertNotIsInstance(trades[0]["qty"], float)

    def test_aud_amount_rejects_zero_fx(self):
        with self.assertRaises(TradeError):
            aud_amount("1", "10", "USD", "0", "AUD", "0", True)

    def test_aud_trade_does_not_require_fx(self):
        self.assertEqual(
            aud_amount("2", "10", "AUD", "1", "AUD", None, True),
            Decimal(21),
        )


class TestRoundingPolicy(unittest.TestCase):
    def test_half_up_rounds_five_away_from_zero(self):
        self.assertEqual(money_round("1.225"), Decimal("1.23"))
        self.assertEqual(money_round("1.235"), Decimal("1.24"))
        self.assertEqual(money_round("-1.225"), Decimal("-1.23"))
        self.assertEqual(money_round("1.224"), Decimal("1.22"))

    def test_display_uses_half_up_cents(self):
        self.assertEqual(money("1.225"), "$1.23")
        self.assertEqual(money("10000.00"), "$10,000.00")

    def test_fy_summary_rounds_parcel_gains_before_summing(self):
        disposals = [
            {"sale_date": date(2026, 1, 15), "gain": Decimal("1.225"), "long_term": False},
            {"sale_date": date(2026, 2, 15), "gain": Decimal("1.225"), "long_term": False},
        ]
        s = fy_summary(disposals, 2026)
        self.assertEqual(s["short"], Decimal("2.46"))
        self.assertEqual(s["total_gains"], Decimal("2.46"))
        self.assertEqual(s["net"], Decimal("2.46"))

    def test_discount_half_cent_rounds_half_up(self):
        disposals = [
            {"sale_date": date(2026, 2, 15), "gain": Decimal("1.01"), "long_term": True},
        ]
        s = fy_summary(disposals, 2026)
        self.assertEqual(s["discount_amount"], Decimal("0.51"))
        self.assertEqual(s["net"], Decimal("0.50"))

    def test_losses_offset_short_term_gains_first(self):
        disposals = [
            {"sale_date": date(2026, 1, 15), "gain": Decimal("100.00"), "long_term": False},
            {"sale_date": date(2026, 2, 15), "gain": Decimal("80.00"), "long_term": True},
            {"sale_date": date(2026, 3, 15), "gain": Decimal("-30.00"), "long_term": False},
        ]
        s = fy_summary(disposals, 2026, prior_losses="10")
        self.assertEqual(s["losses_applied"], Decimal("40.00"))
        self.assertEqual(s["discount_amount"], Decimal("40.00"))
        self.assertEqual(s["net"], Decimal("100.00"))
        self.assertEqual(s["carried_forward"], Decimal("0.00"))


class TestParcelPartsSumToWhole(unittest.TestCase):
    def test_partial_parcel_costs_sum_to_original_cost(self):
        trades = [
            trade("AAA", "2024-01-01", "Buy", "3", "3.333333333333"),
            trade("AAA", "2025-08-01", "Sell", "1", "5"),
            trade("AAA", "2025-09-01", "Sell", "2", "5"),
        ]
        # Force a cost that does not divide evenly: 3 * 3.333333333333 + 0 brokerage
        disposals, parcels, warnings = run(trades)
        self.assertEqual(warnings, [])
        self.assertEqual(len(disposals), 2)
        original_cost = D("3") * D("3.333333333333")
        self.assertEqual(disposals[0]["cost_base"] + disposals[1]["cost_base"], original_cost)
        self.assertEqual(dsum_qty(parcels), D(0))

    def test_sale_proceeds_split_across_parcels_sum_to_sale_total(self):
        trades = [
            trade("BBB", "2024-01-01", "Buy", "1", "10"),
            trade("BBB", "2024-02-01", "Buy", "2", "10"),
            trade("BBB", "2025-08-01", "Sell", "3", "11.11", brokerage="1.00"),
        ]
        disposals, _, warnings = run(trades)
        self.assertEqual(warnings, [])
        proceeds_total = aud_amount("3", "11.11", "AUD", "1.00", "AUD", "1", False)
        self.assertEqual(sum(x["proceeds"] for x in disposals), proceeds_total)
        self.assertEqual(len(disposals), 2)

    def test_repeating_thirds_leave_no_residual_parcel(self):
        trades = [
            trade("CCC", "2024-01-01", "Buy", "3", "10"),
            trade("CCC", "2025-08-01", "Sell", "1", "12"),
            trade("CCC", "2025-08-02", "Sell", "1", "12"),
            trade("CCC", "2025-08-03", "Sell", "1", "12"),
        ]
        disposals, parcels, warnings = run(trades)
        self.assertEqual(warnings, [])
        self.assertEqual(sum(x["qty"] for x in disposals), D(3))
        self.assertEqual(sum(x["cost_base"] for x in disposals), D(30))
        self.assertEqual(sum(x["proceeds"] for x in disposals), D(36))
        self.assertFalse(parcels[("ASX", "CCC")])

    def test_unsold_parcel_keeps_residual_cost_after_partial_sale(self):
        trades = [
            trade("LLL", "2024-01-01", "Buy", "3", "10"),
            trade("LLL", "2025-08-01", "Sell", "1", "12"),
        ]
        disposals, parcels, warnings = run(trades)
        self.assertEqual(warnings, [])
        leftover = parcels[("ASX", "LLL")][0]
        self.assertEqual(disposals[0]["cost_base"] + leftover[2], D(30))
        self.assertEqual(leftover[1], D(2))

    def test_adjustment_parts_sum_to_adjustment_total(self):
        trades = [
            trade("DDD", "2024-01-01", "Buy", "1", "10"),
            trade("DDD", "2024-02-01", "Buy", "2", "10"),
            trade("DDD", "2024-06-01", "Adjustment", "0", "1.00"),
            trade("DDD", "2025-08-01", "Sell", "3", "10"),
        ]
        disposals, _, warnings = run(trades)
        self.assertEqual(warnings, [])
        self.assertEqual(sum(x["cost_base"] for x in disposals), D(31))

    def test_split_quantities_sum_to_new_holding(self):
        trades = [
            trade("EEE", "2024-01-01", "Buy", "1", "10"),
            trade("EEE", "2024-02-01", "Buy", "2", "10"),
            trade("EEE", "2024-03-01", "Split", "3", "0"),
        ]
        _, parcels, warnings = run(trades)
        self.assertEqual(warnings, [])
        held = parcels[("ASX", "EEE")]
        self.assertEqual(sum(p[1] for p in held), D(6))
        self.assertEqual(sum(p[2] for p in held), D(30))


class TestTradeMaths(unittest.TestCase):
    def test_usd_buy_and_sell_convert_with_foreign_per_aud(self):
        cost = aud_amount("2", "10", "USD", "1", "USD", "0.5", True)
        proceeds = aud_amount("2", "12", "USD", "1", "USD", "0.5", False)
        self.assertEqual(cost, Decimal(42))  # 20/0.5 + 1/0.5
        self.assertEqual(proceeds, Decimal(46))  # 24/0.5 - 1/0.5

    def test_crypto_uses_aud_price_per_coin(self):
        cost = aud_amount("0.5", "1", "BTC", "2.50", "AUD", "100000", True)
        self.assertEqual(cost, Decimal("50002.50"))

    def test_brokerage_added_to_cost_and_deducted_from_proceeds(self):
        trades = [
            trade("FFF", "2024-01-01", "Buy", "10", "5", brokerage="3"),
            trade("FFF", "2025-08-01", "Sell", "10", "6", brokerage="3"),
        ]
        disposals, _, _ = run(trades)
        self.assertEqual(disposals[0]["cost_base"], D(53))
        self.assertEqual(disposals[0]["proceeds"], D(57))
        self.assertEqual(disposals[0]["gain"], D(4))

    def test_discount_requires_more_than_twelve_months(self):
        held_exactly = [
            trade("GGG", "2024-07-01", "Buy", "1", "10"),
            trade("GGG", "2025-07-01", "Sell", "1", "12"),
        ]
        held_longer = [
            trade("HHH", "2024-07-01", "Buy", "1", "10"),
            trade("HHH", "2025-07-02", "Sell", "1", "12"),
        ]
        exact, _, _ = run(held_exactly)
        longer, _, _ = run(held_longer)
        self.assertFalse(exact[0]["long_term"])
        self.assertTrue(longer[0]["long_term"])

    def test_synthetic_fy_run_produces_expected_cent_totals(self):
        trades = [
            trade("III", "2025-08-01", "Buy", "10", "10", brokerage="1"),
            trade("III", "2025-09-01", "Sell", "10", "12", brokerage="1"),
            trade("JJJ", "2024-01-01", "Buy", "5", "20"),
            trade("JJJ", "2026-02-01", "Sell", "5", "24"),
            trade("KKK", "2025-10-01", "Buy", "4", "15"),
            trade("KKK", "2026-03-01", "Sell", "4", "10"),
        ]
        disposals, _, warnings = run(trades)
        self.assertEqual(warnings, [])
        s = fy_summary(disposals, 2026)
        # III short gain: proceeds 119 - cost 101 = 18
        # JJJ long gain: 120 - 100 = 20
        # KKK loss: 40 - 60 = -20
        # Losses offset short first (18), then long (2); discount 50% of remaining 18.
        self.assertEqual(s["short"], Decimal("18.00"))
        self.assertEqual(s["long"], Decimal("20.00"))
        self.assertEqual(s["losses"], Decimal("20.00"))
        self.assertEqual(s["total_gains"], Decimal("38.00"))
        self.assertEqual(s["discount_amount"], Decimal("9.00"))
        self.assertEqual(s["net"], Decimal("9.00"))


def col_letter(index):
    name = ""
    n = index + 1
    while n:
        n, rem = divmod(n - 1, 26)
        name = chr(65 + rem) + name
    return name


def write_xlsx(path, sheets, shared=None, target_prefix=""):
    """Write a minimal synthetic workbook for the stdlib xlsx reader."""
    shared = shared or []
    workbook_sheets = []
    rels = []
    with zipfile.ZipFile(path, "w") as archive:
        if shared:
            items = "".join(f"<si><t>{value}</t></si>" for value in shared)
            archive.writestr(
                "xl/sharedStrings.xml",
                '<?xml version="1.0"?>'
                '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f"{items}</sst>",
            )
        for i, (name, rows) in enumerate(sheets.items(), start=1):
            rid = f"rId{i}"
            target = f"{target_prefix}worksheets/sheet{i}.xml"
            workbook_sheets.append(f'<sheet name="{name}" sheetId="{i}" r:id="{rid}"/>')
            rels.append(
                f'<Relationship Id="{rid}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="{target}"/>'
            )
            xml_rows = []
            for r_idx, row in enumerate(rows, start=1):
                cells = []
                for c_idx, value in enumerate(row):
                    ref = f"{col_letter(c_idx)}{r_idx}"
                    if value is None:
                        continue
                    if isinstance(value, tuple) and value[0] == "s":
                        cells.append(f'<c r="{ref}" t="s"><v>{value[1]}</v></c>')
                    elif isinstance(value, tuple) and value[0] == "inline":
                        cells.append(
                            f'<c r="{ref}" t="inlineStr"><is><t>{value[1]}</t></is></c>'
                        )
                    else:
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                xml_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
            archive.writestr(
                f"xl/worksheets/sheet{i}.xml",
                '<?xml version="1.0"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f'<sheetData>{"".join(xml_rows)}</sheetData></worksheet>',
            )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(workbook_sheets)}</sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(rels)}</Relationships>',
        )


class TestWorkbookAndCli(unittest.TestCase):
    def test_read_xlsx_inline_and_shared_strings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "book.xlsx"
            write_xlsx(
                path,
                {
                    "Combined": [
                        [("s", 0), ("inline", "Market"), None],
                        ["SYN", "ASX", "note"],
                    ]
                },
                shared=["Code"],
                target_prefix="xl/",
            )
            sheets = read_xlsx(path)
        self.assertEqual(sheets["Combined"][0][0], "Code")
        self.assertEqual(sheets["Combined"][0][1], "Market")
        self.assertEqual(sheets["Combined"][1][0], "SYN")

    def test_load_trades_xlsx_combined_sheet(self):
        header = [
            "Code", "Market", "Name", "Date", "Type", "Qty", "Price",
            "Currency", "Notes", "Brokerage", "Brokerage Currency", "Fx", "Extra",
        ]
        row = [
            "SYN", "ASX", "Synthetic", "2025-08-01", "Buy", "2", "10.50",
            "AUD", "", "1.00", "AUD", "1", "",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trades.xlsx"
            write_xlsx(path, {"Combined": [header, row, ["Total"]]})
            trades = load_trades(str(path))
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["qty"], Decimal(2))
        self.assertEqual(trades[0]["price"], Decimal("10.50"))
        self.assertEqual(trades[0]["brokerage"], Decimal("1.00"))

    def test_income_summary_uses_decimal_and_fy_window(self):
        # Excel serial 45839 = 2025-07-01; 45474 = 2024-07-01 (outside FY2026)
        rows = [
            [],
            ["Non Trust Income"],
            ["Code", "Name", "Paid", "Unfranked", "Comments"],
            ["SYN", "Synthetic", "45839", "12.34", ""],
            ["OLD", "Outside", "45474", "99.00", ""],
            ["BAD", "Bad date", "nope", "1.00", ""],
            ["TXT", "Bad amount", "45839", "n/a", ""],
            ["Total"],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "income.xlsx"
            write_xlsx(path, {"Income": rows})
            totals = income_summary(str(path), 2026)
        self.assertEqual(totals["Non Trust Income"]["Unfranked"], Decimal("12.34"))

    def test_cli_fy_holdings_parcels_and_income(self):
        trades_txt = (
            "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
            "SYN,ASX,Synthetic,2024-01-01,Buy,2,10,AUD,0,AUD,1\n"
            "SYN,ASX,Synthetic,2026-02-01,Sell,-1,12,AUD,0,AUD,1\n"
            "SHT,ASX,Synthetic,2025-08-01,Buy,1,10,AUD,0,AUD,1\n"
            "SHT,ASX,Synthetic,2025-09-01,Sell,-1,12,AUD,0,AUD,1\n"
            "LOS,ASX,Synthetic,2025-10-01,Buy,1,10,AUD,0,AUD,1\n"
            "LOS,ASX,Synthetic,2026-03-01,Sell,-1,8,AUD,0,AUD,1\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = Path(tmp) / "trades.txt"
            parcels_path = Path(tmp) / "out-parcels.txt"
            income_path = Path(tmp) / "income.xlsx"
            trades_path.write_text(trades_txt)
            write_xlsx(
                income_path,
                {"Income": [
                    ["Trust Income"],
                    ["Code", "Name", "Paid", "Franked"],
                    ["SYN", "Synthetic", "45839", "5.50"],
                ]},
            )
            stdout = io.StringIO()
            with patch.object(sys, "argv", ["cgt.py", str(trades_path), "--fy", "2026", "--parcels", str(parcels_path)]), redirect_stdout(stdout):
                main()
            report = stdout.getvalue()
            self.assertIn("Total gains (18H):", report)
            self.assertIn("Net capital gain (18A):", report)
            self.assertIn("SHT.ASX", report)
            self.assertIn("LOS.ASX", report)
            self.assertTrue(parcels_path.exists())

            stdout = io.StringIO()
            with patch.object(sys, "argv", ["cgt.py", str(trades_path), "--holdings"]), redirect_stdout(stdout):
                main()
            self.assertIn("SYN.ASX", stdout.getvalue())

            stdout = io.StringIO()
            with patch.object(sys, "argv", ["cgt.py", "--income", str(income_path), "--fy", "2026"]), redirect_stdout(stdout):
                main()
            self.assertIn("Franked: $5.50", stdout.getvalue())

    def test_cli_requires_trades_or_fy(self):
        with patch.object(sys, "argv", ["cgt.py"]), self.assertRaises(SystemExit):
            main()
        with patch.object(sys, "argv", ["cgt.py", "--income", "missing.xlsx"]), self.assertRaises(SystemExit):
            main()
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = Path(tmp) / "trades.txt"
            trades_path.write_text(
                "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
            )
            with patch.object(sys, "argv", ["cgt.py", str(trades_path)]), self.assertRaises(SystemExit):
                main()


class TestWarningsAndBoundaries(unittest.TestCase):
    def test_split_without_holding_warns(self):
        _, _, warnings = run([trade("ZZZ", "2025-01-01", "Split", "1", "0")])
        self.assertTrue(any("Split with no holding" in w for w in warnings))

    def test_oversell_raises_naming_symbol_date_sold_and_held(self):
        trades = [
            trade("YYY", "2025-01-01", "Buy", "1", "10"),
            trade("YYY", "2025-08-01", "Sell", "2", "12"),
        ]
        with self.assertRaises(TradeError) as ctx:
            run(trades)
        message = str(ctx.exception)
        self.assertIn("Oversell YYY", message)
        self.assertIn("2025-08-01", message)
        self.assertIn("sold 2", message)
        self.assertIn("held 1", message)

    def test_leap_day_parcel_uses_day_count(self):
        trades = [
            trade("LEAP", "2024-02-29", "Buy", "1", "10"),
            trade("LEAP", "2025-03-01", "Sell", "1", "12"),
        ]
        disposals, _, _ = run(trades)
        self.assertTrue(disposals[0]["long_term"])

    def test_empty_fy_summary_is_zero(self):
        s = fy_summary([], 2026)
        self.assertEqual(s["total_gains"], Decimal(0))
        self.assertEqual(s["net"], Decimal(0))
        self.assertEqual(s["carried_forward"], Decimal(0))

    def test_cli_prints_run_warnings(self):
        trades_txt = (
            "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
            "SYN,ASX,Synthetic,2025-01-01,Split,1,0,AUD,0,AUD,1\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = Path(tmp) / "trades.txt"
            trades_path.write_text(trades_txt)
            stderr = io.StringIO()
            stdout = io.StringIO()
            with patch.object(sys, "argv", ["cgt.py", str(trades_path), "--fy", "2026"]), redirect_stdout(stdout), redirect_stderr(stderr):
                main()
            self.assertIn("WARNING:", stderr.getvalue())


def dsum_qty(parcels):
    total = D(0)
    for queue in parcels.values():
        for parcel in queue:
            total += parcel[1]
    return total


if __name__ == "__main__":
    unittest.main()
