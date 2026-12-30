import json
import sys
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from divvy_ui.server import make_server

HEADER = "code,market,name,date,type,qty,price,currency,brokerage,brokerage_currency,fx_rate\n"


class LocalServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def _get(self, path):
        with urlopen(self.base + path, timeout=5) as response:
            return response.status, response.headers, response.read()

    def _post_report(self, payload):
        request = Request(
            self.base + "/api/report",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_installable_shell(self):
        _, headers, body = self._get("/manifest.webmanifest")
        self.assertEqual(headers.get_content_type(), "application/manifest+json")
        manifest = json.loads(body)
        self.assertEqual(manifest["start_url"], "/")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual({i["sizes"] for i in manifest["icons"]}, {"192x192", "512x512"})
        for icon in manifest["icons"]:
            _, headers, data = self._get(icon["src"])
            self.assertEqual(headers.get_content_type(), "image/png")
            self.assertEqual(int.from_bytes(data[16:20], "big"), int(icon["sizes"].split("x")[0]))
        self.assertEqual(self._get("/sw.js")[1].get_content_type(), "application/javascript")

    def test_server_refuses_non_localhost_bind(self):
        with self.assertRaises(ValueError):
            make_server("0.0.0.0", 0)

    def test_index_and_static_assets_are_served(self):
        status, headers, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type"))
        self.assertIn(b">divvy</span>", body)
        self.assertIn(b"local server", body)
        status, _, js = self._get("/static/js/reports.js")
        self.assertEqual(status, 200)
        self.assertIn(b"/api/report", js)
        status, _, css = self._get("/static/styles.css")
        self.assertEqual(status, 200)
        self.assertIn(b"--accent", css)

    def test_health_declares_localhost_privacy(self):
        status, _, body = self._get("/api/health")
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["bind"], "localhost-only")

    def test_demo_endpoint_returns_synthetic_report(self):
        status, _, body = self._get("/api/demo")
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(status, 200)
        self.assertEqual(payload["source"]["kind"], "synthetic-demo")
        self.assertIn("SYNTHETIC", payload["source"]["label"])
        self.assertGreater(payload["trade_count"], 0)
        self.assertIn("label_18a", payload["eofy"])
        self.assertIn("label_18h", payload["eofy"])
        self.assertIn("label_18v", payload["eofy"])

    def test_invalid_csv_rows_are_reported(self):
        status, payload = self._post_report(
            {
                "csv": HEADER + "SYNA,ASX,SYNTHETIC,not-a-date,Buy,1,10,AUD,0,AUD,1\n",
                "fy": 2026,
            }
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["errors"])
        self.assertEqual(payload["errors"][0]["line"], 2)
        self.assertEqual(payload["errors"][0]["field"], "date")

    def test_valid_local_csv_returns_holdings_and_eofy(self):
        csv_text = (
            HEADER
            + "SYNA,ASX,SYNTHETIC Demo Aussie Fund,2024-03-01,Buy,10,10,AUD,0,AUD,1\n"
            + "SYNA,ASX,SYNTHETIC Demo Aussie Fund,2025-10-01,Sell,-4,12,AUD,0,AUD,1\n"
        )
        status, payload = self._post_report({"csv": csv_text, "fy": 2026})
        self.assertEqual(status, 200)
        self.assertEqual(payload["source"]["kind"], "local-csv")
        self.assertEqual(payload["holding_count"], 1)
        self.assertEqual(payload["holdings"][0]["qty"], "6")
        self.assertGreater(payload["eofy"]["disposal_count"], 0)
        historical = payload["historical_cost"]
        self.assertEqual(historical["rows"][0]["opening_cost_aud"], "100")
        self.assertEqual(historical["rows"][0]["closing_cost_aud"], "60")
        self.assertIn("opening_as_of", historical["csv"])

    def test_oversell_csv_returns_clear_error(self):
        csv_text = (
            HEADER
            + "SYNA,ASX,SYNTHETIC Demo Aussie Fund,2024-03-01,Buy,1,10,AUD,0,AUD,1\n"
            + "SYNA,ASX,SYNTHETIC Demo Aussie Fund,2025-10-01,Sell,-2,12,AUD,0,AUD,1\n"
        )
        status, payload = self._post_report({"csv": csv_text, "fy": 2026})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("Oversell SYNA", payload["error"])
        self.assertIn("sold 2", payload["error"])
        self.assertIn("held 1", payload["error"])

    def test_optional_inputs_stay_separate_from_realised_tax(self):
        data = {
            "csv": HEADER + "SYN,ASX,Synthetic,2024-03-01,Buy,10,10,AUD,0,AUD,1\n",
            "analysis": {
                "holdings": {"SYN": ["60", "USD"]},
                "fx": {"USD": "0.60"},
                "register": [{"code": "SYN", "kind": "dividend",
                              "pay_date": "2026-01-01", "unfranked": "12.345"}],
            },
        }
        status, result = self._post_report(data)
        self.assertEqual(status, 200)
        analysis = result["analysis"]
        self.assertFalse(analysis["demo"])
        self.assertEqual(analysis["currencies"][0]["aud"], "$100.00")
        self.assertEqual(analysis["taxable"]["taxable_income"], "$12.35")
        self.assertIn("Supply", analysis["sale"]["message"])
        data["details_csv"] = "market,code,price_aud\nASX,SYN,15\n"
        status, priced = self._post_report(data)
        self.assertEqual(status, 200)
        self.assertEqual(priced["analysis"]["sale"]["net"], "$25.00")
        self.assertEqual(priced["eofy"], result["eofy"])

    def test_unknown_path_is_404(self):
        with self.assertRaises(HTTPError) as ctx:
            urlopen(self.base + "/api/upload-to-cloud", timeout=5)
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
