"""Localhost-only HTTP server for the divvy UI.

Binds to 127.0.0.1. Imported CSVs are processed in memory / a temporary
file and are never written into the repository or sent off this machine.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import tempfile
import threading
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import cgt_export
from cgt import DEFAULT_METHOD, AmountError, TradeError, fy_summary, money, run
from divvy_ui import ai, portfolio_routes, workflows
from divvy_ui.analysis_inputs import analyse, hypothetical_sale
from divvy_ui.csv_import import (
    MAX_CSV_BYTES,
    CsvImportError,
    load_trades_from_csv_text,
)
from divvy_ui.portfolio import load_holding_details
from divvy_ui.portfolios import PortfolioStore
from divvy_ui.prices import PriceError, PriceService
from divvy_ui.report import build_report

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEMO_CSV = ROOT / "samples" / "demo-trades.synthetic.csv"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
LOCAL_HOSTS = ("127.0.0.1", "localhost")
TRUTHY_VALUES = {"1", "true", "yes", "on"}
ALLOWED_STATIC = {
    **{f"/{name}": name for name in ("manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png")},
    "/": "index.html",
    "/index.html": "index.html",
    "/static/app.js": "app.js",
    "/static/styles.css": "styles.css",
    "/static/components.css": "components.css",
    **{
        f"/static/js/{name}.js": f"js/{name}.js"
        for name in (
            "analysis",
            "ai",
            "dom",
            "cash",
            "import",
            "performance",
            "portfolios",
            "reviewqueue",
            "ui",
            "workspace",
            "editor",
            "layers",
            "palette",
            "quickadd",
            "reminders",
            "reports",
            "settings",
            "shortcuts",
            "store",
            "tasks",
        )
    },
}
CONTENT_TYPES = {
    ".webmanifest": "application/manifest+json",
    ".png": "image/png",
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


DEMO_DETAILS = (
    "market,code,sector,country,group,price_aud\n"
    "ASX,SYNA,Diversified,Australia,Core,15\n"
    "ASX,SYNB,Financials,Australia,Income,16\n"
    "NASDAQ,SYNC,Technology,United States,Growth,100\n"
    "CRYPTO,SYND,Digital assets,,Growth,70000\n"
)
MAX_PRICE_HOLDINGS = 500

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


def report_from_csv_text(
    csv_text,
    fy=2026,
    prior_losses=Decimal(0),
    discount=Decimal("0.5"),
    details_text=None,
    analysis=None,
):
    trades = load_trades_from_csv_text(csv_text)
    details = None if details_text is None else load_holding_details(details_text)
    report = build_report(trades, fy, prior_losses, discount, details)
    try:
        report["analysis"] = analyse(
            trades, fy, {} if analysis is None else analysis,
            demo=analysis is None and details_text == DEMO_DETAILS and fy == 2026
            and csv_text == demo_csv_text(),
        )
        report["analysis"]["sale"] = hypothetical_sale(trades, fy, details, prior_losses, discount)
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError, IndexError) as exc:
        raise UiRequestError(400, f"Check analysis inputs: {exc}") from exc
    return report


def demo_csv_text():
    for candidate in (DEMO_CSV, Path.cwd() / "samples" / "demo-trades.synthetic.csv"):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    raise UiRequestError(500, "Synthetic demo CSV is missing from samples/")


def _env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in TRUTHY_VALUES


def _private_database(path):
    """Saved portfolios hold financial data: owner access only, never through a symlink."""
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, 0o600)
    finally:
        os.close(descriptor)
    return PortfolioStore(path)


def _check_data_dir(data_dir):
    path = Path(data_dir)
    if not path.is_dir():
        return False
    try:
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError:
        return False
    return True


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

    def _require_same_origin(self):
        """Stop other web pages from driving the local model through this server."""
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip()
        if (
            host not in allowed
            or (origin is not None and origin != f"http://{host}")
            or content_type != "application/json"
        ):
            raise UiRequestError(403, "This request must come from the local divvy page")

    def _handle_ai(self, path):
        self._require_same_origin()
        data = self._read_json()
        try:
            if path == "/api/ai/status":
                result = ai.status(data.get("provider"), data.get("port"))
            else:
                result = ai.assist(data)
        except ai.AiError as exc:
            raise UiRequestError(exc.status, exc.message) from exc
        self._send_json(200, result)

    def _handle_portfolios(self):
        self._require_same_origin()
        try:
            result = portfolio_routes.handle(self.server.portfolios, self._read_json())
        except portfolio_routes.PortfolioError as exc:
            raise UiRequestError(exc.status, exc.message) from exc
        except CsvImportError:
            raise
        except ValueError as exc:
            raise UiRequestError(400, str(exc)) from exc
        self._send_json(200, result)

    def _handle_workspace(self):
        self._require_same_origin()
        data = self._read_json(workflows.MAX_BODY_BYTES)
        try:
            result = workflows.handle(self.server.portfolios, data)
        except workflows.WorkflowError as exc:
            raise UiRequestError(exc.status, exc.message, exc.errors) from exc
        self._send_json(200, result)

    def _read_json(self, limit=MAX_CSV_BYTES + 4096):
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError as exc:
            raise UiRequestError(400, "Invalid Content-Length") from exc
        if length < 0 or length > limit:
            raise UiRequestError(413, "Request body is too large for a local import")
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
                bind_host = getattr(self.server, "bind_host", DEFAULT_HOST)
                bind_label = "localhost-only" if bind_host in LOCAL_HOSTS else "non-local"
                payload = {
                    "ok": True,
                    "bind": bind_label,
                    "privacy": "CSV imports stay on this machine",
                }
                data_dir = getattr(self.server, "data_dir", None)
                if data_dir is not None:
                    ready = _check_data_dir(data_dir)
                    payload["data_dir_ready"] = ready
                    if not ready:
                        payload["ok"] = False
                        payload["error"] = "Configured data directory is not writable"
                        self._send_json(503, payload)
                        return
                self._send_json(200, payload)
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
                report = report_from_csv_text(demo_csv_text(), details_text=DEMO_DETAILS)
                # Keep the closed v1 response separate from UI-specific details.
                report["core"] = {
                    "version": 1,
                    "fy": report["fy"],
                    "warnings": report["warnings"],
                    "eofy": {
                        key: report["eofy"][key]
                        for key in ("label_18h", "label_18a", "label_18v")
                    },
                }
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
        except (AmountError, TradeError, PriceError) as exc:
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
                return self._post_prices(parsed.path)
            if parsed.path in ("/api/ai/status", "/api/ai/assist"):
                self._handle_ai(parsed.path)
                return
            if parsed.path == "/api/portfolios":
                self._handle_portfolios()
                return
            if parsed.path == "/api/workspace":
                self._handle_workspace()
                return
            exporting = parsed.path in ("/api/export.csv", "/api/export.pdf")
            if exporting:
                self._require_same_origin()
            elif parsed.path != "/api/report":
                raise UiRequestError(404, "Not found")
            data = self._read_json(limit=2 * MAX_CSV_BYTES + 4096)
            csv_text = data.get("csv")
            if not isinstance(csv_text, str):
                raise UiRequestError(400, "JSON field 'csv' must be the CSV text")
            fy = _parse_fy(data.get("fy"))
            prior_losses = _parse_decimal_field(data.get("prior_losses"), "prior_losses", Decimal(0))
            discount = _parse_decimal_field(data.get("discount"), "discount", Decimal("0.5"))
            if discount < 0 or discount > 1:
                raise UiRequestError(400, "discount must be between 0 and 1")
            if exporting:
                sales, _, warnings = run(load_trades_from_csv_text(csv_text))
                if warnings:
                    raise UiRequestError(400, "; ".join(warnings))
                summary = fy_summary(sales, fy, prior_losses, discount)
                pdf = parsed.path.endswith(".pdf")
                writer = cgt_export.write_pdf if pdf else cgt_export.write_csv
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / ("report.pdf" if pdf else "report.csv")
                    writer(path, f"Realised CGT / FY{fy}", summary,
                           cgt_export.rows(summary, DEFAULT_METHOD))
                    self._send(200, path.read_bytes(), "application/pdf" if pdf else "text/csv")
                return
            report = report_from_csv_text(csv_text, fy, prior_losses, discount,
                DEMO_DETAILS if data.get("demo_details") is True and csv_text == demo_csv_text()
                else data.get("details_csv"), data.get("analysis"))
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


class LocalUiServer(ThreadingHTTPServer):
    # Chromium opens parallel connections for the module graph and PWA install.
    request_queue_size = 64


def make_server(
    host=DEFAULT_HOST,
    port=DEFAULT_PORT,
    *,
    allow_non_local=False,
    data_dir=None,
    portfolio_db=None,
    price_service=None,
):
    if not allow_non_local and host not in LOCAL_HOSTS:
        raise ValueError("The UI server binds to localhost only")
    portfolios = _private_database(Path(portfolio_db)) if portfolio_db else None
    httpd = LocalUiServer((host, port), LocalUiHandler)
    httpd.price_service = price_service or PriceService()
    httpd.bind_host = host
    httpd.data_dir = Path(data_dir) if data_dir else None
    httpd.portfolios = portfolios
    return httpd


def parse_args(argv=None):
    default_host = os.environ.get("DIVVY_HOST", DEFAULT_HOST)
    default_port_raw = os.environ.get("DIVVY_PORT", str(DEFAULT_PORT))
    default_allow_non_local = _env_bool("DIVVY_ALLOW_NON_LOCAL", False)
    default_data_dir = os.environ.get("DIVVY_DATA_DIR") or None

    parser = argparse.ArgumentParser(description="Start the local divvy UI")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", default=default_port_raw)
    parser.add_argument(
        "--allow-non-local",
        action="store_true",
        default=default_allow_non_local,
        help="Allow binding outside localhost (e.g. 0.0.0.0 inside a container)",
    )
    parser.add_argument(
        "--data-dir",
        default=default_data_dir,
        help="Optional persistent data directory checked by /api/health",
    )
    parser.add_argument(
        "--portfolio-db",
        default=os.environ.get("DIVVY_PORTFOLIO_DB") or None,
        help="Opt in to saved portfolios in this private database file (keep it outside Git)",
    )
    args = parser.parse_args(argv)
    try:
        args.port = int(args.port)
    except (TypeError, ValueError):
        parser.error("port must be an integer between 0 and 65535")
    if not (0 <= args.port <= 65535):
        parser.error("port must be between 0 and 65535")
    if not args.allow_non_local and args.host not in LOCAL_HOSTS:
        parser.error(
            "refusing to bind outside localhost; use 127.0.0.1 or pass --allow-non-local"
        )
    return args


def main(argv=None):
    args = parse_args(argv)
    httpd = make_server(
        args.host,
        args.port,
        allow_non_local=args.allow_non_local,
        data_dir=args.data_dir,
        portfolio_db=args.portfolio_db,
    )

    def _handle_sigterm(_signum, _frame):
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _handle_sigterm)

    print(f"Local UI: http://{args.host}:{args.port}/", flush=True)
    print("CSV imports stay on this machine. Press Ctrl+C to stop.", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
