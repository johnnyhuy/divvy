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
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                expect(page.locator("#demo-status")).to_contain_text("Offline demo ready")
                page.wait_for_function("navigator.serviceWorker.controller !== null")
                paths = page.evaluate("""async () => {
                    const cache = await caches.open((await caches.keys())[0]);
                    return (await cache.keys()).map(r => new URL(r.url).pathname);
                }""")
                assert [path for path in paths if path.startswith("/api/")] == ["/api/demo"]
                for prefix in ("", "offline-"):
                    if prefix:
                        page.context.set_offline(True)
                        assert page.reload().from_service_worker
                    page.get_by_role("button", name="Load synthetic demo").click()
                    for view, selector, content in [
                        ("holdings", "#holdings-rows", "SYNA"),
                        ("cgt", "#cgt-disposal-rows", "SYNC"),
                        ("historical", "#historical-rows", "SYNA"),
                        ("eofy", "#label-18h", "$258.31"),
                    ]:
                        page.locator(f'[data-view="{view}"]').click()
                        target = page.locator(selector)
                        expect(target).to_be_visible()
                        expect(target).to_contain_text(content)
                        if output:
                            page.screenshot(path=Path(output) / f"{prefix}{view}.png", full_page=True)
                    expect(page.locator("#label-18a")).to_have_text("$131.31")
                    expect(page.locator("#label-18v")).to_have_text("$0.00")
                expect(page.locator("#status")).to_contain_text("Offline synthetic demo")
                assert not errors, errors
            finally:
                server.shutdown()
                thread.join()
