import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cgt import D, MethodError, compare_methods, fy_summary, main, run

FIXTURE = Path(__file__).parent / "fy2026_totals.json"


def trade(code, day, typ, qty, price="0", **kwargs):
    return {
        "code": code,
        "market": kwargs.get("market", "ASX"),
        "name": kwargs.get("name", "SYNTHETIC"),
        "date": day if isinstance(day, date) else date.fromisoformat(day),
        "type": typ,
        "qty": D(qty),
        "price": D(price) if price is not None else None,
        "currency": kwargs.get("currency", "AUD"),
        "brokerage": D(kwargs.get("brokerage", 0)),
        "brokerage_currency": kwargs.get("brokerage_currency", "AUD"),
        "fx": D(kwargs.get("fx", 1)),
    }


def mixed_parcels():
    """Two synthetic parcels with different cost bases and holding periods."""
    return [
        trade("SYNM", "2024-01-01", "Buy", "10", "10"),
        trade("SYNM", "2025-08-01", "Buy", "10", "20"),
        trade("SYNM", "2026-02-01", "Sell", "10", "15"),
    ]


class TestParcelMethods(unittest.TestCase):
    def test_fifo_sells_the_oldest_parcel(self):
        disposals, parcels, warnings = run(mixed_parcels(), method="fifo")
        self.assertEqual(warnings, [])
        self.assertEqual(len(disposals), 1)
        self.assertEqual(disposals[0]["parcel_id"], 1)
        self.assertEqual(disposals[0]["cost_base"], D(100))
        self.assertEqual(disposals[0]["gain"], D(50))
        self.assertTrue(disposals[0]["long_term"])
        leftover = parcels[("ASX", "SYNM")]
        self.assertEqual(len(leftover), 1)
        self.assertEqual(leftover[0][3], 2)

    def test_lifo_sells_the_newest_parcel(self):
        disposals, parcels, warnings = run(mixed_parcels(), method="lifo")
        self.assertEqual(warnings, [])
        self.assertEqual(disposals[0]["parcel_id"], 2)
        self.assertEqual(disposals[0]["cost_base"], D(200))
        self.assertEqual(disposals[0]["gain"], D(-50))
        self.assertFalse(disposals[0]["long_term"])
        leftover = parcels[("ASX", "SYNM")]
        self.assertEqual(leftover[0][3], 1)

    def test_min_cgt_prefers_the_loss_parcel(self):
        disposals, _, warnings = run(mixed_parcels(), method="min_cgt")
        self.assertEqual(warnings, [])
        self.assertEqual(disposals[0]["parcel_id"], 2)
        self.assertEqual(disposals[0]["gain"], D(-50))

    def test_max_discount_prefers_the_long_term_parcel(self):
        disposals, _, warnings = run(mixed_parcels(), method="max_discount")
        self.assertEqual(warnings, [])
        self.assertEqual(disposals[0]["parcel_id"], 1)
        self.assertTrue(disposals[0]["long_term"])
        self.assertEqual(disposals[0]["gain"], D(50))

    def test_specific_parcel_uses_picks_file_rows(self):
        picks = [{
            "code": "SYNM",
            "market": "ASX",
            "sale_date": date(2026, 2, 1),
            "parcel_id": 2,
            "qty": D(10),
        }]
        disposals, parcels, warnings = run(
            mixed_parcels(), method="specific", parcel_picks=picks)
        self.assertEqual(warnings, [])
        self.assertEqual(disposals[0]["parcel_id"], 2)
        self.assertEqual(disposals[0]["gain"], D(-50))
        self.assertEqual(parcels[("ASX", "SYNM")][0][3], 1)

    def test_specific_parcel_uses_sell_row_parcel_id(self):
        trades = mixed_parcels()
        trades[-1]["parcel_id"] = 2
        disposals, _, warnings = run(trades, method="specific")
        self.assertEqual(warnings, [])
        self.assertEqual(disposals[0]["parcel_id"], 2)

    def test_specific_picks_can_span_two_parcels(self):
        trades = mixed_parcels()
        trades[-1]["qty"] = D(15)
        picks = [
            {"code": "SYNM", "market": "ASX", "sale_date": date(2026, 2, 1),
             "parcel_id": 1, "qty": D(5)},
            {"code": "SYNM", "market": "ASX", "sale_date": date(2026, 2, 1),
             "parcel_id": 2, "qty": D(10)},
        ]
        disposals, parcels, warnings = run(
            trades, method="specific", parcel_picks=picks)
        self.assertEqual(warnings, [])
        self.assertEqual([row["parcel_id"] for row in disposals], [1, 2])
        self.assertEqual(sum(row["qty"] for row in disposals), D(15))
        leftover = parcels[("ASX", "SYNM")]
        self.assertEqual(len(leftover), 1)
        self.assertEqual(leftover[0][3], 1)
        self.assertEqual(leftover[0][1], D(5))

    def test_specific_without_picks_raises(self):
        with self.assertRaises(MethodError):
            run(mixed_parcels(), method="specific")

    def test_unknown_method_raises(self):
        with self.assertRaises(MethodError):
            run(mixed_parcels(), method="average")

    def test_default_run_stays_fifo(self):
        default, _, _ = run(mixed_parcels())
        fifo, _, _ = run(mixed_parcels(), method="fifo")
        self.assertEqual(default[0]["parcel_id"], fifo[0]["parcel_id"])
        self.assertEqual(default[0]["gain"], fifo[0]["gain"])

    def test_fy2026_fixture_still_exact_under_default_fifo(self):
        import json
        fx = json.loads(FIXTURE.read_text())
        disposals = [
            {"sale_date": date(2026, 1, 15), "gain": Decimal("6420.49"), "long_term": False},
            {"sale_date": date(2026, 2, 15), "gain": Decimal("3579.51"), "long_term": True},
            {"sale_date": date(2026, 3, 15), "gain": Decimal("-2000.00"), "long_term": False},
        ]
        summary = fy_summary(disposals, fx["fy"])
        self.assertEqual(summary["total_gains"], Decimal(fx["total_gains_18H"]))
        self.assertEqual(summary["net"], Decimal(fx["net_capital_gain_18A"]))
        self.assertEqual(fx["total_gains_18H"], "10000.00")
        self.assertEqual(fx["net_capital_gain_18A"], "6210.24")


class TestMethodComparison(unittest.TestCase):
    def test_compare_methods_reports_different_fy_totals(self):
        rows = compare_methods(mixed_parcels(), 2026)
        by_method = {row["method"]: row["summary"] for row in rows}
        self.assertEqual(set(by_method), {"fifo", "lifo", "min_cgt", "max_discount"})
        self.assertEqual(by_method["fifo"]["total_gains"], Decimal("50.00"))
        self.assertEqual(by_method["fifo"]["net"], Decimal("25.00"))
        self.assertEqual(by_method["max_discount"]["net"], Decimal("25.00"))
        self.assertEqual(by_method["lifo"]["total_gains"], Decimal("0.00"))
        self.assertEqual(by_method["lifo"]["carried_forward"], Decimal("50.00"))
        self.assertEqual(by_method["min_cgt"]["carried_forward"], Decimal("50.00"))

    def test_compare_includes_specific_when_picks_are_supplied(self):
        picks = [{
            "code": "SYNM",
            "market": "ASX",
            "sale_date": date(2026, 2, 1),
            "parcel_id": 2,
            "qty": D(10),
        }]
        rows = compare_methods(mixed_parcels(), 2026, parcel_picks=picks)
        methods = [row["method"] for row in rows]
        self.assertIn("specific", methods)
        specific = next(row["summary"] for row in rows if row["method"] == "specific")
        self.assertEqual(specific["carried_forward"], Decimal("50.00"))


class TestParcelMethodCli(unittest.TestCase):
    def _write_trades(self, directory):
        path = Path(directory) / "trades.txt"
        path.write_text(
            "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
            "SYNM,ASX,SYNTHETIC,2024-01-01,Buy,10,10,AUD,0,AUD,1\n"
            "SYNM,ASX,SYNTHETIC,2025-08-01,Buy,10,20,AUD,0,AUD,1\n"
            "SYNM,ASX,SYNTHETIC,2026-02-01,Sell,-10,15,AUD,0,AUD,1\n"
        )
        return path

    def test_cli_compare_prints_each_method(self):
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = self._write_trades(tmp)
            stdout = io.StringIO()
            with patch.object(
                sys, "argv",
                ["cgt.py", str(trades_path), "--fy", "2026", "--compare"],
            ), redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                main()
            report = stdout.getvalue()
            self.assertIn("CGT method comparison FY2026", report)
            self.assertIn("fifo", report)
            self.assertIn("lifo", report)
            self.assertIn("min_cgt", report)
            self.assertIn("max_discount", report)
            self.assertIn("$50.00", report)
            self.assertIn("$25.00", report)

    def test_cli_lifo_changes_the_locked_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = self._write_trades(tmp)
            stdout = io.StringIO()
            with patch.object(
                sys, "argv",
                ["cgt.py", str(trades_path), "--fy", "2026", "--method", "lifo"],
            ), redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                main()
            report = stdout.getvalue()
            self.assertIn("lifo", report)
            self.assertIn("Losses carried fwd (18V): $50.00", report)

    def test_cli_holdings_lists_parcel_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = Path(tmp) / "trades.txt"
            trades_path.write_text(
                "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
                "SYNM,ASX,SYNTHETIC,2024-01-01,Buy,10,10,AUD,0,AUD,1\n"
            )
            stdout = io.StringIO()
            with patch.object(
                sys, "argv", ["cgt.py", str(trades_path), "--holdings"],
            ), redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                main()
            self.assertIn("parcel 1:", stdout.getvalue())

    def test_cli_specific_picks_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = self._write_trades(tmp)
            picks_path = Path(tmp) / "picks.txt"
            picks_path.write_text(
                "code,market,sale_date,parcel_id,qty\n"
                "SYNM,ASX,2026-02-01,2,10\n"
            )
            stdout = io.StringIO()
            with patch.object(
                sys, "argv",
                ["cgt.py", str(trades_path), "--fy", "2026",
                 "--method", "specific", "--parcel-picks", str(picks_path)],
            ), redirect_stdout(stdout), redirect_stderr(io.StringIO()):
                main()
            self.assertIn("specific", stdout.getvalue())
            self.assertIn("Losses carried fwd (18V): $50.00", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
