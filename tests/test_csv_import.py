import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from divvy_ui.csv_import import (
    CsvImportError,
    load_trades_from_csv_text,
    validate_csv_text,
)

HEADER = "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
VALID_ROW = "SYNA,ASX,SYNTHETIC Demo Aussie Fund,2024-03-01,Buy,100,10.00,AUD,10,AUD,1\n"


class CsvImportValidationTests(unittest.TestCase):
    def test_valid_csv_loads_through_existing_engine_parser(self):
        trades = load_trades_from_csv_text(HEADER + VALID_ROW)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["code"], "SYNA")
        self.assertEqual(trades[0]["type"], "Buy")
        self.assertEqual(str(trades[0]["qty"]), "100")

    def test_empty_file_is_rejected(self):
        _, errors = validate_csv_text("")
        self.assertTrue(errors)
        self.assertIn("empty", errors[0]["message"].lower())

    def test_missing_columns_are_reported(self):
        _, errors = validate_csv_text("code,market,date\nSYNA,ASX,2024-03-01\n")
        self.assertEqual(errors[0]["field"], "header")
        self.assertIn("Missing required columns", errors[0]["message"])
        self.assertIn("fx_rate", errors[0]["message"])

    def test_invalid_rows_are_reported_with_line_numbers(self):
        csv_text = (
            HEADER
            + VALID_ROW
            + "SYNB,ASX,SYNTHETIC Demo Bank,15-08-2025,Buy,50,20,AUD,10,AUD,1\n"
            + "SYNC,NASDAQ,SYNTHETIC Demo Chip Co,2025-09-01,Swap,10,50,USD,5,USD,0.65\n"
            + "SYND,CRYPTO,SYNTHETIC Demo Coin,2025-11-01,Buy,abc,1,SYND,2,AUD,80000\n"
            + "SYNE,NASDAQ,SYNTHETIC Missing FX,2025-12-01,Buy,1,10,USD,0,USD,\n"
        )
        _, errors = validate_csv_text(csv_text)
        by_line = {(err["line"], err["field"]): err["message"] for err in errors}
        self.assertIn((3, "date"), by_line)
        self.assertIn((4, "type"), by_line)
        self.assertIn((5, "qty"), by_line)
        self.assertIn((6, "fx_rate"), by_line)

    def test_aud_buy_does_not_require_fx_rate(self):
        csv_text = HEADER + "SYNA,ASX,SYNTHETIC,2024-03-01,Buy,1,10,AUD,0,AUD,\n"
        trades = load_trades_from_csv_text(csv_text)
        self.assertEqual(len(trades), 1)
        self.assertIsNone(trades[0]["fx"])

    def test_invalid_csv_does_not_load_trades(self):
        with self.assertRaises(CsvImportError) as ctx:
            load_trades_from_csv_text(
                HEADER + "SYNC,NASDAQ,SYNTHETIC,2024-03-01,Buy,100,10,USD,10,USD,\n"
            )
        self.assertTrue(ctx.exception.errors)
        self.assertEqual(ctx.exception.errors[0]["field"], "fx_rate")

    def test_header_only_csv_is_valid_and_empty(self):
        normalised, errors = validate_csv_text(HEADER)
        self.assertEqual(errors, [])
        trades = load_trades_from_csv_text(HEADER)
        self.assertEqual(trades, [])
        self.assertIn("code,market,name", normalised)

    def test_bom_and_windows_newlines_are_accepted(self):
        text = "\ufeff" + HEADER.replace("\n", "\r\n") + VALID_ROW.replace("\n", "\r\n")
        trades = load_trades_from_csv_text(text)
        self.assertEqual(len(trades), 1)

    def test_adjustment_requires_zero_qty(self):
        csv_text = HEADER + "SYNA,ASX,SYNTHETIC Demo Aussie Fund,2025-06-30,Adjustment,5,12.00,AUD,0,AUD,1\n"
        _, errors = validate_csv_text(csv_text)
        self.assertTrue(any(err["field"] == "qty" for err in errors))

    def test_demo_sample_is_valid(self):
        demo = (ROOT / "samples" / "demo-trades.synthetic.csv").read_text(encoding="utf-8")
        trades = load_trades_from_csv_text(demo)
        self.assertGreaterEqual(len(trades), 1)
        self.assertTrue(all("SYNTHETIC" in (t.get("name") or "") for t in trades))


if __name__ == "__main__":
    unittest.main()
