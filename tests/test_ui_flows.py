"""Financial flows: context, drill-down, states, contrast and layout.

Synthetic data only, desktop and mobile Chromium.
"""

import pytest
from test_ui_tasks import DEMO, base_url, browser, expect, make_page, shot  # noqa: F401  (shared helpers)  # noqa: F401  (fixtures)

SIZES = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "mobile": {"viewport": {"width": 390, "height": 844}, "has_touch": True},
}
REAL = ["holdings", "cgt", "historical", "eofy"]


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
