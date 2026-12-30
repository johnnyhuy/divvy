"""Portfolio routes and screen on top of PortfolioStore (#36). Synthetic data only."""

import json
import re
import urllib.error
import urllib.request
from contextlib import contextmanager
from threading import Thread

import pytest
from test_ui_tasks import browser, expect, shot  # noqa: F401  (fixtures and helpers)

from divvy_ui.server import make_server, parse_args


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


def call(base, body, headers=None):
    request = urllib.request.Request(
        f"{base}/api/portfolios",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


CSV = (
    "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"
    "SYNZ,ASX,SYNTHETIC Zed,2024-03-01,Buy,10,5.00,AUD,1,AUD,1\n"
)


def save_body(loaded, trades):
    return {
        "action": "save",
        "id": loaded["id"],
        "owner": loaded["owner"],
        "revision": loaded["revision"],
        "trades": trades,
        "fy": 2026,
        "prior_losses": "0",
        "discount": "0.5",
    }


def test_portfolios_are_off_unless_a_database_is_given(monkeypatch):
    monkeypatch.delenv("DIVVY_PORTFOLIO_DB", raising=False)
    assert parse_args([]).portfolio_db is None
    with running(None) as base:
        status, payload = call(base, {"action": "list"})
        assert status == 200 and payload["available"] is False
        assert call(base, {"action": "create", "owner": "A"})[0] == 409


def test_create_select_save_and_stale_writes(tmp_path):
    with running(tmp_path / "p.sqlite3") as base:
        first = call(base, {"action": "create", "owner": "Example Person"})[1]["id"]
        second = call(base, {"action": "create", "owner": "Example Trust"})[1]["id"]
        call(base, {"action": "select", "id": second})
        listed = call(base, {"action": "list"})[1]["portfolios"]
        assert [(p["owner"], p["selected"]) for p in listed] == [
            ("Example Person", False),
            ("Example Trust", True),
        ]
        loaded = call(base, {"action": "load", "id": first})[1]
        assert call(base, save_body(loaded, CSV))[0] == 200
        status, payload = call(base, save_body(loaded, ""))  # revision is now stale
        assert status == 409 and "reload" in payload["error"].lower()
        assert call(base, {"action": "load", "id": first})[1]["trades"] == CSV
        assert call(base, {"action": "load", "id": second})[1]["trades"] == ""
        assert call(base, {"action": "load", "id": "nope"})[0] == 404


def test_bad_trades_and_other_origins_change_nothing(tmp_path):
    with running(tmp_path / "p.sqlite3") as base:
        key = call(base, {"action": "create", "owner": "Example Person"})[1]["id"]
        loaded = call(base, {"action": "load", "id": key})[1]
        assert call(base, save_body(loaded, "not,a,trade\n1,2,3\n"))[0] == 400
        status, _ = call(base, {"action": "list"}, {"Origin": "http://example.invalid"})
        assert status == 403
        assert call(base, {"action": "load", "id": key})[1]["revision"] == loaded["revision"]


@pytest.fixture(params=["desktop", "mobile"])
def screen(request, browser, tmp_path):  # noqa: F811
    size = {"width": 1280, "height": 800} if request.param == "desktop" else {"width": 390, "height": 844}
    errors = []
    with running(tmp_path / "p.sqlite3") as base:
        context = browser.new_context(viewport=size, reduced_motion="reduce")
        page = context.new_page()
        page.size_name = request.param
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(f"{base}/#/portfolios")
        yield page
        context.close()
    assert not errors, errors


def go(page, route):
    page.evaluate("(route) => { location.hash = `#/${route}`; }", route)


def test_portfolio_flow_review_save_reload_undo(screen):
    page = screen
    body = page.locator("#preview-body")
    expect(page.locator("#preview-view .preview-notice")).to_be_hidden()
    expect(body).to_contain_text("No portfolios yet")
    for owner in ["Example Person", "Example Trust"]:
        body.get_by_label("Owner").fill(owner)
        body.get_by_role("button", name="Create portfolio").click()
        expect(body.get_by_role("button", name=f"Open {owner}")).to_be_visible()

    body.get_by_role("button", name="Open Example Person").click()
    expect(page.locator("#context")).to_contain_text("Example Person")
    go(page, "holdings")
    page.get_by_role("button", name="Load synthetic demo").click()
    expect(page.locator("#context")).to_contain_text("unsaved")
    go(page, "portfolios")

    save = body.get_by_role("button", name="Save to Example Person")
    save.click()
    dialog = page.locator("#review-dialog")
    expect(dialog).to_contain_text("7 trades")
    page.keyboard.press("Escape")
    expect(save).to_be_focused()
    save.click()
    dialog.get_by_role("button", name="Save trades").click()
    expect(page.locator("#toast-stack")).to_contain_text("Saved to Example Person")
    expect(page.locator("#context")).not_to_contain_text("unsaved")
    shot(page, f"align-{page.size_name}-portfolios-real")

    body.get_by_role("button", name="Open Example Trust").click()
    go(page, "holdings")
    expect(page.locator("#context")).to_contain_text("Example Trust")
    expect(page.locator("#holdings-rows button.drill")).to_have_count(0)

    go(page, "portfolios")
    body.get_by_role("button", name="Open Example Person").click()
    page.reload()
    go(page, "holdings")
    expect(page.locator("#holdings-rows button.drill")).to_have_count(4)
    expect(page.locator("#context")).to_contain_text("Example Person")

    go(page, "portfolios")
    page.get_by_role("button", name="Save to Example Person").click()
    page.locator("#review-dialog").get_by_role("button", name="Save trades").click()
    page.get_by_role("button", name=re.compile("^Undo$")).click()
    expect(page.locator("#toast-stack")).to_contain_text("Save undone")


def create_and_open(page, owner):
    body = page.locator("#preview-body")
    body.get_by_label("Owner").fill(owner)
    body.get_by_role("button", name="Create portfolio").click()
    body.get_by_role("button", name=f"Open {owner}").click()
    expect(page.locator("#context")).to_contain_text(owner)


def load_demo_then_return(page):
    go(page, "holdings")
    page.get_by_role("button", name="Load synthetic demo").click()
    expect(page.locator("#context")).to_contain_text("unsaved")
    go(page, "portfolios")


def test_switching_with_unsaved_trades_asks_first(screen):
    page = screen
    create_and_open(page, "Example Person")
    body = page.locator("#preview-body")
    body.get_by_label("Owner").fill("Example Trust")
    body.get_by_role("button", name="Create portfolio").click()
    load_demo_then_return(page)
    other = body.get_by_role("button", name="Open Example Trust")
    other.click()
    dialog = page.locator("#review-dialog")
    expect(dialog).to_contain_text("not saved")
    page.keyboard.press("Escape")
    expect(other).to_be_focused()
    expect(page.locator("#context")).to_contain_text("Example Person")
    other.click()
    dialog.get_by_role("button", name="Discard and open").click()
    expect(page.locator("#context")).to_contain_text("Example Trust")
    expect(page.locator("#context")).not_to_contain_text("unsaved")


def test_failed_save_shows_an_error_and_no_success(screen):
    page = screen
    create_and_open(page, "Example Person")
    load_demo_then_return(page)

    def fail_saves(route):
        if route.request.post_data_json["action"] != "save":
            return route.fallback()
        return route.fulfill(status=500, content_type="application/json", body='{"error": "Disk is full. Nothing was changed."}')

    page.route("**/api/portfolios", fail_saves)
    page.get_by_role("button", name="Save to Example Person").click()
    page.locator("#review-dialog").get_by_role("button", name="Save trades").click()
    expect(page.locator("#preview-body [role=alert]").first).to_contain_text("Disk is full")
    expect(page.locator("#toast-stack")).not_to_contain_text("Saved to")
    expect(page.locator("#context")).to_contain_text("unsaved")
