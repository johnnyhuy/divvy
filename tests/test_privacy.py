import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ALLOWED_CSV = {ROOT / "samples" / "demo-trades.synthetic.csv"}
FORBIDDEN_NAMES = {"trades.csv", "taxable_income.xlsx"}


class PrivacySafeguardTests(unittest.TestCase):
    def test_demo_csv_is_labelled_synthetic(self):
        demo = ROOT / "samples" / "demo-trades.synthetic.csv"
        text = demo.read_text(encoding="utf-8")
        rows = [line for line in text.splitlines()[1:] if line.strip()]
        self.assertTrue(rows)
        for row in rows:
            self.assertIn("SYNTHETIC", row)

    def test_repository_contains_no_other_csv_or_spreadsheet_data(self):
        extras = []
        for path in ROOT.rglob("*"):
            if ".git" in path.parts:
                continue
            if path.suffix.lower() in {".csv", ".xlsx", ".xls"} and path not in ALLOWED_CSV:
                extras.append(str(path.relative_to(ROOT)))
            if path.name in FORBIDDEN_NAMES:
                extras.append(str(path.relative_to(ROOT)))
        self.assertEqual(extras, [])

    def test_gitignore_blocks_trade_exports_and_allows_only_demo_csv(self):
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("trades.csv", gitignore)
        self.assertIn("*.csv", gitignore)
        self.assertIn("!samples/demo-trades.synthetic.csv", gitignore)
        self.assertIn("loss-carryforward.json", gitignore)
        ignored = subprocess.check_output(
            ["git", "check-ignore", "-v", "trades.csv", "broker-export.csv", "local-data/holdings.csv",
             "loss-carryforward.json"],
            cwd=ROOT,
            text=True,
        )
        self.assertIn("trades.csv", ignored)
        self.assertIn("broker-export.csv", ignored)
        self.assertIn("loss-carryforward.json", ignored)

    def test_demo_csv_is_not_ignored_by_git(self):
        result = subprocess.run(
            ["git", "check-ignore", "-q", "samples/demo-trades.synthetic.csv"],
            cwd=ROOT,
            check=False,
        )
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
