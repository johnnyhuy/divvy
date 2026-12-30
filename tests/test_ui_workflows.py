"""Issue #38 in the browser: all five saved-portfolio screens, desktop and mobile.

Synthetic data only. Expected amounts are worked out by hand:

  SYNA  buy 10 @ 10.00 on 30 Jun 2025, sell 4 @ 15.00 on 2 Mar 2026, no fees.
        Short-term gain 4 x 5.00 = 20.00.
  SYNB  buy 2 @ 50.00 on 1 Aug 2025 (from a workbook), still held.
  SYNA  distribution: 70.00 franked + 10.00 unfranked + 30.00 credit = 110.00
        taxable, 80.00 cash.
  Performance FY2026, prices SYNA 10.00 then 12.00, SYNB 55.00 at year end:
        SYNA capital 6 x 12 + 60 - 100 = 32.00, SYNB 110 - 100 = 10.00.
        Capital 42.00, income 80.00, return 122.00. Benchmark 100 to 110 = 10%.
  Cash  100.00 deposit, -25.01 settlement, statement says -25.00.
"""

import json
import re
import shutil

import pytest
from test_sharesight_migration import build_xlsx
from test_ui_tasks import browser, expect, shot  # noqa: F401  (fixtures and helpers)
from test_workflows import LEDGER, STATEMENT, Api, running

SIZES = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {"viewport": {"width": 390, "height": 844}, "has_touch": True},
}
BROKER = (
    "date,code,type,qty,price,brokerage,reference\n"
    "2025-06-30,SYNA,Buy,10,10.00,0,R1\n"
    "2026-03-02,SYNA,Sell,4,15.00,0,R2\n"
)
MARKET = {
    "prices": {
        "ASX:SYNA": {"2025-06-30": "10.00", "2026-06-30": "12.00"},
        "ASX:SYNB": {"2026-06-30": "55.00"},
    },
    "benchmarks": {"SYN_BENCH": {"2025-06-30": "100.00", "2026-06-30": "110.00"}},
}
TRADES_SHEET = [
    ["Code", "Market", "Date", "Type", "Qty", "Price", "Currency", "Brokerage", "Brokerage Currency"],
    ["SYNB", "ASX", "2025-08-01", "Buy", "2", "50.00", "AUD", "0", "AUD"],
]
INCOME_SHEET = [
    ["Code", "Date Paid", "Unfranked", "Franked", "Franking Credit"],
    ["SYNA", "2026-03-31", "10.00", "70.00", "30.00"],
]


def upload(name, data):
    raw = data.encode() if isinstance(data, str) else data
    return {"name": name, "mimeType": "application/octet-stream", "buffer": raw}


def xlsx(name, sheet, rows):
    return upload(name, build_xlsx({sheet: rows}).getvalue())


@pytest.fixture(params=SIZES)
def app(request, browser, tmp_path):  # noqa: F811
    errors, outside = [], []
    db = tmp_path / "divvy.sqlite3"
    with running(db) as base:
        context = browser.new_context(reduced_motion="reduce", **SIZES[request.param])
        page = context.new_page()
        page.size_name = request.param
        page.base = base
        page.db = db
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: not r.url.startswith(base) and outside.append(r.url))
        page.goto(f"{base}/#/portfolios")
        yield page
        context.close()
    assert not errors, errors
    assert not [url for url in outside if not url.startswith("data:")], outside


def go(page, route):
    page.evaluate("(route) => { location.hash = `#/${route}`; }", route)
    return page.locator("#workspace-body")


def fits(page):
    wider = page.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert wider <= 0, f"page is {wider}px wider than the screen"


def capture(page, name):
    # Let the view's entry motion finish so the image shows the settled screen.
    page.evaluate("() => Promise.all(document.getAnimations().map((a) => a.finished))")
    fits(page)
    shot(page, f"flow-{page.size_name}-{name}")


def create(page, owner):
    body = go(page, "portfolios")
    body.get_by_label("Owner").fill(owner)
    body.get_by_role("button", name="Create portfolio").click()
    expect(body.get_by_role("button", name=f"Open {owner}")).to_be_visible()


def open_portfolio(page, owner):
    go(page, "portfolios").get_by_role("button", name=f"Open {owner}").click()
    expect(page.locator("#context")).to_contain_text(owner)


def confirm(page, label):
    page.locator("#review-dialog").get_by_role("button", name=label).click()


def figure(scope, name):
    return scope.locator(".figures div").filter(has_text=name).first.locator("dd")


def broker_preview(page, text, name="broker.csv"):
    body = go(page, "import")
    page.locator("#import-source").select_option("broker")
    body.get_by_label("Broker CSV file").set_input_files(upload(name, text))
    body.get_by_role("button", name="Preview file").click()
    expect(body).to_contain_text("Already held")
    return body


def commit(page, body):
    body.get_by_role("button", name="Review commit").click()
    confirm(page, "Commit import")
    expect(body.locator(".status.ok")).to_contain_text("Saved to")


def workbook_import(page, file, kind=None):
    body = go(page, "import")
    page.locator("#import-source").select_option("workbook")
    body.get_by_label("Spreadsheet file").set_input_files(file)
    expect(body.get_by_role("heading", name="Match columns")).to_be_visible()
    if kind:
        body.get_by_label("Kind if not in the file").select_option(kind)
        body.get_by_label("Tax year if not in the file").fill("2026")
    body.get_by_role("button", name="Preview workbook").click()
    expect(body).to_contain_text("Already held")
    return body


def test_combined_workflow(app, tmp_path):
    page = app
    create(page, "Person A")
    create(page, "Trust B")
    open_portfolio(page, "Person A")

    # Broker CSV: preview writes nothing, commit, undo, commit again, replay.
    body = broker_preview(page, BROKER)
    expect(figure(body, "New")).to_have_text("2")
    expect(body).to_contain_text("No imports yet")
    capture(page, "import-preview")
    commit(page, body)
    body.get_by_role("button", name="Undo import of broker.csv").click()
    confirm(page, "Undo import")
    expect(body.locator(".status.ok")).to_contain_text("undone")
    go(page, "cgt")
    expect(page.locator("#cgt-empty")).to_be_visible()
    commit(page, broker_preview(page, BROKER))
    body = broker_preview(page, BROKER)
    expect(figure(body, "New")).to_have_text("0")
    expect(figure(body, "Already held")).to_have_text("2")

    # The same buy under a second reference scheme needs an answer.
    body = broker_preview(page, "date,code,type,qty,price,brokerage,reference\n2025-06-30,SYNA,Buy,10,10.00,0,CONF-9\n", "second.csv")
    expect(body).to_contain_text("not under reference 'CONF-9'")
    expect(body.get_by_role("button", name="Review commit")).to_be_disabled()
    expect(figure(body, "Skipped")).to_have_text("0")
    capture(page, "import-ambiguous")
    body.get_by_label("Answer for row 2").select_option("same")
    expect(figure(body, "New")).to_have_text("0")
    expect(body.get_by_role("button", name="Review commit")).to_be_enabled()

    # Bad rows are listed and nothing is written.
    body = go(page, "import")
    body.get_by_label("Broker CSV file").set_input_files(upload("bad.csv", "date,code,type,qty,price,brokerage\n02/07/25,SYNA,Buy,1,1.50,0\n"))
    body.get_by_role("button", name="Preview file").click()
    expect(body.get_by_role("alert")).to_contain_text("four-digit year")
    capture(page, "import-error")

    # Workbooks: one trade and one distribution.
    body = workbook_import(page, xlsx("trades.xlsx", "Trades", TRADES_SHEET))
    expect(figure(body, "New")).to_have_text("1")
    capture(page, "workbook-preview")
    commit(page, body)
    body = workbook_import(page, xlsx("income.xlsx", "Income", INCOME_SHEET), "distribution")
    expect(figure(body, "New taxable income")).to_have_text("110.00")
    commit(page, body)

    go(page, "cgt")
    expect(page.locator("#cgt-figures")).to_contain_text("$20.00")
    go(page, "eofy")
    expect(page.locator("#label-18h")).to_have_text("$20.00")
    expect(page.locator("#label-18a")).to_have_text("$20.00")
    expect(page.locator("#eofy-income")).to_contain_text("110.00")
    expect(page.locator("#eofy-income")).to_be_visible()
    capture(page, "eofy")

    # Performance: no prices is an error, then independent figures.
    body = go(page, "performance")
    body.get_by_role("button", name="Calculate performance").click()
    expect(body.get_by_role("alert")).to_contain_text("price")
    body.get_by_label("Market price file (JSON)").set_input_files(upload("prices.json", json.dumps(MARKET)))
    expect(body).to_contain_text("Saved prices: prices.json")
    body.get_by_label("Benchmark").select_option("SYN_BENCH")
    body.get_by_role("button", name="Calculate performance").click()
    expect(figure(body, "Capital gain (AUD)")).to_contain_text("42.00")
    expect(figure(body, "Income (AUD)")).to_contain_text("80.00")
    expect(figure(body, "Total return (AUD)")).to_contain_text("122.00")
    expect(figure(body, "Benchmark SYN_BENCH")).to_contain_text("10.00%")
    toggle = body.get_by_role("button", name="SYNA.ASX, show detail")
    toggle.focus()
    page.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(toggle).to_be_focused()
    expect(body.locator(".holding-detail")).to_contain_text("72.00")
    capture(page, "performance")

    # Review: a missing rate blocks confirmation; decisions can be undone.
    body = go(page, "review")
    expect(body).to_contain_text("Nothing to review")
    page.locator("#review-kind").select_option("missing_fx")
    body.get_by_label("Reference").fill("sample.csv row 4")
    body.get_by_label("Description").fill("USD 20.00 with no rate")
    body.get_by_role("button", name="Add to queue").click()
    confirm_button = body.get_by_role("button", name=re.compile("^Confirm"))
    expect(confirm_button).to_be_disabled()
    body.get_by_role("button", name=re.compile("^Correct")).click()
    dialog = page.locator("#review-dialog")
    dialog.get_by_label("Exchange rate").fill("0")
    confirm(page, "Record correction")
    expect(dialog).to_contain_text("positive rate")
    dialog.get_by_label("Exchange rate").fill("0.65")
    confirm(page, "Record correction")
    expect(body).to_contain_text("fx: 0.65")
    confirm_button.click()
    confirm(page, "Confirm entry")
    expect(body).to_contain_text("confirmed")
    capture(page, "review")
    body.get_by_role("button", name=re.compile("^Undo ")).click()
    expect(confirm_button).to_be_visible()
    confirm_button.click()
    confirm(page, "Confirm entry")
    expect(body).to_contain_text("confirmed")

    # Cash: one cent out, then a reversal, which has no undo of its own.
    body = go(page, "cash")
    body.get_by_label("Cash ledger CSV").set_input_files(upload("ledger.csv", LEDGER))
    body.get_by_role("button", name="Preview cash").click()
    expect(body).to_contain_text("no row is checked")
    expect(body).to_contain_text("Unchecked")
    body.get_by_label("Statement CSV (optional)").set_input_files(upload("statement.csv", STATEMENT))
    body.get_by_role("button", name="Preview cash").click()
    expect(body).to_contain_text("Mismatch")
    expect(figure(body, "broker balance")).to_have_text("AUD 74.99")
    capture(page, "cash-preview")
    body.get_by_role("button", name="Review save").click()
    confirm(page, "Save ledger")
    expect(body.locator(".status.ok").first).to_contain_text("Cash ledger saved")
    body.get_by_role("button", name="Reverse S").click()
    expect(page.locator("#review-dialog")).to_contain_text("cannot be undone")
    confirm(page, "Add reversal")
    expect(figure(body, "broker balance")).to_have_text("AUD 100.00")
    expect(body.get_by_role("button", name="Undo last upload")).to_have_count(0)
    capture(page, "cash")

    # Another entity sees none of it.
    open_portfolio(page, "Trust B")
    body = go(page, "import")
    expect(body).to_contain_text("No imports yet")
    expect(body).not_to_contain_text("broker.csv")
    expect(go(page, "review")).to_contain_text("Nothing to review")
    expect(go(page, "cash")).to_contain_text("No cash ledger saved")
    body = go(page, "performance")
    expect(body).to_contain_text("No price file saved")
    expect(body).not_to_contain_text("122.00")
    go(page, "holdings")
    expect(page.locator("#holdings-rows button.drill")).to_have_count(0)

    # Reload keeps the saved records of each entity.
    open_portfolio(page, "Person A")
    page.reload()
    go(page, "holdings")
    expect(page.locator("#holdings-rows button.drill")).to_have_count(2)
    expect(go(page, "review")).to_contain_text("sample.csv row 4")
    expect(figure(go(page, "cash"), "broker balance")).to_have_text("AUD 100.00")
    capture(page, "portfolios-after-reload")

    # A copy of the database restores everything.
    copy = tmp_path / "restored.sqlite3"
    shutil.copy(page.db, copy)
    with running(copy) as base:
        api = Api(base)
        listed = api.post("/api/portfolios", {"action": "list"})[1]["portfolios"]
        person = next(p["id"] for p in listed if p["owner"] == "Person A")
        assert api.load(person)["income_totals"]["taxable_income"] == "110.00"
        assert api.ok("cash.get", id=person)["balances"][0]["balance"] == "100.00"
        assert api.ok("review.list", id=person)["items"][0]["status"] == "confirmed"
        assert len(api.ok("import.history", id=person)["imports"]) == 4


def test_server_going_away_is_reported_and_recoverable(app):
    page = app
    create(page, "Person A")
    open_portfolio(page, "Person A")
    body = go(page, "import")
    body.get_by_label("Broker CSV file").set_input_files(upload("broker.csv", BROKER))
    page.route("**/api/workspace", lambda route: route.abort())
    body.get_by_role("button", name="Preview file").click()
    expect(body.get_by_role("alert")).to_contain_text("not answering")
    expect(body.locator(".status.ok")).to_have_count(0)
    capture(page, "offline")
    page.unroute("**/api/workspace")
    body.get_by_role("button", name="Preview file").click()
    expect(figure(body, "New")).to_have_text("2")


def test_unsaved_trades_block_an_import_commit(app):
    page = app
    create(page, "Person A")
    open_portfolio(page, "Person A")
    go(page, "holdings")
    page.get_by_role("button", name="Load synthetic demo").click()
    expect(page.locator("#context")).to_contain_text("unsaved")
    body = broker_preview(page, BROKER)
    expect(body).to_contain_text("Save or discard the unsaved trades")
    expect(body.get_by_role("button", name="Review commit")).to_be_disabled()


def test_long_values_stay_on_screen(app):
    page = app
    owner = "Example Family Discretionary Investment Trust No 2 of the Synthetic Estate"
    create(page, owner)
    open_portfolio(page, owner)
    body = go(page, "cash")
    ledger = (
        "portfolio,reference,date,account,currency,kind,amount,target\n"
        f"A,{'REFERENCE' * 8},2026-01-01,{'broker' * 10},AUD,deposit,123456789012.34,\n"
    )
    body.get_by_label("Cash ledger CSV").set_input_files(upload("long.csv", ledger))
    body.get_by_role("button", name="Preview cash").click()
    expect(body).to_contain_text("123456789012.34")
    capture(page, "long-values")


def test_screens_explain_how_to_turn_on_saving(browser):  # noqa: F811
    with running(None) as base:
        context = browser.new_context()
        page = context.new_page()
        for route in ["import", "performance", "review", "cash", "portfolios"]:
            page.goto(f"{base}/#/{route}")
            expect(page.locator("#workspace-body")).to_contain_text("--portfolio-db")
            expect(page.locator("#workspace-body input")).to_have_count(0)
        context.close()


def test_problem_rows_can_be_sent_to_review_once(app):
    page = app
    create(page, "Person A")
    open_portfolio(page, "Person A")
    body = go(page, "import")
    text = (
        "date,code,type,qty,price,brokerage,currency\n"
        "02/07/25,SYNA,Buy,1,1.50,0,AUD\n"
        "2025-07-02,SYNU,Buy,1,20.00,0,USD\n"
    )
    body.get_by_label("Broker CSV file").set_input_files(upload("bad.csv", text))
    body.get_by_role("button", name="Preview file").click()
    send = body.get_by_role("button", name="Send 2 problems to the review queue")
    send.click()
    expect(body.locator(".status.ok")).to_contain_text("Sent 2")
    body = go(page, "review")
    expect(body.locator("[data-entry]")).to_have_count(2)
    expect(body).to_contain_text("Missing exchange rate")
    expect(body).to_contain_text("four-digit year")
    body = go(page, "import")
    body.get_by_role("button", name="Preview file").click()
    send.click()
    expect(go(page, "review").locator("[data-entry]")).to_have_count(2)
