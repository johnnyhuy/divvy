"""Exercise the bundled synthetic demo in a fresh Chromium context."""

import os
from pathlib import Path
from threading import Thread

import pytest

from divvy_ui.server import demo_csv_text, make_server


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
                page.goto(f"http://127.0.0.1:{server.server_port}/")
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

                page.locator('[data-view="portfolio"]').click()
                expect(page.locator("#portfolio-figures")).to_contain_text("$36,980.00")
                expect(page.locator("#sold-table")).to_contain_text("Partially sold")
                for dimension, content in [
                    ("market", "NASDAQ"),
                    ("sector", "Digital assets"),
                    ("country", "Unclassified"),
                    ("group", "Growth"),
                ]:
                    for table in ("allocation", "contribution"):
                        page.locator(f"#{table}-dimension").select_option(dimension)
                        expect(page.locator(f"#{table}-table")).to_contain_text(content)
                if output:
                    page.screenshot(path=Path(output) / "portfolio.png", full_page=True)

                # Demo prices are dropped when the user loads their own trades.
                page.locator("#csv-file").set_input_files(
                    files=[{
                        "name": "synthetic.csv",
                        "mimeType": "text/csv",
                        "buffer": demo_csv_text().encode(),
                    }]
                )
                expect(page.locator("#portfolio-notes")).to_contain_text("No price for")

                # The user's own details survive choosing a trades file.
                page.get_by_role("button", name="Load synthetic demo").click()
                # Wait for the demo to finish, or it can overwrite the upload.
                expect(page.locator("#value-table")).to_contain_text("$900.00")
                for selector, text in [
                    ("#details-file", "market,code,price_aud\nASX,SYNA,20\n"),
                    ("#csv-file", demo_csv_text()),
                ]:
                    with page.expect_response("**/api/report"):
                        page.locator(selector).set_input_files(
                            files=[{
                                "name": "synthetic.csv",
                                "mimeType": "text/csv",
                                "buffer": text.encode(),
                            }]
                        )
                expect(page.locator("#value-table")).to_contain_text("$1,200.00")
                assert not errors, errors
            finally:
                server.shutdown()
                thread.join()
