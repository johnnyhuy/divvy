"""Execute the proposal's JSON examples with a test-only v1 binding."""

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from cgt import TradeError, fy_summary, run
from divvy_ui.csv_import import CsvImportError, load_trades_from_csv_text
from divvy_ui.report import build_report

HERE = Path(__file__).parent
DOC = (HERE.parent / "docs/shared-core.md").read_text(encoding="utf-8")
REQUEST, SUCCESS, FAILURE = map(
    json.loads, re.findall(r"```json\n(.*?)\n```", DOC, re.DOTALL)
)


def invoke(payload):
    if not isinstance(payload, dict) or type(payload.get("version")) is not int:
        return {"version": 1, "error": "invalid_request"}
    if payload["version"] != 1:
        return {"version": 1, "error": "unsupported_version"}
    if (
        payload.keys() != {"version", "operation", "fy", "csv"}
        or payload["operation"] != "report"
        or type(payload["fy"]) is not int
        or not 1001 <= payload["fy"] <= 9999
        or not isinstance(payload["csv"], str)
        or not payload["csv"]
    ):
        return {"version": 1, "error": "invalid_request"}
    try:
        trades = load_trades_from_csv_text(payload["csv"])
        report = build_report(trades, payload["fy"])
    except (CsvImportError, TradeError):
        return {"version": 1, "error": "invalid_trades"}
    return {
        "version": 1,
        "fy": report["fy"],
        "warnings": report["warnings"],
        "eofy": {
            key: report["eofy"][key] for key in ("label_18h", "label_18a", "label_18v")
        },
    }


def test_documented_report_matches_engine_and_fixture():
    result = json.loads(json.dumps(invoke(REQUEST), allow_nan=False))
    fixture = json.loads((HERE / "fy2026_totals.json").read_text())
    disposals, _, warnings = run(load_trades_from_csv_text(REQUEST["csv"]))
    summary = fy_summary(disposals, fixture["fy"])
    assert result.keys() == SUCCESS.keys()
    assert type(result["fy"]) is int
    assert result["fy"] == SUCCESS["fy"] == REQUEST["fy"] == fixture["fy"]
    assert result["version"] == SUCCESS["version"] == 1
    assert result["warnings"] == SUCCESS["warnings"] == warnings == []
    expected = {
        "label_18h": ("total_gains", fixture["total_gains_18H"]),
        "label_18a": ("net", fixture["net_capital_gain_18A"]),
        "label_18v": ("carried_forward", "0"),
    }
    assert result["eofy"].keys() == SUCCESS["eofy"].keys() == expected.keys()
    for label, (field, amount) in expected.items():
        for response in (result, SUCCESS):
            value = response["eofy"][label]
            assert isinstance(value, str) and Decimal(value).is_finite()
            assert Decimal(value) == summary[field] == Decimal(amount)


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"operation": "write"},
        {"fy": "2026"},
        {"fy": 1000},
        {"csv": None},
        {"csv": ""},
        {"extra": 1},
    ],
)
def test_invalid_request(change):
    assert invoke(REQUEST | change) == {"version": 1, "error": "invalid_request"}


def test_version_checked_before_import_and_errors_redacted():
    invalid = REQUEST | {"csv": "bad_column\nsynthetic_row"}
    assert invoke(invalid | {"version": 2}) == {
        "version": 1,
        "error": "unsupported_version",
    }
    assert invoke(invalid) == FAILURE == {"version": 1, "error": "invalid_trades"}
