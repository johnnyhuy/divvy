"""Oversell, FX and parcel guards (issue #9). Synthetic fixtures only."""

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
from cgt import D, TradeError, aud_amount, load_trades, main, run

HEADER = (
    "code,market,name,date,type,qty,price,currency,"
    "brokerage,brokerage_currency,fx_rate\n"
)


def trade(code, day, typ, qty, price="0", **kwargs):
    return {
        "code": code,
        "market": kwargs.get("market", "ASX"),
        "name": kwargs.get("name", "SYNTHETIC"),
        "date": day if isinstance(day, date) else date.fromisoformat(day),
        "type": typ,
        "qty": D(qty),
        "price": None if price is None else D(price),
        "currency": kwargs.get("currency", "AUD"),
        "brokerage": D(kwargs.get("brokerage", 0)),
        "brokerage_currency": kwargs.get("brokerage_currency", "AUD"),
        "fx": kwargs["fx"] if "fx" in kwargs else D(1),
    }


class TestFxGuards(unittest.TestCase):
    def test_usd_missing_fx_raises(self):
        with self.assertRaises(TradeError) as ctx:
            run([trade("SYNC", "2025-09-01", "Buy", "1", "10",
                       currency="USD", fx=None)])
        self.assertIn("missing FX rate", str(ctx.exception))
        self.assertIn("SYNC", str(ctx.exception))

    def test_usd_zero_negative_nan_and_inf_fx_raise(self):
        for bad in ("0", "-0.65", "NaN", "Infinity", "-Infinity"):
            with self.subTest(fx=bad), self.assertRaises(TradeError):
                run([trade("SYNC", "2025-09-01", "Buy", "1", "10",
                           currency="USD", fx=bad)])

    def test_crypto_missing_fx_raises(self):
        with self.assertRaises(TradeError) as ctx:
            aud_amount("0.5", "1", "SYND", "0", "AUD", None, True)
        self.assertIn("missing FX rate", str(ctx.exception))

    def test_aud_run_does_not_require_fx(self):
        trades = [
            trade("SYNA", "2024-03-01", "Buy", "2", "10", fx=None),
            trade("SYNA", "2025-10-01", "Sell", "-1", "12", fx=None),
        ]
        disposals, parcels, warnings = run(trades)
        self.assertEqual(warnings, [])
        self.assertEqual(len(disposals), 1)
        self.assertEqual(disposals[0]["cost_base"], D(10))
        self.assertEqual(sum(p[1] for p in parcels[("ASX", "SYNA")]), D(1))


class TestQuantityPriceAndFeeGuards(unittest.TestCase):
    def test_zero_and_negative_buy_quantity_raise(self):
        for qty in ("0", "-1"):
            with self.subTest(qty=qty), self.assertRaises(TradeError) as ctx:
                run([trade("SYNA", "2024-03-01", "Buy", qty, "10")])
            self.assertIn("quantity", str(ctx.exception).lower())

    def test_zero_sell_quantity_raises(self):
        trades = [
            trade("SYNA", "2024-03-01", "Buy", "1", "10"),
            trade("SYNA", "2025-10-01", "Sell", "0", "12"),
        ]
        with self.assertRaises(TradeError):
            run(trades)

    def test_negative_price_and_brokerage_raise(self):
        with self.assertRaises(TradeError) as ctx:
            run([trade("SYNA", "2024-03-01", "Buy", "1", "-10")])
        self.assertIn("price cannot be negative", str(ctx.exception))
        with self.assertRaises(TradeError) as ctx:
            run([trade("SYNA", "2024-03-01", "Buy", "1", "10", brokerage="-1")])
        self.assertIn("brokerage cannot be negative", str(ctx.exception))

    def test_negative_split_quantity_raises(self):
        trades = [
            trade("SYNA", "2024-03-01", "Buy", "1", "10"),
            trade("SYNA", "2024-06-01", "Split", "-1", "0"),
        ]
        with self.assertRaises(TradeError):
            run(trades)

    def test_adjustment_may_reduce_cost_base_but_not_below_zero(self):
        ok = [
            trade("SYNA", "2024-03-01", "Buy", "1", "10"),
            trade("SYNA", "2024-06-01", "Adjustment", "0", "-3"),
            trade("SYNA", "2025-10-01", "Sell", "1", "10"),
        ]
        disposals, _, warnings = run(ok)
        self.assertEqual(warnings, [])
        self.assertEqual(disposals[0]["cost_base"], D(7))

        too_far = [
            trade("SYNA", "2024-03-01", "Buy", "1", "10"),
            trade("SYNA", "2024-06-01", "Adjustment", "0", "-11"),
        ]
        with self.assertRaises(TradeError) as ctx:
            run(too_far)
        self.assertIn("negative parcel cost base", str(ctx.exception))


class TestCliGuards(unittest.TestCase):
    def test_cli_exits_on_oversell_without_printing_a_report(self):
        csv_text = (
            HEADER
            + "SYNA,ASX,SYNTHETIC,2024-03-01,Buy,1,10,AUD,0,AUD,1\n"
            + "SYNA,ASX,SYNTHETIC,2025-10-01,Sell,-2,12,AUD,0,AUD,1\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trades.txt"
            path.write_text(csv_text)
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch.object(sys, "argv", ["cgt.py", str(path), "--fy", "2026"]), \
                    redirect_stdout(stdout), redirect_stderr(stderr), \
                    self.assertRaises(SystemExit) as ctx:
                main()
        self.assertIn("Oversell SYNA", str(ctx.exception))
        self.assertIn("sold 2", str(ctx.exception))
        self.assertIn("held 1", str(ctx.exception))
        self.assertNotIn("Net capital gain", stdout.getvalue())

    def test_load_trades_keeps_missing_aud_fx_as_none(self):
        csv_text = HEADER + "SYNA,ASX,SYNTHETIC,2024-03-01,Buy,1,10,AUD,0,AUD,\n"
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
            handle.write(csv_text)
            path = handle.name
        try:
            trades = load_trades(path)
        finally:
            Path(path).unlink()
        self.assertIsNone(trades[0]["fx"])
        disposals, parcels, _ = run(trades)
        self.assertEqual(disposals, [])
        self.assertEqual(parcels[("ASX", "SYNA")][0][1], Decimal(1))


if __name__ == "__main__":
    unittest.main()
