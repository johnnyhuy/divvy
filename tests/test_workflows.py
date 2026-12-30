"""Web routes over the real importer, review, cash and performance backends.

Synthetic data only. Expected amounts are worked out by hand in the comments.
"""

import base64
import json
import urllib.error
import urllib.request
from contextlib import contextmanager
from threading import Thread

import pytest
from test_sharesight_migration import build_xlsx

from divvy_ui.server import make_server

HEADER = "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate"
GENERIC = "date,code,type,qty,price,brokerage,reference"


@contextmanager
def running(db):
    with make_server("127.0.0.1", 0, portfolio_db=db) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class Api:
    def __init__(self, base):
        self.base = base

    def post(self, path, body, headers=None):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    def ok(self, action, **body):
        status, payload = self.post("/api/workspace", {"action": action, **body})
        assert status == 200, payload
        return payload

    def fail(self, action, **body):
        status, payload = self.post("/api/workspace", {"action": action, **body})
        assert status >= 400, payload
        return status, payload

    def create(self, owner):
        return self.post("/api/portfolios", {"action": "create", "owner": owner})[1]["id"]

    def load(self, key):
        return self.post("/api/portfolios", {"action": "load", "id": key})[1]


@pytest.fixture
def db(tmp_path):
    return tmp_path / "divvy.sqlite3"


@pytest.fixture
def api(db):
    with running(db) as base:
        yield Api(base)


def broker(rows, **extra):
    return {"filename": "sample.csv", "content": "\n".join([GENERIC, *rows]) + "\n", **extra}


def commit(api, key, action, preview, **body):
    return api.ok(action, id=key, revision=preview["revision"], sha256=preview["sha256"], **body)


BUY = "2025-07-02,SYNA,Buy,10,5.00,1.00,R1"
SELL = "2026-03-02,SYNA,Sell,4,8.00,1.00,R2"


def test_broker_preview_writes_nothing_then_commit_replay_and_undo(api):
    a, b = api.create("Person A"), api.create("Trust B")
    second = broker([BUY.replace("10,5.00", "77,9.00")])
    other = api.ok("import.broker.preview", id=b, **second)
    commit(api, b, "import.broker.commit", other, **second)
    original = api.load(b)["trades"]
    assert "SYNA" in original and "77" in original
    preview = api.ok("import.broker.preview", id=a, **broker([BUY, SELL]))
    assert preview["counts"] == {"new": 2, "duplicate": 0, "skipped": 0, "error": 0}
    assert api.load(a)["trades"] == ""
    commit(api, a, "import.broker.commit", preview, **broker([BUY, SELL]))
    stored = api.load(a)["trades"]
    assert stored.count("SYNA") == 2
    assert api.load(b)["trades"] == original

    again = api.ok("import.broker.preview", id=a, **broker([BUY, SELL]))
    assert again["counts"]["new"] == 0 and again["counts"]["duplicate"] == 2
    assert api.load(a)["trades"] == stored

    history = api.ok("import.history", id=a)["imports"]
    assert history[0]["filename"] == "sample.csv" and history[0]["undoable"]
    assert len(history[0]["sha256"]) == 64
    api.ok("import.undo", id=a, import_id=history[0]["id"])
    assert api.load(a)["trades"] == ""
    assert api.load(b)["trades"] == original


def test_commit_is_refused_when_the_file_or_portfolio_changed(api):
    a = api.create("Person A")
    preview = api.ok("import.broker.preview", id=a, **broker([BUY]))
    other = broker([BUY, SELL])
    assert api.fail("import.broker.commit", id=a, revision=preview["revision"], sha256=preview["sha256"], **other)[0] == 409
    commit(api, a, "import.broker.commit", preview, **broker([BUY]))
    assert api.fail("import.broker.commit", id=a, revision=preview["revision"], sha256=preview["sha256"], **broker([BUY]))[0] == 409
    assert api.load(a)["trades"].count("SYNA") == 1


def test_undo_is_refused_after_a_later_change(api):
    a = api.create("Person A")
    for rows in ([BUY], [SELL]):
        preview = api.ok("import.broker.preview", id=a, **broker(rows))
        commit(api, a, "import.broker.commit", preview, **broker(rows))
    first, second = api.ok("import.history", id=a)["imports"][::-1]
    assert not first["undoable"] and second["undoable"]
    assert api.fail("import.undo", id=a, import_id=first["id"])[0] == 409
    assert api.load(a)["trades"].count("SYNA") == 2


def test_ambiguous_rows_write_nothing_until_each_is_decided(api):
    a = api.create("Person A")
    preview = api.ok("import.broker.preview", id=a, **broker([BUY]))
    commit(api, a, "import.broker.commit", preview, **broker([BUY]))
    stored = api.load(a)["trades"]
    # The same execution under a second reference scheme.
    other = broker(["2025-07-02,SYNA,Buy,10,5.00,1.00,CONF-9"])
    preview = api.ok("import.broker.preview", id=a, **other)
    assert preview["decisions"] == [{"row": 2, "choices": ["new", "same"], "reason": preview["decisions"][0]["reason"]}]
    assert api.fail("import.broker.commit", id=a, revision=preview["revision"], sha256=preview["sha256"], **other)[0] == 400
    assert api.load(a)["trades"] == stored

    same = api.ok("import.broker.preview", id=a, decisions={"2": "same"}, **other)
    assert same["counts"]["new"] == 0 and same["counts"]["duplicate"] == 1
    fresh = api.ok("import.broker.preview", id=a, decisions={"2": "new"}, **other)
    commit(api, a, "import.broker.commit", fresh, decisions={"2": "new"}, **other)
    assert api.load(a)["trades"].count("SYNA") == 2


def test_possible_thousands_separator_needs_explicit_review(api):
    a = api.create("Person A")
    header = "date,code,type,qty,price,brokerage"
    # "1,250.00" written without quotes and no fee: still six columns.
    bad = {"filename": "shifted.csv", "content": f"{header}\n2025-07-02,SYNA,Buy,10,1,250.00\n"}
    preview = api.ok("import.broker.preview", id=a, **bad)
    assert preview["decisions"][0]["choices"] == ["separate", "reject"]
    assert "thousands" in preview["decisions"][0]["reason"]
    assert api.fail("import.broker.commit", id=a, revision=preview["revision"], sha256=preview["sha256"], **bad)[0] == 400
    assert api.load(a)["trades"] == ""


@pytest.mark.parametrize(
    "row,message",
    [
        ("2025-07-02,SYNA,Buy,10,5.00,,R1", "missing fees"),
        ("02/07/25,SYNA,Buy,10,5.00,1.00,R1", "year"),
        ("2025-07-02,SYNA,Split,10,5.00,1.00,R1", "row 2"),
    ],
)
def test_broker_row_errors_are_listed_and_nothing_is_written(api, row, message):
    a = api.create("Person A")
    status, payload = api.fail("import.broker.preview", id=a, **broker([row]))
    assert status == 400
    assert message in " ".join(e["message"] for e in payload["errors"]).lower()
    assert api.load(a)["trades"] == ""


def xlsx(rows):
    return base64.b64encode(build_xlsx({"Trades": rows}).getvalue()).decode()


TRADES = [
    ["Ticker", "Exchange", "Company", "Trade Date", "Action", "Units", "Unit Price", "Currency", "Fee", "Fee Currency", "FX"],
    ["SYNA", "ASX", "SYNTHETIC A", "2025-07-02", "Buy", "10", "5.00", "AUD", "1.00", "AUD", "1"],
    ["SYNU", "NASDAQ", "SYNTHETIC U", "2025-08-01", "Buy", "2", "100.00", "USD", "2.00", "USD", "0.50"],
]
MAPPING = {
    "columns": {
        "code": "Ticker", "market": "Exchange", "name": "Company", "date": "Trade Date",
        "type": "Action", "qty": "Units", "price": "Unit Price", "currency": "Currency",
        "brokerage": "Fee", "brokerage_currency": "Fee Currency", "fx_rate": "FX",
    },
    "fx_convention": "foreign_per_aud",
}


def workbook(kind="trades", rows=TRADES, mapping=MAPPING):
    return {"filename": "book.xlsx", "kind": kind, "content": xlsx(rows), "mapping": mapping}


def test_workbook_inspect_map_preview_commit_undo(api):
    a = api.create("Person A")
    found = api.ok("import.workbook.inspect", id=a, filename="book.xlsx", content=xlsx(TRADES))
    assert "Ticker" in found["sheets"][0]["headers"]
    preview = api.ok("import.workbook.preview", id=a, **workbook())
    assert preview["counts"] == {"new": 2, "duplicate": 0, "skipped": 0, "error": 0}
    assert preview["reconciliation"]
    assert api.load(a)["trades"] == ""
    commit(api, a, "import.workbook.commit", preview, **workbook())
    assert api.load(a)["trades"].count("\n") == 3
    assert api.ok("import.workbook.preview", id=a, **workbook())["counts"]["duplicate"] == 2
    api.ok("import.undo", id=a, import_id=api.ok("import.history", id=a)["imports"][0]["id"])
    assert api.load(a)["trades"] == ""


def test_workbook_errors_block_the_whole_batch(api):
    a = api.create("Person A")
    rows = [TRADES[0], TRADES[1], [*TRADES[2][:10], ""]]  # USD with no FX
    status, payload = api.fail("import.workbook.preview", id=a, **workbook(rows=rows))
    assert status == 400 and payload["errors"]
    assert api.load(a)["trades"] == ""


def test_distribution_reaches_income_totals(api):
    a = api.create("Person A")
    rows = [
        ["Code", "Tax Year", "Unfranked", "Franked", "Franking Credit"],
        ["SYNA", "2026", "10.00", "70.00", "30.00"],
    ]
    mapping = {
        "columns": {"code": "Code", "statement_fy": "Tax Year", "unfranked": "Unfranked", "franked": "Franked", "franking_credit": "Franking Credit"},
        "defaults": {"kind": "distribution", "currency": "AUD"},
    }
    body = workbook("income", rows, mapping)
    preview = api.ok("import.workbook.preview", id=a, **body)
    commit(api, a, "import.workbook.commit", preview, **body)
    # 70 franked + 10 unfranked + 30 credit
    assert api.load(a)["income_totals"]["taxable_income"] == "110.00"


def test_review_stage_confirm_conflict_undo_persist_and_isolation(db):
    with running(db) as base:
        api = Api(base)
        a, b = api.create("Person A"), api.create("Trust B")
        item = api.ok("review.stage", id=a, source="manual:1", kind="missing_fx", data={"amount": "20.00", "currency": "USD"})
        assert api.ok("review.stage", id=a, source="manual:1", kind="missing_fx", data={"amount": "20.00", "currency": "USD"}) == item
        assert api.fail("review.confirm", id=a, source="manual:1", revision=0)[0] == 400
        item = api.ok("review.correct", id=a, source="manual:1", revision=0, data={"fx": "0.65"})
        assert api.fail("review.confirm", id=a, source="manual:1", revision=0)[0] == 409
        api.ok("review.confirm", id=a, source="manual:1", revision=item["revision"])
        assert api.load(a)["trades"] == ""  # Review never writes the ledger.
        assert api.ok("review.list", id=b)["items"] == []
    with running(db) as base:
        api = Api(base)
        item = api.ok("review.list", id=a)["items"][0]
        assert item["status"] == "confirmed"
        undone = api.ok("review.undo", id=a, source="manual:1", revision=item["revision"])
        assert undone["status"] == "pending"


LEDGER = """portfolio,reference,date,account,currency,kind,amount,target
A,D,2026-01-01,broker,AUD,deposit,100.00,
A,S,2026-01-02,broker,AUD,settlement,-25.01,
"""
STATEMENT = """portfolio,reference,date,account,currency,amount
A,D,2026-01-01,broker,AUD,100.00
A,S,2026-01-02,broker,AUD,-25.00
"""


def cash(ledger=LEDGER, statement=STATEMENT):
    return {"ledger": ledger, "statement": statement, "key": "A", "filename": "ledger.csv"}


def test_cash_one_cent_discrepancy_with_and_without_statement_and_reversal(api):
    a = api.create("Person A")
    preview = api.ok("cash.preview", id=a, **cash(statement=None))
    assert preview["balances"] == [{"account": "broker", "currency": "AUD", "balance": "74.99"}]
    assert preview["statement"] is False and {e["status"] for e in preview["entries"]} == {"Unchecked"}
    preview = api.ok("cash.preview", id=a, **cash())
    assert [e["status"] for e in preview["entries"]] == ["Matched", "Mismatch"]
    assert api.ok("cash.get", id=a)["entries"] == []  # Preview wrote nothing.
    saved = api.ok("cash.commit", id=a, revision=preview["revision"], **cash())
    assert saved["revision"] == 1
    after = api.ok("cash.reverse", id=a, revision=1, reference="S", date="2026-01-03")
    assert after["balances"][0]["balance"] == "100.00"
    assert api.fail("cash.reverse", id=a, revision=after["revision"], reference="S", date="2026-01-04")[0] == 400
    assert api.fail("cash.reverse", id=a, revision=1, reference="D", date="2026-01-04")[0] == 409
    assert api.fail("cash.commit", id=a, revision=0, **cash())[0] == 409


def test_cash_replacement_names_removed_rows_and_can_be_undone(api):
    a = api.create("Person A")
    preview = api.ok("cash.preview", id=a, **cash())
    api.ok("cash.commit", id=a, revision=preview["revision"], **cash())
    smaller = cash(ledger=LEDGER.rsplit("A,S", 1)[0], statement=None)
    preview = api.ok("cash.preview", id=a, **smaller)
    assert preview["removed"] == ["S"]
    assert api.fail("cash.commit", id=a, revision=preview["revision"], **smaller)[0] == 409
    saved = api.ok("cash.commit", id=a, revision=preview["revision"], accept_removed=True, **smaller)
    restored = api.ok("cash.undo", id=a, revision=saved["revision"])
    assert restored["balances"][0]["balance"] == "74.99"


MARKET = {
    "prices": {"ASX:SYNA": {"2025-06-30": "10.00", "2026-06-30": "12.00"}},
    "fx_rates": {},
    "benchmarks": {"SYN": {"2025-06-30": "100.00", "2026-06-30": "110.00"}},
}


def test_performance_uses_saved_trades_and_prices_and_reports_gaps(api):
    a = api.create("Person A")
    rows = ["2025-06-30,SYNA,Buy,10,10.00,0.00,R1"]
    preview = api.ok("import.broker.preview", id=a, **broker(rows))
    commit(api, a, "import.broker.commit", preview, **broker(rows))
    status, payload = api.fail("performance.run", id=a, fy=2026)
    assert status == 409 and "price" in payload["error"].lower()
    api.ok("market.save", id=a, filename="prices.json", content=json.dumps(MARKET))
    result = api.ok("performance.run", id=a, fy=2026, benchmark="SYN")
    # Bought for 100.00 before the year, worth 120.00 at 30 June 2026: +20.00, 20%.
    assert result["portfolio"]["capital_gain_aud"].startswith("20")
    assert result["portfolio"]["total_return_pct_display"].startswith(("20.00", "+20.00"))
    assert result["benchmark"]["total_return_pct_display"].startswith(("10.00", "+10.00"))
    missing = {**MARKET, "prices": {}}
    api.ok("market.save", id=a, filename="prices.json", content=json.dumps(missing))
    assert api.fail("performance.run", id=a, fy=2026)[0] == 400
    assert api.fail("market.save", id=a, filename="x.json", content='{"prices": {"ASX:SYNA": {"2026-06-30": 1.5}}}')[0] == 400


def test_routes_require_a_database_a_portfolio_and_the_local_page(api):
    status, _ = api.post("/api/workspace", {"action": "review.list", "id": "nope"})
    assert status == 404
    status, _ = api.post("/api/workspace", {"action": "review.list", "id": "x"}, {"Origin": "http://example.invalid"})
    assert status == 403
    with running(None) as base:
        status, payload = Api(base).post("/api/workspace", {"action": "review.list", "id": "x"})
        assert status == 409 and "--portfolio-db" in payload["error"]


def test_foreign_holding_requires_closing_fx(api):
    a = api.create("Person A")
    data = workbook(rows=[TRADES[0], TRADES[2]])
    preview = api.ok("import.workbook.preview", id=a, **data)
    commit(api, a, "import.workbook.commit", preview, **data)
    prices = {"prices": {"NASDAQ:SYNU": {"2026-06-30": "120"}}}
    api.ok("market.save", id=a, filename="usd.json", content=json.dumps(prices))
    status, error = api.fail("performance.run", id=a, fy=2026)
    assert status == 400 and "fx" in str(error).lower(), error
