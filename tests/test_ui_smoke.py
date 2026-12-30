"""Exercise the bundled synthetic demo in a fresh Chromium context."""

import os
from pathlib import Path
from threading import Thread

import pytest
from test_prices import Provider

from divvy_ui import prices
from divvy_ui.server import make_server


def synthetic_feed():
    provider = Provider()
    provider.yahoo = {
        "SYNA.AX": ("14.50", "AUD"),
        "SYNB.AX": ("19.00", "AUD"),
        "SYNC": ("80.00", "USD"),
        "AUDUSD=X": ("0.65", "USD"),
    }
    provider.gecko = {"synd": "90000"}
    return provider


def check_prices(page, expect, provider, output):
    page.locator('[data-view="holdings"]').click()
    update = page.get_by_role("button", name="Update prices")
    total = page.locator("#prices-total")

    update.click()
    expect(total).to_contain_text("Partial total")
    assert provider.requests == [], "lookups must be off by default"

    page.get_by_label("Allow online price lookups").check()
    update.click()
    expect(total).to_have_text("Total: $47,178.46")
    expect(page.locator("#prices-rows")).to_contain_text("0.65")

    page.locator("#override-holding").select_option("ASX:SYNB")
    page.locator("#override-price").fill("25")
    page.get_by_role("button", name="Save price").click()
    expect(total).to_have_text("Total: $47,358.46")
    expect(page.locator("#prices-rows")).to_contain_text("manual")
    if output:
        page.screenshot(path=Path(output) / "prices.png", full_page=True)

    page.locator("#override-price").fill("")
    page.get_by_role("button", name="Save price").click()
    expect(total).to_have_text("Total: $47,178.46")


def test_synthetic_demo(tmp_path, monkeypatch):
    provider = synthetic_feed()
    monkeypatch.setattr(prices, "_OPENER", provider)
    service = prices.PriceService(tmp_path / "prices.json", tmp_path / "manual.json")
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

        with browser, make_server("127.0.0.1", 0, price_service=service) as server:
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
                check_prices(page, expect, provider, output)
                assert not errors, errors
            finally:
                server.shutdown()
                thread.join()
