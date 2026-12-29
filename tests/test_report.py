import json
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cgt import fy_summary, run
from divvy_ui.csv_import import load_trades_from_csv_text
from divvy_ui.report import (
    build_report,
    eofy_from_summary,
    holdings_from_parcels,
)


class ReportShapingTests(unittest.TestCase):
    def test_eofy_labels_come_from_fy_summary_not_a_second_calculator(self):
        fixture = json.loads((ROOT / "tests" / "fy2026_totals.json").read_text())
        disposals = [
            {"sale_date": date(2026, 1, 15), "gain": Decimal("6420.49"), "long_term": False,
             "code": "SYNX", "market": "ASX", "name": "SYNTHETIC", "purchase_date": date(2025, 8, 1),
             "qty": Decimal(1), "cost_base": Decimal(1), "proceeds": Decimal(1)},
            {"sale_date": date(2026, 2, 15), "gain": Decimal("3579.51"), "long_term": True,
             "code": "SYNY", "market": "ASX", "name": "SYNTHETIC", "purchase_date": date(2024, 1, 1),
             "qty": Decimal(1), "cost_base": Decimal(1), "proceeds": Decimal(1)},
            {"sale_date": date(2026, 3, 15), "gain": Decimal("-2000.00"), "long_term": False,
             "code": "SYNZ", "market": "ASX", "name": "SYNTHETIC", "purchase_date": date(2025, 9, 1),
             "qty": Decimal(1), "cost_base": Decimal(1), "proceeds": Decimal(1)},
        ]
        summary = fy_summary(disposals, fixture["fy"])
        eofy = eofy_from_summary(summary)
        self.assertEqual(Decimal(eofy["label_18h"]), Decimal(fixture["total_gains_18H"]))
        self.assertEqual(Decimal(eofy["label_18a"]), Decimal(fixture["net_capital_gain_18A"]))
        self.assertEqual(Decimal(eofy["label_18v"]), Decimal(0))
        self.assertEqual(Decimal(eofy["label_18h"]), summary["total_gains"])
        self.assertEqual(Decimal(eofy["label_18a"]), summary["net"])
        self.assertEqual(Decimal(eofy["label_18v"]), summary["carried_forward"])

    def test_demo_report_matches_engine_outputs(self):
        demo = (ROOT / "samples" / "demo-trades.synthetic.csv").read_text(encoding="utf-8")
        trades = load_trades_from_csv_text(demo)
        report = build_report(trades, 2026)
        disposals, parcels, warnings = run(trades)
        summary = fy_summary(disposals, 2026)
        holdings = holdings_from_parcels(parcels, trades)

        self.assertEqual(report["warnings"], warnings)
        self.assertEqual(Decimal(report["eofy"]["label_18h"]), summary["total_gains"])
        self.assertEqual(Decimal(report["eofy"]["label_18a"]), summary["net"])
        self.assertEqual(Decimal(report["eofy"]["label_18v"]), summary["carried_forward"])
        self.assertEqual(len(report["holdings"]), len(holdings))
        self.assertEqual(report["holdings"], holdings)
        self.assertFalse(report["empty"]["no_trades"])
        self.assertFalse(report["empty"]["no_holdings"])
        self.assertFalse(report["empty"]["no_disposals_in_fy"])
        self.assertEqual(report["engine"]["label_map"]["18H"], "fy_summary.total_gains")
        self.assertEqual(report["engine"]["label_map"]["18A"], "fy_summary.net")
        self.assertEqual(report["engine"]["label_map"]["18V"], "fy_summary.carried_forward")

    def test_empty_trades_produce_empty_states(self):
        report = build_report([], 2026)
        self.assertTrue(report["empty"]["no_trades"])
        self.assertTrue(report["empty"]["no_holdings"])
        self.assertTrue(report["empty"]["no_disposals_in_fy"])
        self.assertEqual(Decimal(report["eofy"]["label_18h"]), Decimal(0))
        self.assertEqual(Decimal(report["eofy"]["label_18a"]), Decimal(0))
        self.assertEqual(Decimal(report["eofy"]["label_18v"]), Decimal(0))

    def test_fy_with_no_disposals_keeps_holdings(self):
        demo = (ROOT / "samples" / "demo-trades.synthetic.csv").read_text(encoding="utf-8")
        trades = load_trades_from_csv_text(demo)
        report = build_report(trades, 2024)
        self.assertFalse(report["empty"]["no_holdings"])
        self.assertTrue(report["empty"]["no_disposals_in_fy"])
        self.assertEqual(report["eofy"]["disposal_count"], 0)


if __name__ == "__main__":
    unittest.main()
