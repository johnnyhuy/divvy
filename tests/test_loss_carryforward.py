"""Persisted loss carry-forward + multi-FY 18V chaining (issue #2).

All fixtures are synthetic. The FY2026 aggregate fixture must stay exact:
18H 10000.00, net 18A 6210.24.
"""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cgt import (
    AmountError,
    D,
    LossStateError,
    fy_summary,
    load_loss_state,
    main,
    multi_fy_summaries,
    opening_prior_losses,
    record_loss_summaries,
    run,
    save_loss_state,
)

FIXTURE = Path(__file__).parent / "fy2026_totals.json"
HEADER = (
    "code,market,name,date,type,qty,price,currency,"
    "brokerage,brokerage_currency,fx_rate\n"
)


def trade(code, day, typ, qty, price="0"):
    return {
        "code": code,
        "market": "ASX",
        "name": "SYNTHETIC",
        "date": date.fromisoformat(day),
        "type": typ,
        "qty": D(qty),
        "price": D(price),
        "currency": "AUD",
        "brokerage": D(0),
        "brokerage_currency": "AUD",
        "fx": D(1),
    }


def loss_then_gain_trades():
    """FY2024 loss year, quiet FY2025, FY2026 gain year. All synthetic.

    FY2024: sell 10 bought at $10 for $4  -> loss $60, 18V $60.
    FY2025: no disposals                  -> 18V still $60.
    FY2026: short gain $100, long gain $80, current loss $10.
            Losses available $70 offset short first: short left $30,
            long $80, discount $40, net 18A $70, 18H $180, 18V $0.
    """
    return [
        trade("SYNLOSS", "2023-08-01", "Buy", "10", "10"),
        trade("SYNLOSS", "2024-02-01", "Sell", "-10", "4"),
        trade("SYNLONG", "2024-07-01", "Buy", "10", "10"),
        trade("SYNSHORT", "2025-08-01", "Buy", "10", "10"),
        trade("SYNSHORT", "2025-09-01", "Sell", "-10", "20"),
        trade("SYNLOSS2", "2025-10-01", "Buy", "10", "10"),
        trade("SYNLOSS2", "2025-11-01", "Sell", "-10", "9"),
        trade("SYNLONG", "2026-02-01", "Sell", "-10", "18"),
    ]


class TestMultiFyChaining(unittest.TestCase):
    def test_loss_year_chains_through_quiet_year_into_gain_year(self):
        disposals, _, warnings = run(loss_then_gain_trades())
        self.assertEqual(warnings, [])
        summaries = multi_fy_summaries(disposals, 2024, 2026)
        self.assertEqual([s["fy"] for s in summaries], [2024, 2025, 2026])

        loss_year, quiet_year, gain_year = summaries
        self.assertEqual(loss_year["total_gains"], Decimal("0.00"))
        self.assertEqual(loss_year["losses"], Decimal("60.00"))
        self.assertEqual(loss_year["net"], Decimal("0.00"))
        self.assertEqual(loss_year["carried_forward"], Decimal("60.00"))

        self.assertEqual(quiet_year["prior_losses"], Decimal("60.00"))
        self.assertEqual(quiet_year["carried_forward"], Decimal("60.00"))
        self.assertEqual(quiet_year["net"], Decimal("0.00"))

        self.assertEqual(gain_year["prior_losses"], Decimal("60.00"))
        self.assertEqual(gain_year["short"], Decimal("100.00"))
        self.assertEqual(gain_year["long"], Decimal("80.00"))
        self.assertEqual(gain_year["total_gains"], Decimal("180.00"))
        self.assertEqual(gain_year["losses"], Decimal("10.00"))
        self.assertEqual(gain_year["losses_applied"], Decimal("70.00"))
        self.assertEqual(gain_year["discount_amount"], Decimal("40.00"))
        self.assertEqual(gain_year["net"], Decimal("70.00"))
        self.assertEqual(gain_year["carried_forward"], Decimal("0.00"))

    def test_partly_used_losses_keep_carrying(self):
        disposals = [
            {"sale_date": date(2024, 2, 1), "gain": Decimal(-60), "long_term": False},
            {"sale_date": date(2025, 2, 1), "gain": Decimal(25), "long_term": False},
            {"sale_date": date(2026, 2, 1), "gain": Decimal(100), "long_term": True},
        ]
        summaries = multi_fy_summaries(disposals, 2024, 2026)
        self.assertEqual(summaries[0]["carried_forward"], Decimal("60.00"))
        # $25 of the $60 is used in FY2025; $35 keeps carrying.
        self.assertEqual(summaries[1]["net"], Decimal("0.00"))
        self.assertEqual(summaries[1]["carried_forward"], Decimal("35.00"))
        # FY2026: $35 offsets the long gain, 50% discount on $65 left.
        self.assertEqual(summaries[2]["prior_losses"], Decimal("35.00"))
        self.assertEqual(summaries[2]["discount_amount"], Decimal("32.50"))
        self.assertEqual(summaries[2]["net"], Decimal("32.50"))
        self.assertEqual(summaries[2]["carried_forward"], Decimal("0.00"))

    def test_opening_seed_applies_to_first_year_only(self):
        summaries = multi_fy_summaries([], 2024, 2025, prior_losses="12.34")
        self.assertEqual(summaries[0]["prior_losses"], Decimal("12.34"))
        self.assertEqual(summaries[1]["prior_losses"], Decimal("12.34"))
        self.assertEqual(summaries[1]["carried_forward"], Decimal("12.34"))

    def test_reversed_or_non_int_range_rejected(self):
        with self.assertRaises(LossStateError):
            multi_fy_summaries([], 2026, 2024)
        with self.assertRaises(LossStateError):
            multi_fy_summaries([], "2024", 2026)
        with self.assertRaises(LossStateError):
            multi_fy_summaries([], True, 2026)
        with self.assertRaises(LossStateError):
            multi_fy_summaries([], 0, 2026)

    def test_negative_prior_losses_rejected(self):
        with self.assertRaises(AmountError):
            fy_summary([], 2026, prior_losses="-1")
        with self.assertRaises(AmountError):
            multi_fy_summaries([], 2024, 2026, prior_losses="-1")
        with self.assertRaises(AmountError):
            opening_prior_losses({}, 2026, explicit="-0.001")

    def test_fy2026_fixture_still_exact_in_multi_fy_run(self):
        fx = json.loads(FIXTURE.read_text())
        disposals = [
            {"sale_date": date(2026, 1, 15), "gain": Decimal("6420.49"),
             "long_term": False},
            {"sale_date": date(2026, 2, 15), "gain": Decimal("3579.51"),
             "long_term": True},
            {"sale_date": date(2026, 3, 15), "gain": Decimal("-2000.00"),
             "long_term": False},
        ]
        (summary,) = multi_fy_summaries(disposals, fx["fy"], fx["fy"])
        self.assertEqual(summary["total_gains"], Decimal("10000.00"))
        self.assertEqual(summary["net"], Decimal("6210.24"))
        self.assertEqual(summary["total_gains"], Decimal(fx["total_gains_18H"]))
        self.assertEqual(summary["net"], Decimal(fx["net_capital_gain_18A"]))
        self.assertEqual(summary["carried_forward"], Decimal("0.00"))


class TestLossStatePersistence(unittest.TestCase):
    def test_save_load_roundtrip_as_decimal_strings(self):
        disposals, _, _ = run(loss_then_gain_trades())
        summaries = multi_fy_summaries(disposals, 2024, 2026)
        state = record_loss_summaries({}, summaries)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "local-data" / "loss-carryforward.json"
            save_loss_state(path, state)
            raw = json.loads(path.read_text())
            self.assertEqual(raw["version"], 1)
            self.assertEqual(raw["years"]["2024"]["carried_forward"], "60.00")
            self.assertEqual(raw["years"]["2026"]["total_gains_18h"], "180.00")
            self.assertEqual(raw["years"]["2026"]["net_capital_gain_18a"], "70.00")
            self.assertFalse(path.with_name(path.name + ".tmp").exists())
            loaded = load_loss_state(path)
        self.assertEqual(loaded[2024]["carried_forward"], Decimal("60.00"))
        self.assertEqual(loaded[2025]["prior_losses"], Decimal("60.00"))
        self.assertEqual(loaded[2026]["carried_forward"], Decimal("0.00"))

    def test_missing_state_file_is_empty_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_loss_state(Path(tmp) / "nope.json"), {})

    def test_malformed_state_raises_instead_of_resetting_losses(self):
        bad_payloads = [
            "not json",
            '{"version": 2, "years": {}}',
            '{"version": 1}',
            ('{"version": 1, "years": {"24": {"prior_losses": "0",'
             ' "carried_forward": "1"}}}'),
            '{"version": 1, "years": {"2024": {"prior_losses": "0"}}}',
            ('{"version": 1, "years": {"2024": {"prior_losses": 0,'
             ' "carried_forward": "1.00"}}}'),
            ('{"version": 1, "years": {"2024": {"prior_losses": "0",'
             ' "carried_forward": "-1.00"}}}'),
            ('{"version": 1, "years": {"2024": {"prior_losses": "0",'
             ' "carried_forward": "1.00", "surprise": "2"}}}'),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            for payload in bad_payloads:
                path.write_text(payload)
                with self.assertRaises(LossStateError, msg=payload):
                    load_loss_state(path)

    def test_opening_losses_from_previous_year(self):
        state = {2025: {"prior_losses": Decimal("60.00"),
                        "carried_forward": Decimal("35.00")}}
        self.assertEqual(opening_prior_losses(state, 2026), Decimal("35.00"))
        self.assertEqual(opening_prior_losses({}, 2026), Decimal(0))
        self.assertEqual(
            opening_prior_losses({}, 2026, explicit="9.99"), Decimal("9.99"))
        self.assertEqual(
            opening_prior_losses(state, 2026, explicit="35"), Decimal("35.00"))

    def test_explicit_seed_contradicting_state_raises(self):
        state = {2025: {"prior_losses": Decimal(0),
                        "carried_forward": Decimal("35.00")}}
        with self.assertRaises(LossStateError):
            opening_prior_losses(state, 2026, explicit="0")

    def test_gap_in_state_raises_until_chained_or_seeded(self):
        state = {2024: {"prior_losses": Decimal(0),
                        "carried_forward": Decimal("60.00")}}
        with self.assertRaises(LossStateError):
            opening_prior_losses(state, 2026)
        # An explicit seed is the documented way across a gap.
        self.assertEqual(
            opening_prior_losses(state, 2026, explicit="60"), Decimal("60.00"))

    def test_recompute_that_would_stale_next_year_raises(self):
        state = {
            2025: {"prior_losses": Decimal(0),
                   "carried_forward": Decimal("35.00")},
            2026: {"prior_losses": Decimal("35.00"),
                   "carried_forward": Decimal(0)},
        }
        changed = multi_fy_summaries(
            [{"sale_date": date(2025, 2, 1), "gain": Decimal(-10),
              "long_term": False}],
            2025, 2025)
        with self.assertRaises(LossStateError):
            record_loss_summaries(state, changed)
        # Recomputing both years in one batch re-chains cleanly.
        both = multi_fy_summaries(
            [{"sale_date": date(2025, 2, 1), "gain": Decimal(-10),
              "long_term": False},
             {"sale_date": date(2026, 2, 1), "gain": Decimal(100),
              "long_term": True}],
            2025, 2026)
        merged = record_loss_summaries(state, both)
        self.assertEqual(merged[2025]["carried_forward"], Decimal("10.00"))
        self.assertEqual(merged[2026]["prior_losses"], Decimal("10.00"))


class TestLossCarryforwardCli(unittest.TestCase):
    def run_cli(self, argv):
        stdout = io.StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(stdout):
            main()
        return stdout.getvalue()

    def test_multi_fy_run_persists_then_single_fy_picks_up_18v(self):
        # FY2024 loss $60; FY2025 short gain $25 uses part of it ($35 left);
        # a separate FY2026 invocation must pick the $35 up from state.
        trades_txt = HEADER + (
            "SYNLOSS,ASX,SYNTHETIC,2023-08-01,Buy,10,10,AUD,0,AUD,1\n"
            "SYNLOSS,ASX,SYNTHETIC,2024-02-01,Sell,-10,4,AUD,0,AUD,1\n"
            "SYNGAIN,ASX,SYNTHETIC,2024-08-01,Buy,10,10,AUD,0,AUD,1\n"
            "SYNGAIN,ASX,SYNTHETIC,2024-09-01,Sell,-10,12.50,AUD,0,AUD,1\n"
            "SYNLONG,ASX,SYNTHETIC,2024-07-01,Buy,10,10,AUD,0,AUD,1\n"
            "SYNLONG,ASX,SYNTHETIC,2026-02-01,Sell,-10,20,AUD,0,AUD,1\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = Path(tmp) / "trades.txt"
            state_path = Path(tmp) / "loss-carryforward.json"
            trades_path.write_text(trades_txt)

            out = self.run_cli([
                "cgt.py", str(trades_path),
                "--from-fy", "2024", "--to-fy", "2025",
                "--loss-state", str(state_path),
            ])
            self.assertIn("CGT FY2024", out)
            self.assertIn("CGT FY2025", out)
            self.assertIn("Losses carried fwd (18V): $60.00", out)
            self.assertIn("Prior-year losses b/f:   $60.00", out)
            self.assertIn("Losses carried fwd (18V): $35.00", out)
            state = load_loss_state(state_path)
            self.assertEqual(state[2025]["carried_forward"], Decimal("35.00"))

            # No --prior-losses flag: FY2026 opens with the recorded $35.
            out = self.run_cli([
                "cgt.py", str(trades_path), "--fy", "2026",
                "--loss-state", str(state_path),
            ])
            self.assertIn("Prior-year losses b/f:   $35.00", out)
            self.assertIn("Net capital gain (18A):  $32.50", out)
            self.assertIn("Losses carried fwd (18V): $0.00", out)
            state = load_loss_state(state_path)
            self.assertEqual(state[2026]["prior_losses"], Decimal("35.00"))
            self.assertEqual(state[2026]["carried_forward"], Decimal("0.00"))

    def test_cli_seed_and_flag_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            trades_path = Path(tmp) / "trades.txt"
            trades_path.write_text(HEADER)
            out = self.run_cli([
                "cgt.py", str(trades_path), "--fy", "2026",
                "--prior-losses", "12.34",
            ])
            self.assertIn("Losses carried fwd (18V): $12.34", out)
            for argv in (
                ["cgt.py", str(trades_path), "--fy", "2026",
                 "--prior-losses", "-1"],
                ["cgt.py", str(trades_path), "--from-fy", "2024"],
                ["cgt.py", str(trades_path), "--fy", "2026",
                 "--from-fy", "2024", "--to-fy", "2026"],
                ["cgt.py", str(trades_path), "--from-fy", "2026",
                 "--to-fy", "2024"],
                ["cgt.py", str(trades_path), "--holdings",
                 "--loss-state", str(Path(tmp) / "s.json")],
            ):
                with self.assertRaises(SystemExit, msg=str(argv)):
                    self.run_cli(argv)


if __name__ == "__main__":
    unittest.main()
