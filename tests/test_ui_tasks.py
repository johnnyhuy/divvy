"""Browser checks for tasks, keyboard, dialogs, reminders, local AI and layout.

Synthetic data only. Runs when Playwright and Chromium are available, and is
required when DIVVY_UI_SMOKE=1.
"""

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from threading import Thread

import pytest

from divvy_ui import ai
from divvy_ui.server import make_server

REQUIRED = os.getenv("DIVVY_UI_SMOKE") == "1"
OUTPUT = os.getenv("DIVVY_UI_SMOKE_DIR")
DEMO = Path(__file__).resolve().parent.parent / "samples" / "demo-trades.synthetic.csv"
try:
    from playwright.sync_api import Error, expect, sync_playwright
except ImportError:
    if REQUIRED:
        raise
    pytest.skip("Install Playwright to run the UI tests", allow_module_level=True)

NOW = datetime(2026, 11, 11, 10, 0)  # A Wednesday morning, local time.

# A stand-in for the browser's Notification API with a chosen permission.
NOTIFICATIONS = """(mode) => {
  window.__sent = JSON.parse(sessionStorage.getItem("sent") || "[]");
  window.__asked = 0;
  if (mode === "unsupported") { delete window.Notification; return; }
  class Fake {
    static permission = sessionStorage.getItem("permission")
      || (mode === "denied" ? "denied" : mode === "throws" ? "granted" : "default");
    static async requestPermission() {
      window.__asked += 1;
      Fake.permission = "granted";
      sessionStorage.setItem("permission", "granted");
      return "granted";
    }
    constructor(title, options) {
      if (mode === "throws") throw new TypeError("Illegal constructor");
      window.__sent.push(title);
      sessionStorage.setItem("sent", JSON.stringify(window.__sent));
    }
    close() {}
  }
  window.Notification = Fake;
}"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch(headless=True)
        except (Error, OSError) as exc:
            if REQUIRED:
                raise
            pytest.skip(f"Chromium unavailable: {exc}")
        with instance:
            yield instance


@pytest.fixture(scope="module")
def base_url():
    with make_server("127.0.0.1", 0) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        yield f"http://127.0.0.1:{server.server_port}/"
        server.shutdown()
        thread.join()


@pytest.fixture
def make_page(browser, base_url):
    contexts, errors = [], []

    def make(path="", notifications=None, **context_options):
        context = browser.new_context(**context_options)
        contexts.append(context)
        page = context.new_page()
        page.clock.install(time=NOW)
        if notifications:
            page.add_init_script(f"({NOTIFICATIONS})({json.dumps(notifications)})")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "console",
            # A refused AI request is an expected 5xx that Chromium still logs.
            lambda m: m.type == "error"
            and "Failed to load resource" not in m.text
            and errors.append(m.text),
        )
        page.goto(base_url + path)
        return page

    yield make
    for context in contexts:
        context.close()
    assert not errors, errors


@pytest.fixture
def page(make_page):
    return make_page(viewport={"width": 1280, "height": 800})


def shot(page, name):
    if OUTPUT:
        Path(OUTPUT).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=Path(OUTPUT) / f"{name}.png")


def add(page, text):
    page.locator("#main").focus()
    page.keyboard.press("q")
    page.locator("#task-title").fill(text)
    page.keyboard.press("Enter")
    expect(page.locator("#editor")).to_be_hidden()


def titles(page):
    return page.locator("#task-view .task-title")


def focused(page):
    return page.evaluate(
        "() => document.activeElement.id || document.activeElement.textContent.trim()"
    )


def test_quick_add_views_and_reload(page):
    expect(page.get_by_role("heading", name="Nothing due today")).to_be_visible()
    page.keyboard.press("q")
    page.locator("#task-title").fill("Lodge statement today 4pm p1 #Tax !30m")
    expect(page.locator("#task-date")).to_have_value("2026-11-11")
    expect(page.locator("#task-time")).to_have_value("16:00")
    expect(page.locator("#task-priority")).to_have_value("1")
    expect(page.locator("#task-project")).to_have_value("Tax")
    expect(page.locator("#task-reminder")).to_have_value("30")
    shot(page, "tasks-quick-add")
    page.keyboard.press("Enter")
    expect(page.locator("#editor")).to_be_hidden()
    page.keyboard.press("g")
    page.keyboard.press("i")
    expect(page.get_by_role("heading", name="Inbox", level=1)).to_be_visible()
    add(page, "Sort papers")
    add(page, "Book dentist tomorrow")
    page.reload()
    expect(titles(page)).to_have_text(["Book dentist", "Sort papers"])
    page.get_by_role("link", name="Today").click()
    expect(titles(page)).to_have_text(["Lodge statement"])
    shot(page, "tasks-today")
    page.get_by_role("link", name="Upcoming").click()
    expect(titles(page)).to_have_text(["Book dentist"])
    expect(page.get_by_role("heading", name=re.compile("Tomorrow"))).to_be_visible()
    page.locator("#project-list").get_by_role("link", name="Tax").click()
    expect(titles(page)).to_have_text(["Lodge statement"])


def test_recognised_words_can_be_kept_as_text(page):
    page.keyboard.press("q")
    page.locator("#task-title").fill("Read Today")
    page.get_by_role("button", name="Keep “Today” as text").click()
    page.keyboard.press("Enter")
    page.get_by_role("link", name="Inbox").click()
    # Added from the Today view, so it keeps today as its date and the full name.
    expect(titles(page)).to_have_text(["Read Today"])


def test_edit_complete_delete_and_undo(page):
    add(page, "Water plants today")
    page.locator(".task-body").click()
    page.locator("#task-title").fill("Water the ferns")
    page.locator("#task-notes").fill("Back room")
    page.keyboard.press("ControlOrMeta+Enter")
    expect(titles(page)).to_have_text(["Water the ferns"])
    expect(page.locator(".task-body")).to_be_focused()

    page.get_by_role("button", name="Complete: Water the ferns").click()
    expect(titles(page)).to_have_count(0)
    page.get_by_role("button", name="Undo").click()
    expect(titles(page)).to_have_text(["Water the ferns"])

    page.get_by_role("button", name="Complete: Water the ferns").click()
    page.get_by_role("button", name="Show completed (1)").click()
    page.get_by_role("button", name="Reopen: Water the ferns").click()
    expect(page.get_by_role("button", name="Complete: Water the ferns")).to_be_visible()

    page.get_by_role("button", name="Delete: Water the ferns").click()
    expect(titles(page)).to_have_count(0)
    page.keyboard.press("ControlOrMeta+z")
    expect(titles(page)).to_have_text(["Water the ferns"])
    page.reload()
    expect(titles(page)).to_have_text(["Water the ferns"])


def test_keyboard_navigation_respects_text_fields(page):
    add(page, "First today")
    add(page, "Second today")
    page.locator("#main").focus()
    page.keyboard.press("j")
    expect(page.locator(".task-body").nth(0)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.locator(".task-body").nth(1)).to_be_focused()
    page.keyboard.press("k")
    page.keyboard.press("e")
    expect(titles(page)).to_have_text(["Second"])
    expect(page.locator(".task-body")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#editor")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#editor")).to_be_hidden()

    page.keyboard.press("g")
    page.keyboard.press("h")
    expect(page.locator("#view-title")).to_have_text("Holdings")
    page.locator("#prior-losses").fill("")
    page.locator("#prior-losses").press_sequentially("qge?/m")
    expect(page.locator("#prior-losses")).to_have_value("qge?/m")
    expect(page.locator("dialog[open]")).to_have_count(0)

    page.locator("#main").focus()
    page.keyboard.press("?")
    expect(page.get_by_role("dialog", name="Keyboard shortcuts")).to_be_visible()
    shot(page, "shortcuts-help")
    page.keyboard.press("Escape")

    page.locator("#settings-open").click()
    page.locator("#single-keys").uncheck()
    page.keyboard.press("Escape")
    expect(page.locator("#settings")).to_be_hidden()
    page.locator("#main").focus()
    page.keyboard.press("q")
    expect(page.locator("dialog[open]")).to_have_count(0)


def test_search_and_actions(page):
    add(page, "Archive receipts #Tax")
    page.keyboard.press("ControlOrMeta+k")
    box = page.get_by_role("combobox")
    expect(box).to_be_focused()
    box.fill("receipts")
    expect(page.get_by_role("option")).to_have_count(1)
    page.keyboard.press("Enter")
    expect(page.locator("#task-title")).to_have_value("Archive receipts")
    page.keyboard.press("Escape")
    expect(page.locator("#editor")).to_be_hidden()
    page.keyboard.press("ControlOrMeta+k")
    box.fill("go to cgt")
    page.keyboard.press("Enter")
    expect(page.locator("#view-title")).to_have_text("CGT summary")


def test_modal_layers_trap_and_return_focus(page):
    opener = page.locator("#rail .add-trigger")
    opener.click()
    expect(page.locator("#task-title")).to_be_focused()
    for _ in range(20):
        page.keyboard.press("Tab")
        assert page.evaluate(
            "() => !document.activeElement.closest('.app, .topbar')"
        ), "focus escaped the dialog"
    page.locator("#task-title").fill("Half written")
    page.keyboard.press("Escape")
    confirm = page.get_by_role("dialog", name="Discard changes?")
    expect(confirm).to_be_visible()
    expect(page.locator("dialog[open]")).to_have_count(2)
    page.keyboard.press("Escape")
    expect(confirm).to_be_hidden()
    expect(page.locator("#task-title")).to_have_value("Half written")
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Discard").click()
    expect(page.locator("dialog[open]")).to_have_count(0)
    expect(opener).to_be_focused()


def open_settings(page):
    page.locator("#settings-open").click()


def test_notifications_need_opt_in_then_fire_once(make_page):
    page = make_page(notifications="granted", viewport={"width": 1280, "height": 800})
    add(page, "Call bank today 10:05am")
    assert page.evaluate("window.__asked") == 0
    open_settings(page)
    expect(page.locator("#notify-state")).to_contain_text("off")
    page.get_by_role("button", name="Turn on desktop notifications").click()
    expect(page.locator("#notify-state")).to_contain_text("on.")
    assert page.evaluate("window.__asked") == 1
    page.get_by_role("button", name="Send a test").click()
    assert page.evaluate("window.__sent") == ["divvy test reminder"]
    shot(page, "settings-notifications")
    page.keyboard.press("Escape")
    page.clock.fast_forward("05:30")
    page.wait_for_function("window.__sent.includes('Call bank')")
    page.clock.fast_forward("02:00")
    page.reload()
    page.clock.fast_forward("01:00")
    assert page.evaluate("window.__sent").count("Call bank") == 1
    expect(page.locator(".reminder-card")).to_have_count(0)


@pytest.mark.parametrize(
    "mode,message",
    [
        ("denied", "blocked"),
        ("unsupported", "does not support"),
        ("throws", "on."),
        ("default", "off"),
    ],
)
def test_reminders_fall_back_inside_the_app(make_page, mode, message):
    page = make_page(notifications=mode, viewport={"width": 1280, "height": 800})
    open_settings(page)
    if mode == "throws":
        page.get_by_role("button", name="Turn on desktop notifications").click()
    expect(page.locator("#notify-state")).to_contain_text(message)
    if mode in ("denied", "unsupported"):
        expect(page.locator("#notify-toggle")).to_be_disabled()
    page.keyboard.press("Escape")
    expect(page.locator("#settings")).to_be_hidden()
    add(page, "Pay invoice today 10:05am")
    page.clock.set_system_time(NOW + timedelta(minutes=6))
    page.clock.run_for(16_000)
    card = page.locator(".reminder-card")
    expect(card).to_contain_text("Pay invoice")
    expect(card).to_contain_text("Due today at 10:05")
    shot(page, f"reminder-{mode}")
    page.reload()
    expect(card).to_have_count(1)
    card.get_by_role("button", name="Dismiss").click()
    page.reload()
    page.clock.run_for(16_000)
    expect(page.locator(".reminder-card")).to_have_count(0)


def test_local_ai_preview_apply_and_failures(page, monkeypatch):
    state = {"down": True, "sent": []}

    def transport(method, port, path, payload=None):
        if state["down"]:
            raise ConnectionRefusedError
        if method == "GET":
            return 200, {"models": [{"name": "synthetic-model"}]}
        state["sent"].append(json.dumps(payload))
        if "subtasks" in payload["messages"][0]["content"]:
            content = {"subtasks": ["Find the form", "Fill it in"]}
        else:
            content = {"title": "Submit the sample form", "notes": "By Friday"}
        return 200, {"message": {"content": json.dumps(content)}}

    monkeypatch.setattr(ai, "loopback_transport", transport)
    page.keyboard.press("q")
    page.locator("#task-title").fill("form thing tomorrow")
    page.get_by_role("button", name="Rewrite").click()
    expect(page.locator("#assist-output")).to_contain_text("not set up")
    page.get_by_role("button", name="Open AI settings").click()
    page.get_by_role("button", name="Check connection").click()
    expect(page.locator("#ai-state")).to_contain_text("not answering")
    shot(page, "ai-unavailable")
    state["down"] = False
    page.get_by_role("button", name="Check connection").click()
    expect(page.locator("#ai-state")).to_contain_text("ready")
    page.keyboard.press("Escape")
    expect(page.locator("#settings")).to_be_hidden()
    expect(page.locator("#editor")).to_be_visible()

    page.get_by_role("button", name="Rewrite").click()
    suggestion = page.get_by_role("textbox", name="Suggested name")
    expect(suggestion).to_have_value("Submit the sample form")
    expect(page.locator("#task-title")).to_have_value("form thing tomorrow")
    suggestion.fill("Submit the edited form")
    shot(page, "ai-preview")
    page.get_by_role("button", name="Apply").click()
    expect(page.locator("#task-title")).to_have_value("Submit the edited form")
    expect(page.locator("#task-date")).to_have_value("2026-11-12")

    page.get_by_role("button", name="Break into subtasks").click()
    page.get_by_role("textbox", name="Subtask 1").fill("Find the blank form")
    page.get_by_role("button", name="Remove subtask 2").click()
    page.get_by_role("button", name="Apply").click()
    page.locator("#task-save").click()
    page.get_by_role("link", name="Upcoming").click()
    expect(page.locator(".task-meta")).to_contain_text("0/1 subtasks")
    page.get_by_role("link", name="Inbox").click()
    expect(titles(page)).to_have_text(
        ["Submit the edited form", "Find the blank form"]
    )
    assert all("holdings" not in body and "SYN" not in body for body in state["sent"])

    state["down"] = True
    page.locator(".task-body").first.click()
    page.get_by_role("button", name="Rewrite").click()
    expect(page.locator("#assist-output")).to_contain_text("Your task is unchanged")
    expect(page.locator("#task-title")).to_have_value("Submit the edited form")


def test_financial_views_import_and_export(page, tmp_path):
    page.get_by_role("link", name="Holdings").click()
    local = tmp_path / "synthetic.csv"
    local.write_text(DEMO.read_text(encoding="utf-8"), encoding="utf-8")
    page.locator("#csv-file").set_input_files(local)
    expect(page.locator("#holdings-rows tr:not(.parcels)")).to_have_count(4)
    expect(page.locator('[data-count="holdings"]')).to_have_text("4")
    page.get_by_role("link", name="EOFY labels").click()
    expect(page.locator("#label-18h")).to_have_text("$258.31")
    expect(page.locator("#label-18a")).to_have_text("$131.31")
    page.get_by_role("link", name="Historical cost").click()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download CSV").click()
    assert download.value.suggested_filename == "divvy-historical-cost-FY2026.csv"
    page.locator("#clear-data").click()
    expect(page.locator("#historical-empty")).to_be_visible()
    stored = page.evaluate("JSON.stringify(localStorage)")
    assert "SYNA" not in stored, "trades must not be written to browser storage"


def test_mobile_drawer_sheets_and_layout(make_page):
    page = make_page(
        viewport={"width": 390, "height": 780},
        has_touch=True,
        reduced_motion="reduce",
    )
    menu = page.get_by_role("button", name="Open menu")
    expect(page.get_by_role("link", name="Inbox")).to_be_hidden()
    menu.click()
    expect(page.get_by_role("button", name="Close menu")).to_be_focused()
    assert page.evaluate("document.querySelector('#main').inert")
    shot(page, "mobile-drawer")
    page.keyboard.press("Escape")
    expect(menu).to_be_focused()
    menu.click()
    page.get_by_role("link", name="Inbox").click()
    expect(page.locator("#view-title")).to_have_text("Inbox")
    expect(page.locator("#main")).to_be_focused()

    page.locator(".topbar .add-trigger").click()
    page.locator("#task-title").fill(
        "A synthetic task with a very long unbroken word "
        "supercalifragilisticexpialidocioussupercalifragilistic tomorrow"
    )
    shot(page, "mobile-add")
    page.locator("#task-save").click()
    assert (
        page.evaluate(
            "getComputedStyle(document.querySelector('.rail')).transitionDuration"
        )
        == "0s"
    )

    for view in ("inbox", "upcoming", "holdings", "cgt", "historical", "eofy"):
        page.goto(page.url.split("#")[0] + f"#/{view}")
        if view == "holdings":
            page.locator("#load-demo").click()
            expect(page.locator("#holdings-rows tr:not(.parcels)")).to_have_count(4)
        overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        assert overflow <= 0, f"{view} scrolls sideways by {overflow}px"
        shot(page, f"mobile-{view}")


def test_collapsed_sidebar_persists(page):
    page.keyboard.press("m")
    expect(page.get_by_role("button", name="Expand sidebar")).to_be_visible()
    page.reload()
    expect(page.get_by_role("button", name="Expand sidebar")).to_be_visible()
    expect(page.get_by_role("link", name="Inbox")).to_be_visible()


def test_two_tabs_share_tasks(page):
    other = page.context.new_page()
    other.clock.install(time=NOW)
    other.goto(page.url)
    add(page, "From the first tab today")
    expect(titles(other)).to_have_text(["From the first tab"])
