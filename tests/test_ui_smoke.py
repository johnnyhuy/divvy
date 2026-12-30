"""Exercise the bundled synthetic demo in a fresh Chromium context."""

import os
from pathlib import Path
from threading import Thread

import pytest

from divvy_ui.server import make_server


def test_synthetic_demo():
    required = os.getenv("DIVVY_UI_SMOKE") == "1"
    output = os.getenv("DIVVY_UI_SMOKE_DIR")
    try:
        from playwright.sync_api import Error, expect, sync_playwright
    except ImportError:
        if required:
            raise
        pytest.skip("Install Playwright to run the UI smoke test")

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except (Error, OSError) as exc:
            if required:
                raise
            pytest.skip(f"Chromium unavailable: {exc}")

        with browser, make_server("127.0.0.1", 0) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                page.goto(f"http://127.0.0.1:{server.server_port}/#/holdings")
                page.get_by_role("button", name="Load synthetic demo").click()
                for view, selector, content in [
                    ("holdings", "#holdings-rows", "SYNA"),
                    ("cgt", "#cgt-disposal-rows", "SYNC"),
                    ("eofy", "#label-18h", "$258.31"),
                ]:
                    page.locator(f'[data-view="{view}"]').click()
                    target = page.locator(selector)
                    expect(target).to_be_visible()
                    expect(target).to_contain_text(content)
                    if output:
                        page.screenshot(path=Path(output) / f"{view}.png", full_page=True)
                page.goto(f"http://127.0.0.1:{server.server_port}/#/holdings")
                page.get_by_label("Inspect holding").select_option("SYNA.ASX")
                expect(page.locator("#overview")).to_contain_text("294.00")
                page.get_by_label("Group by", exact=True).select_option("sector")
                expect(page.locator(".weights")).to_contain_text("Financials")
                page.locator('[data-view="explore"]').click()
                for name, expected in [
                    ("Performance comparison", "SYN_ASX200"),
                    ("Multi-currency", "$600.00"),
                    ("Taxable income", "$131.15"),
                    ("Unrealised CGT", "$427.85"),
                    ("Contribution", "146.00"), ("Sold holdings", "Partially sold"),
                    ("Allocation", "2.91"), ("Unrealised gains", "294.00"),
                    ("Period returns", "23.46%"), ("Currency gains", "Jan-Jun 2026"),
                    ("Drawdown", "-8.00%"), ("Fund exposure", "SYNX"),
                    ("Income payments", "45.00"), ("Future income", "27.00"),
                    ("Calendar", "Meeting"), ("Reconciliation", "SYNA"),
                ]:
                    page.locator("#breakdown").get_by_role("button", name=name, exact=True).click()
                    expect(page.locator("#breakdown [aria-live]")).to_contain_text(expected)
                page.locator("#breakdown").get_by_role("button", name="Sold holdings").click()
                page.get_by_label("Closed positions only").check()
                expect(page.locator("#breakdown")).to_contain_text("No matching rows")
                for route in ("holdings", "performance", "transactions", "historical", "eofy", "cgt"):
                    page.locator(f'.report-links a[href="#/{route}"]').click()
                    target = "#workspace-view" if route == "performance" else "#view-" + route
                    expect(page.locator(target)).to_be_visible()
                    if route != "cgt":
                        page.locator('[data-view="explore"]').click()
                for extension, expected in (("pdf", b"%PDF"), ("csv", b"131.31")):
                    with page.expect_download() as download:
                        page.locator(f'[data-export="{extension}"]').click()
                    assert expected in download.value.path().read_bytes()
                page.locator('[data-view="transactions"]').click()
                page.get_by_label("Sort transactions").select_option("Oldest first")
                expect(page.locator("#view-transactions .ledger > div").first).to_contain_text("2024-03-01")
                page.locator("#view-transactions select").first.select_option("FY2026")
                expect(page.locator("#view-transactions")).not_to_contain_text("2024-03-01")
                assert not errors, errors
                page.evaluate("navigator.serviceWorker.ready.then(() => true)")
                page.context.set_offline(True)
                assert page.reload().from_service_worker
                page.get_by_role("button", name="Load synthetic demo").click()
                expect(page.locator("#view-transactions")).to_contain_text("SYNA")
                paths = page.evaluate("""async () => {
                    const cache = await caches.open((await caches.keys())[0]);
                    return (await cache.keys()).map(r => new URL(r.url).pathname);
                }""")
                assert [path for path in paths if path.startswith("/api/")] == ["/api/demo"]
                expect(page.locator("#status")).to_contain_text("Offline synthetic demo")
                for view, selector, content in [
                    ("holdings", "#holdings-rows", "SYNA"),
                    ("cgt", "#cgt-disposal-rows", "SYNC"),
                    ("historical", "#historical-rows", "SYNA"),
                    ("eofy", "#label-18h", "$258.31"),
                ]:
                    page.locator(f'[data-view="{view}"]').click()
                    expect(page.locator(selector)).to_contain_text(content)
                    if output:
                        page.screenshot(path=Path(output) / f"offline-{view}.png", full_page=True)
                expect(page.locator("#label-18a")).to_have_text("$131.31")
                expect(page.locator("#label-18v")).to_have_text("$0.00")
            finally:
                server.shutdown()
                thread.join()
