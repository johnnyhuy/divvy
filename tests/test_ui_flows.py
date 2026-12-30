"""Financial flows: context, drill-down, states, previews, contrast and layout.

Synthetic data only, desktop and mobile Chromium.
"""

import re

import pytest
from test_ui_tasks import DEMO, base_url, browser, expect, make_page, shot  # noqa: F401  (shared helpers)  # noqa: F401  (fixtures)

SIZES = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {"viewport": {"width": 390, "height": 844}, "has_touch": True},
}
REAL = ["holdings", "cgt", "historical", "eofy"]
PREVIEWS = ["import", "performance", "review", "cash", "portfolios"]


@pytest.fixture(params=SIZES)
def screen(request, make_page):  # noqa: F811
    def open_at(route):
        page = make_page(f"#/{route}", reduced_motion="reduce", **SIZES[request.param])
        page.size_name = request.param
        return page

    return open_at


def load_demo(page):
    page.get_by_role("button", name="Load synthetic demo").click()
    expect(page.locator("#status")).to_contain_text("Calculated locally")


def assert_no_page_overflow(page):
    wider = page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert wider <= 0, f"page is {wider}px wider than the screen"


def go(page, route):
    page.evaluate("(route) => { location.hash = `#/${route}`; }", route)


def test_context_is_the_same_on_every_financial_screen(screen):
    page = screen("holdings")
    context = page.locator("#context")
    expect(context).to_contain_text("No trades loaded")
    load_demo(page)
    for route in REAL:
        go(page, route)
        expect(context).to_contain_text("Synthetic demo")
        expect(context).to_contain_text("FY2026")
        expect(context).to_contain_text("1 Jul 2025 to 30 Jun 2026")
        expect(context).to_contain_text("AUD")
        assert_no_page_overflow(page)
        shot(page, f"align-{page.size_name}-{route}")
    go(page, "today")
    expect(context).to_be_hidden()


def test_holdings_summary_then_drill_down_by_keyboard(screen):
    page = screen("holdings")
    load_demo(page)
    summary = page.locator("#holdings-figures")
    expect(summary).to_contain_text("Total cost base (AUD)")
    expect(summary).to_contain_text("Open holdings")
    toggle = page.locator("#holdings-rows button.drill").first
    expect(toggle).to_have_attribute("aria-expanded", "false")
    toggle.focus()
    page.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(toggle).to_be_focused()
    detail = page.locator("#holdings-rows tr.parcels").first
    expect(detail).to_contain_text("Acquired")
    shot(page, f"align-{page.size_name}-holdings-parcels")
    page.keyboard.press("Enter")
    expect(detail).to_be_hidden()


def test_money_is_right_aligned_and_labelled_on_phones(screen):
    page = screen("cgt")
    go(page, "holdings")
    load_demo(page)
    go(page, "cgt")
    amount = page.locator("#cgt-disposal-rows td.num").first
    expect(amount).to_be_visible()
    style = amount.evaluate(
        "(el) => [getComputedStyle(el).textAlign, getComputedStyle(el).fontVariantNumeric]"
    )
    assert style[0] == "right" and "tabular-nums" in style[1]
    cell = page.locator("#cgt-disposal-rows td[data-label='Proceeds (AUD)']").first
    expect(cell).to_be_visible()


def test_loading_then_error_with_retry(screen):
    page = screen("holdings")
    held = []
    page.route("**/api/report", lambda route: held.append(route))
    page.get_by_role("button", name="Load synthetic demo").click()
    expect(page.locator("#status")).to_contain_text("Calculating")
    expect(page.locator("#recalculate")).to_be_disabled()
    page.wait_for_function("() => true")
    held[0].fulfill(status=500, content_type="application/json", body='{"error": "The calculator stopped"}')
    expect(page.locator("#status")).to_contain_text("The calculator stopped")
    expect(page.locator("#status")).to_contain_text("Error")
    page.unroute("**/api/report")
    page.get_by_role("button", name="Try again").click()
    expect(page.locator("#status")).to_contain_text("Calculated locally")


def test_clearing_trades_can_be_undone(screen):
    page = screen("holdings")
    load_demo(page)
    rows = page.locator("#holdings-rows button.drill")
    count = rows.count()
    page.get_by_role("button", name="Clear").click()
    expect(rows).to_have_count(0)
    page.get_by_role("button", name="Undo").click()
    expect(rows).to_have_count(count)


@pytest.mark.parametrize("route", PREVIEWS)
def test_previews_are_labelled_and_never_write(screen, route):
    page = screen(route)
    writes = []
    page.on("request", lambda r: r.method != "GET" and writes.append(r.url))
    notice = page.locator("#preview-view .preview-notice")
    expect(notice).to_contain_text("Synthetic preview")
    expect(notice).to_contain_text("Nothing here is saved")
    expect(page.locator("#context")).to_contain_text("Sample portfolio")
    expect(page.locator("#context")).to_contain_text("AUD")
    assert_no_page_overflow(page)
    shot(page, f"align-{page.size_name}-preview-{route}")
    state = page.get_by_label("Preview state")
    for value, text in [("loading", "Loading"), ("empty", "Nothing"), ("error", "Error")]:
        state.select_option(value)
        expect(page.locator("#preview-body")).to_contain_text(text)
        assert_no_page_overflow(page)
    page.get_by_role("button", name="Try again").click()
    expect(state).to_have_value("sample")
    assert not writes, writes


def test_review_queue_confirm_correct_dismiss_undo(screen):
    page = screen("review")
    pending = page.locator("#preview-body [data-entry]")
    start = pending.count()
    assert start >= 3
    confirm = pending.first.get_by_role("button", name=re.compile("^Confirm"))
    confirm.click()
    dialog = page.locator("#review-dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("AUD")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(confirm).to_be_focused()
    expect(pending).to_have_count(start)

    confirm.click()
    dialog.get_by_role("button", name="Confirm in preview").click()
    expect(pending).to_have_count(start - 1)
    expect(page.locator("#toast-stack")).to_contain_text("Preview only")
    page.get_by_role("button", name="Undo").click()
    expect(pending).to_have_count(start)

    pending.first.get_by_role("button", name=re.compile("^Correct")).click()
    dialog.get_by_label("Amount (AUD)").fill("abc")
    dialog.get_by_role("button", name="Apply correction in preview").click()
    expect(dialog).to_contain_text("Enter an amount")
    dialog.get_by_label("Amount (AUD)").fill("1234.50")
    dialog.get_by_role("button", name="Apply correction in preview").click()
    expect(pending.first).to_contain_text("$1,234.50")

    pending.first.get_by_role("button", name=re.compile("^Dismiss")).click()
    expect(pending).to_have_count(start - 1)
    page.get_by_role("button", name="Undo").click()
    expect(pending).to_have_count(start)


def test_import_preview_reviews_before_commit(screen):
    page = screen("import")
    body = page.locator("#preview-body")
    body.get_by_role("button", name="Review rows").click()
    for text in ["Ready", "Duplicate", "Needs a currency", "Fee"]:
        expect(body).to_contain_text(text)
    body.get_by_role("button", name="Review commit").click()
    dialog = page.locator("#review-dialog")
    expect(dialog).to_contain_text("Total")
    expect(dialog).to_contain_text("AUD")
    dialog.get_by_role("button", name="Commit in preview").click()
    expect(body).to_contain_text("Preview only")
    expect(body).not_to_contain_text("Imported successfully")
    body.get_by_role("button", name="Undo commit").click()
    expect(body.get_by_role("button", name="Review commit")).to_be_visible()


def test_cash_preview_discrepancies_and_reversal(screen):
    page = screen("cash")
    body = page.locator("#preview-body")
    for text in ["Matched", "Missing", "Mismatch", "Unexpected", "AUD", "USD"]:
        expect(body).to_contain_text(text)
    balance = page.locator("[data-balance='Broker AUD']")
    before = balance.inner_text()
    body.get_by_role("button", name=re.compile("^Reverse")).first.click()
    dialog = page.locator("#review-dialog")
    expect(dialog).to_contain_text("cannot be undone")
    dialog.get_by_role("button", name="Reverse in preview").click()
    expect(balance).not_to_have_text(before)
    expect(page.locator("#toast-stack")).to_contain_text("Preview only")
    expect(page.get_by_role("button", name="Undo", exact=True)).to_have_count(0)


def test_broker_csv_preview_lists_skips_changes_and_row_errors(screen):
    page = screen("import")
    body = page.locator("#preview-body")
    body.get_by_label("Sample source").select_option("broker")
    for text in ["Skipped", "US to NASDAQ", "Two-digit year", "Missing fee", "Ambiguous", "Split", "has not been imported"]:
        expect(body).to_contain_text(text)
    expect(body.get_by_role("button", name="Review commit")).to_have_count(0)
    assert_no_page_overflow(page)
    shot(page, f"align-{page.size_name}-preview-broker")


def test_workbook_preview_reconciles_before_commit(screen):
    page = screen("import")
    body = page.locator("#preview-body")
    body.get_by_role("button", name="Review rows").click()
    for text in ["New", "Duplicate", "Skipped", "Workbook total check"]:
        expect(body).to_contain_text(text)


def test_performance_preview_shows_annualised_return_and_warnings(screen):
    page = screen("performance")
    body = page.locator("#preview-body")
    for text in ["Annualised return", "First in, first out", "Warning", "SYND.ASX"]:
        expect(body).to_contain_text(text)


def test_portfolio_preview_create_and_select(screen):
    page = screen("portfolios")
    body = page.locator("#preview-body")
    body.get_by_role("button", name="Create portfolio").click()
    expect(body).to_contain_text("Owner name is required")
    body.get_by_label("Owner").fill("Example Family Trust")
    body.get_by_role("button", name="Create portfolio").click()
    expect(body).to_contain_text("Example Family Trust")
    body.get_by_role("button", name="View Example Family Trust").click()
    expect(page.locator("#context")).to_contain_text("Example Family Trust")
    go(page, "holdings")
    expect(page.locator("#context")).not_to_contain_text("Example Family Trust")


@pytest.mark.parametrize("route", ["performance", "cash", "review"])
def test_very_long_amounts_stay_on_screen(screen, route):
    page = screen(route)
    page.get_by_label("Preview state").select_option("long")
    long = page.locator("#preview-body").get_by_text("123,456,789,012.34").first
    expect(long).to_be_visible()
    box = long.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"]
    assert_no_page_overflow(page)
    shot(page, f"align-{page.size_name}-long-{route}")


CONTRAST = """() => {
  const rgb = (value) => {
    const probe = document.createElement("span");
    probe.style.color = value;
    document.body.append(probe);
    const parts = getComputedStyle(probe).color.match(/[\\d.]+/g).map(Number);
    probe.remove();
    return parts;
  };
  const lum = (value) => {
    const [r, g, b] = rgb(value).map((c) => {
      c /= 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name);
  const ratio = (a, b) => {
    const [hi, lo] = [lum(token(a)), lum(token(b))].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  const pairs = [];
  for (const ink of ["--ink", "--muted", "--faint"])
    for (const paper of ["--canvas", "--rail", "--rail-active"]) pairs.push([ink, paper]);
  pairs.push(["--accent", "--canvas"], ["--accent-strong", "--accent-soft"],
             ["--warn", "--warn-soft"], ["--danger", "--danger-soft"], ["--danger", "--canvas"]);
  return pairs.filter(([a, b]) => ratio(a, b) < 4.5).map(([a, b]) => `${a} on ${b}: ${ratio(a, b).toFixed(2)}`);
}"""


def test_text_colours_meet_contrast(make_page):  # noqa: F811
    page = make_page("#/holdings")
    assert page.evaluate(CONTRAST) == []


def test_demo_file_is_synthetic():
    assert "synthetic" in DEMO.name


def test_missing_exchange_rate_needs_a_rate_before_confirming(screen):
    page = screen("review")
    entry = page.locator("#preview-body [data-entry]").filter(has_text="Missing exchange rate")
    confirm = entry.get_by_role("button", name=re.compile("^Confirm"))
    expect(entry).to_contain_text("USD")
    expect(confirm).to_be_disabled()
    entry.get_by_role("button", name=re.compile("^Correct")).click()
    dialog = page.locator("#review-dialog")
    dialog.get_by_label("Exchange rate").fill("0")
    dialog.get_by_role("button", name="Apply correction in preview").click()
    expect(dialog).to_contain_text("positive rate")
    dialog.get_by_label("Exchange rate").fill("0.65")
    dialog.get_by_role("button", name="Apply correction in preview").click()
    expect(entry).to_contain_text("rate 0.65")
    expect(confirm).to_be_enabled()
