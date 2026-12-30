import json
import subprocess
import sys
from datetime import date
from decimal import Decimal

import pytest

from cgt import fy_summary
from divvy_review import review


def test_cli(tmp_path):
    def cli(*args, data=None, fail=False, portfolio="demo"):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "divvy_review",
                "--db",
                str(tmp_path / "queue"),
                "--portfolio",
                portfolio,
                *args,
            ],
            check=False,
            input=json.dumps(data),
            capture_output=True,
            text=True,
        )
        assert result.returncode == (2 if fail else 0), result.stderr
        return json.loads(result.stderr if fail else result.stdout)

    original = {"amount": "100.00", "currency": "USD"}
    source = "batch-2:15"
    cli("stage", source, "missing_fx", data=original)
    assert "fx" in cli("confirm", source, "0", fail=True)["error"]
    assert cli("list", portfolio="other") == []
    cli("stage", source, "income", portfolio="other", data=original)
    corrected = cli("correct", source, "0", data={"fx": "0.65"})
    assert corrected["data"] == dict(original, fx="0.65")
    assert cli("confirmed") == []
    confirmed = cli("confirm", source, "1")
    assert confirmed["status"] == "confirmed"
    assert cli("confirmed") == [confirmed]
    assert cli("confirm", source, "1") == confirmed
    assert cli("stage", source, "missing_fx", data=original) == confirmed
    cli("stage", source, "missing_fx", data={"amount": "2"}, fail=True)
    cli("dismiss", source, "2", fail=True)
    assert cli("undo", source, "2") == cli("undo", source, "2")
    assert cli("undo", source, "3")["data"] == original
    cli("undo", source, "4", fail=True)
    assert cli("dismiss", source, "4")["status"] == "dismissed"
    assert cli("undo", source, "5")["status"] == "pending"
    assert [x["action"] for x in cli("history", source)] == [
        "stage",
        "correct",
        "confirm",
        "undo",
        "undo",
        "dismiss",
        "undo",
    ]
    assert cli("list", portfolio="other")[0]["revision"] == 0


def test_tax_boundary(tmp_path):
    def queue(action, **kwargs):
        return review("demo", action, db=tmp_path / "review.db", **kwargs)

    def totals():
        rows = [
            (Decimal("6420.49"), False),
            (Decimal("3579.51"), True),
            (Decimal(-2000), False),
        ]
        rows.extend(
            (Decimal(item["data"]["gain"]), False) for item in queue("confirmed")
        )
        summary = fy_summary(
            [
                {"gain": gain, "long_term": long, "sale_date": date(2026, 1, 1)}
                for gain, long in rows
            ],
            2026,
        )
        return tuple(str(summary[key]) for key in ("total_gains", "net", "losses"))

    baseline = ("10000.00", "6210.24", "2000.00")
    for kind in ("duplicate", "missing_fx", "unmatched_cash", "income", "adjustment"):
        queue("stage", source=kind, kind=kind, data={"gain": "100.005"})
    assert len(queue("list")) == 5
    assert totals() == baseline
    queue("dismiss", source="income", revision=0)
    assert totals() == baseline
    for _ in range(2):
        queue("confirm", source="duplicate", revision=0)
        assert totals() == ("10100.01", "6310.25", "2000.00")
    queue("undo", source="duplicate", revision=1)
    assert totals() == baseline


@pytest.mark.parametrize("fx", ["NaN", "Infinity", "0", "-1", "bad"])
def test_bad_fx(fx, tmp_path):
    db = tmp_path / "queue"
    review("a", "stage", db=db, source="a", kind="missing_fx", data={"fx": fx})
    with pytest.raises(ValueError, match="positive"):
        review("a", "confirm", db=db, source="a", revision=0)
