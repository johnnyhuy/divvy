import csv
import io
import unittest
from decimal import Decimal

from cgt import TradeError
from divvy_ui.csv_import import load_trades_from_csv_text
from divvy_ui.historical_cost import export_csv, historical_cost
from divvy_ui.report import build_report

HEADER = "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"


def trade(code, when, kind, qty, price, market="ASX", brokerage=0):
    return f"{code},{market},SYNTHETIC,{when},{kind},{qty},{price},AUD,{brokerage},AUD,1\n"


def load(*rows):
    return load_trades_from_csv_text(HEADER + "".join(rows))


class HistoricalCostTests(unittest.TestCase):
    def test_fy_cutoffs_disposals_split_adjustment_and_closed_positions(self):
        trades = load(
            trade("SYNA", "2025-06-30", "Buy", 10, 10, brokerage=2),
            trade("SYNA", "2025-07-01", "Split", 10, ""),
            trade("SYNA", "2025-10-01", "Adjustment", 0, -2),
            trade("SYNA", "2026-06-30", "Sell", -5, 8),
            trade("SYNA", "2026-07-01", "Sell", -15, 8),
            trade("SYNB", "2025-01-01", "Buy", 2, 10),
            trade("SYNB", "2025-07-01", "Sell", -2, 15),
            trade("SYNC", "2025-09-01", "Buy", 1, 30),
            trade("SYNC", "2025-09-02", "Sell", -1, 40),
            trade("SYND", "2026-07-01", "Buy", 1, 99),
        )
        report = historical_cost(trades, 2026)
        self.assertEqual(report["opening_as_of"], "2025-06-30")
        self.assertEqual(report["closing_as_of"], "2026-06-30")
        by_code = {r["code"]: r for r in report["rows"]}
        self.assertEqual(set(by_code), {"SYNA", "SYNB", "SYNC"})
        a = by_code["SYNA"]
        self.assertEqual(Decimal(a["opening_qty"]), 10)
        self.assertEqual(Decimal(a["closing_qty"]), 15)
        self.assertEqual(Decimal(a["opening_cost_aud"]), 102)
        self.assertEqual(Decimal(a["net_additions_and_adjustments_aud"]), -2)
        self.assertEqual(Decimal(a["disposed_cost_aud"]), 25)
        self.assertEqual(Decimal(a["closing_cost_aud"]), 75)
        self.assertEqual(Decimal(by_code["SYNB"]["closing_cost_aud"]), 0)
        self.assertEqual(Decimal(by_code["SYNC"]["disposed_cost_aud"]), 30)
        self.assertEqual(report["totals"]["closing_cost_aud_display"], "$75.00")
        self.assertEqual(len(list(csv.DictReader(io.StringIO(report["csv"])))), 3)

    def test_same_symbol_in_different_markets_and_future_only(self):
        trades = load(
            trade("SYNA", "2025-06-30", "Buy", 1, 10),
            trade("SYNA", "2025-07-01", "Buy", 2, 20, market="SYNMARKET"),
            trade("SYNA", "2026-07-01", "Buy", 3, 30),
        )
        self.assertEqual(len(historical_cost(trades, 2026)["rows"]), 2)
        self.assertEqual(historical_cost(trades, 2024)["rows"], [])
        report = build_report(trades, 2026)
        self.assertEqual(len(report["holdings"]), 2)
        self.assertEqual(report["historical_cost"]["totals"]["closing_cost_aud_display"], "$50.00")

    def test_warning_blocks_export_but_future_warning_does_not_contaminate_fy(self):
        trade_rows = [
            trade("SYNA", "2025-06-30", "Buy", 1, 10),
            trade("SYNZ", "2026-07-01", "Split", 2, ""),
        ]
        report = historical_cost(load(*trade_rows), 2026)
        self.assertFalse(report["warnings"])
        self.assertTrue(report["csv"])
        report = historical_cost(load(*trade_rows), 2027)
        self.assertTrue(report["warnings"])
        self.assertEqual(report["rows"], [])
        self.assertNotIn("csv", report)
        with self.assertRaises(ValueError):
            export_csv(report)

    def test_oversell_is_a_hard_error_only_when_included_in_replay(self):
        trades = load(
            trade("SYNA", "2026-06-30", "Buy", 1, 10),
            trade("SYNA", "2026-07-01", "Sell", 2, 20),
        )
        self.assertTrue(historical_cost(trades, 2026)["csv"])
        with self.assertRaisesRegex(TradeError, "Oversell SYNA"):
            historical_cost(trades, 2027)

    def test_csv_formula_guard_and_exact_decimal(self):
        report = historical_cost(load(trade("=SYNA", "2025-07-01", "Buy", "0.3", "1.234")), 2026)
        row = next(csv.DictReader(io.StringIO(report["csv"])))
        self.assertEqual(row["code"], "'=SYNA")
        self.assertEqual(Decimal(row["closing_cost_aud"]), Decimal("0.3702"))
        self.assertEqual(report["rows"][0]["code"], "=SYNA")

    def test_stable_same_day_input_order(self):
        report = historical_cost(load(
            trade("SYNA", "2025-07-01", "Buy", 1, 10),
            trade("SYNA", "2025-07-01", "Buy", 1, 20),
            trade("SYNA", "2025-07-01", "Sell", -1, 30),
        ), 2026)
        self.assertEqual(Decimal(report["rows"][0]["disposed_cost_aud"]), 10)
        self.assertEqual(Decimal(report["rows"][0]["closing_cost_aud"]), 20)


if __name__ == "__main__":
    unittest.main()
