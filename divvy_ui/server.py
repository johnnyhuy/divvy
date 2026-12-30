"""Localhost-only HTTP server for the divvy UI.

Binds to 127.0.0.1. Imported CSVs are processed in memory / a temporary
file and are never written into the repository or sent off this machine.
Price lookups are off unless a request asks for them, and send only tickers
and currency pairs (see ``divvy_ui.prices``).
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from cgt import AmountError, TradeError, money
from divvy_ui.csv_import import (
    MAX_CSV_BYTES,
    CsvImportError,
    load_trades_from_csv_text,
)
from divvy_ui.prices import PriceError, PriceService
from divvy_ui.report import build_report

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEMO_CSV = ROOT / "samples" / "demo-trades.synthetic.csv"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_PRICE_HOLDINGS = 500
ALLOWED_STATIC = {
    "/": "index.html",
    "/index.html": "index.html",
    "/static/app.js": "app.js",
    "/static/styles.css": "styles.css",
}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


class UiRequestError(Exception):
    def __init__(self, status, message, errors=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.errors = errors or []


def _parse_fy(raw, default=2026):
    if raw is None or raw == "":
        return default
    try:
        fy = int(raw)
    except (TypeError, ValueError) as exc:
        raise UiRequestError(400, "fy must be an integer year ending 30 June") from exc
    if fy < 1986 or fy > 2100:
        raise UiRequestError(400, "fy is outside the supported range")
    return fy


def _parse_decimal_field(raw, name, default):
    if raw is None or raw == "":
        return default
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise UiRequestError(400, f"{name} must be a number") from exc


def _price_holdings(raw):
    if not isinstance(raw, list) or len(raw) > MAX_PRICE_HOLDINGS:
        raise UiRequestError(
            400, f"holdings must be a list of up to {MAX_PRICE_HOLDINGS} entries"
        )
    holdings = []
    for item in raw:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) and item[key].strip()
            for key in ("code", "market", "qty")
        ):
            raise UiRequestError(400, "each holding needs code, market and qty text")
        qty = _parse_decimal_field(item["qty"], "qty", Decimal(0))
        if not qty.is_finite() or not 0 <= qty <= Decimal("1e15"):
            raise UiRequestError(400, "qty is outside the supported range")
        holdings.append(
            {"code": item["code"].strip(), "market": item["market"].strip(), "qty": str(qty)}
        )
    return holdings


def report_from_csv_text(csv_text, fy=2026, prior_losses=Decimal(0), discount=Decimal("0.5")):
    trades = load_trades_from_csv_text(csv_text)
    return build_report(trades, fy, prior_losses, discount)


def demo_csv_text():
    if not DEMO_CSV.is_file():
        raise UiRequestError(500, "Synthetic demo CSV is missing from samples/")
    return DEMO_CSV.read_text(encoding="utf-8")


class LocalUiHandler(BaseHTTPRequestHandler):
    server_version = "PortfolioTaxLocalUI/1.0"

    def log_message(self, format, *args):
        sys.stderr.write(f"{self.address_string()} - {format % args}\n")

    def _send(self, status, body, content_type, extra_headers=None):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'",
        )
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, status, payload):
        self._send(status, json.dumps(payload), CONTENT_TYPES[".json"])

    def _read_json(self):
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError as exc:
            raise UiRequestError(400, "Invalid Content-Length") from exc
        if length < 0 or length > MAX_CSV_BYTES + 4096:
            raise UiRequestError(413, "Request body is too large for a local CSV import")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            raise UiRequestError(400, "Request body is empty")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UiRequestError(400, "Request body must be JSON") from exc
        if not isinstance(data, dict):
            raise UiRequestError(400, "JSON body must be an object")
        return data

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in ALLOWED_STATIC:
                filename = ALLOWED_STATIC[path]
                file_path = STATIC_DIR / filename
                if not file_path.is_file():
                    raise UiRequestError(404, "Static file not found")
                suffix = file_path.suffix
                self._send(200, file_path.read_bytes(), CONTENT_TYPES[suffix])
                return
            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "bind": "localhost-only",
                        "privacy": "CSV imports stay on this machine",
                    },
                )
                return
            if path == "/api/demo.csv":
                self._send(
                    200,
                    demo_csv_text(),
                    CONTENT_TYPES[".csv"],
                    extra_headers={
                        "Content-Disposition": "attachment; filename=demo-trades.synthetic.csv"
                    },
                )
                return
            if path == "/api/demo":
                report = report_from_csv_text(demo_csv_text())
                report["source"] = {
                    "kind": "synthetic-demo",
                    "label": "SYNTHETIC DEMO DATA — not real trades",
                    "file": "samples/demo-trades.synthetic.csv",
                }
                self._send_json(200, report)
                return
            raise UiRequestError(404, "Not found")
        except UiRequestError as exc:
            self._send_json(exc.status, {"ok": False, "error": exc.message, "errors": exc.errors})
        except CsvImportError as exc:
            self._send_json(400, {"ok": False, "error": exc.message, "errors": exc.errors})
        except (AmountError, TradeError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc), "errors": []})
        except Exception as exc:  # noqa: BLE001 - local server must return JSON, not crash
            self._send_json(500, {"ok": False, "error": f"Local server error: {exc}", "errors": []})

    def _require_same_origin_json(self):
        """Refuse posts another website could make the browser send.

        A cross-site JSON content type needs a preflight this server never
        grants; the Host check stops DNS rebinding.
        """
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            raise UiRequestError(403, "Requests must be addressed to localhost")
        if self.headers.get_content_type() != "application/json":
            raise UiRequestError(415, "Content-Type must be application/json")

    def _post_prices(self, path):
        self._require_same_origin_json()
        data = self._read_json()
        service = self.server.price_service
        if path == "/api/prices":
            result = service.value(
                _price_holdings(data.get("holdings")),
                online=data.get("online") is True,
            )
            for row in result["rows"]:
                value = row["value_aud"]
                row["value_aud_display"] = (
                    None if value is None else money(Decimal(value))
                )
            result["total_aud_display"] = money(Decimal(result["total_aud"]))
            self._send_json(200, {"ok": True, **result})
            return
        if data.get("kind") == "price":
            service.set_price(
                data.get("market"), data.get("code"),
                data.get("price"), data.get("currency") or "AUD",
            )
        elif data.get("kind") == "fx":
            service.set_fx(data.get("currency"), data.get("rate"))
        else:
            raise UiRequestError(400, "kind must be 'price' or 'fx'")
        self._send_json(200, {"ok": True})

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path in ("/api/prices", "/api/prices/override"):
                self._post_prices(parsed.path)
                return
            if parsed.path != "/api/report":
                raise UiRequestError(404, "Not found")
            data = self._read_json()
            csv_text = data.get("csv")
            if not isinstance(csv_text, str):
                raise UiRequestError(400, "JSON field 'csv' must be the CSV text")
            fy = _parse_fy(data.get("fy"))
            prior_losses = _parse_decimal_field(data.get("prior_losses"), "prior_losses", Decimal(0))
            discount = _parse_decimal_field(data.get("discount"), "discount", Decimal("0.5"))
            if discount < 0 or discount > 1:
                raise UiRequestError(400, "discount must be between 0 and 1")
            report = report_from_csv_text(csv_text, fy, prior_losses, discount)
            report["source"] = {
                "kind": "local-csv",
                "label": "Imported locally in this browser session",
            }
            self._send_json(200, report)
        except UiRequestError as exc:
            self._send_json(exc.status, {"ok": False, "error": exc.message, "errors": exc.errors})
        except CsvImportError as exc:
            self._send_json(400, {"ok": False, "error": exc.message, "errors": exc.errors})
        except (AmountError, TradeError, PriceError) as exc:
            self._send_json(400, {"ok": False, "error": str(exc), "errors": []})
        except Exception as exc:  # noqa: BLE001 - local server must return JSON, not crash
            self._send_json(500, {"ok": False, "error": f"Local server error: {exc}", "errors": []})


def make_server(host=DEFAULT_HOST, port=DEFAULT_PORT, price_service=None):
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("The UI server binds to localhost only")
    server = ThreadingHTTPServer((host, port), LocalUiHandler)
    server.price_service = price_service or PriceService()
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Start the local divvy UI")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost"):
        parser.error("refusing to bind outside localhost; use 127.0.0.1")
    httpd = make_server(args.host, args.port)
    print(f"Local UI: http://{args.host}:{args.port}/")
    print("CSV imports stay on this machine. Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
