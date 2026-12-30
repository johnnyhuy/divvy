import json

import pytest

from divvy_ui.calendar_reports import calendar_report

DIVIDEND = {
    "code": "SYN",
    "ex_date": "2026-06-20",
    "pay_date": "2026-07-01",
    "units": "10.5",
    "amount_per_unit": "0.21",
}
WINDOW = {"as_of": "2026-07-01", "through": "2026-08-31"}


def test_independent_dates_and_rounded_cash():
    # 10.5 x 0.21 = 2.205 rounds to 2.21 per payment, twice in July.
    august = dict(
        DIVIDEND,
        code="B",
        ex_date="2026-07-01",
        pay_date="2026-08-31",
        units="50",
        amount_per_unit="0.15",
    )
    later = dict(DIVIDEND, ex_date="2026-08-31", pay_date="2026-09-01")
    result = calendar_report(
        **WINDOW,
        dividends=[later, august, DIVIDEND, dict(DIVIDEND, code="Z")],
        corporate_events=[
            {"code": "B", "date": day, "kind": "split"}
            for day in ("2026-06-30", "2026-07-15", "2026-09-01")
        ],
    )
    assert json.loads(json.dumps(result)) == result
    assert [(e["date"], e["kind"]) for e in result["events"]] == [
        ("2026-07-01", "ex_dividend"),
        ("2026-07-01", "payment"),
        ("2026-07-01", "payment"),
        ("2026-07-15", "corporate"),
        ("2026-08-31", "payment"),
        ("2026-08-31", "ex_dividend"),
    ]
    assert result["events"][3]["event_type"] == "split"
    forecast = result["forecast"]
    assert forecast["monthly"] == {"2026-07": "4.42", "2026-08": "7.50"}
    assert forecast["total"] == "11.92"
    assert forecast["payments"] == result["suggestions"]
    assert all(row["status"] == "estimate" for row in result["suggestions"])


def test_exact_one_to_one_matching_and_overdue_suggestion():
    receipt = {"code": "syn", "pay_date": "2026-07-01", "amount": "2.21"}
    overdue = dict(DIVIDEND, pay_date="2026-06-30")
    result = calendar_report(
        **WINDOW,
        dividends=[DIVIDEND, DIVIDEND, overdue],
        receipts=[
            dict(receipt, market="OTHER"),
            dict(receipt, amount="2.20"),
            dict(receipt, code="OTHER"),
            receipt,
        ],
    )
    assert [m["receipt_index"] for m in result["matches"]] == [3]
    assert [e["status"] for e in result["events"]] == ["confirmed", "estimate"]
    assert [s["pay_date"] for s in result["suggestions"]] == [
        "2026-06-30",
        "2026-07-01",
    ]
    assert result["forecast"]["total"] == "2.21"
    assert calendar_report(**WINDOW)["forecast"]["total"] == "0.00"


@pytest.mark.parametrize(
    "change",
    [
        {"units": "NaN"},
        {"units": 1.1},
        {"amount_per_unit": "-1"},
        {"ex_date": "2026-02-30"},
        {"pay_date": "2026-06-01"},
    ],
)
def test_invalid_dividend(change):
    with pytest.raises(ValueError):
        calendar_report(**WINDOW, dividends=[dict(DIVIDEND, **change)])


def test_future_receipt_cannot_confirm_estimate():
    with pytest.raises(ValueError, match="after as_of"):
        calendar_report(
            **WINDOW,
            receipts=[{"code": "SYN", "pay_date": "2026-07-02", "amount": "2.21"}],
        )
