"""Tests for Docker Compose self-hosting, healthchecks, and secret hygiene."""

import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from divvy_ui.healthcheck import check_health
from divvy_ui.healthcheck import main as healthcheck_main
from divvy_ui.server import make_server, parse_args

ROOT = Path(__file__).resolve().parent.parent


class SelfHostServerTests(unittest.TestCase):
    def _serve(self, **kwargs):
        httpd = make_server(**kwargs)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        return httpd, thread, f"http://127.0.0.1:{port}"

    def _stop(self, httpd, thread):
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    def test_non_local_bind_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            make_server("0.0.0.0", 0)

        httpd, thread, base = self._serve(host="0.0.0.0", port=0, allow_non_local=True)
        try:
            with urlopen(base + "/api/health", timeout=5) as response:
                self.assertEqual(response.status, 200)
                payload = json.loads(response.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["bind"], "non-local")
            self.assertTrue(check_health(base + "/api/health"))
        finally:
            self._stop(httpd, thread)

    def test_health_reports_writable_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            httpd, thread, base = self._serve(host="127.0.0.1", port=0, data_dir=tmp)
            try:
                with urlopen(base + "/api/health", timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    payload = json.loads(response.read().decode("utf-8"))
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["bind"], "localhost-only")
                self.assertTrue(payload["data_dir_ready"])
                self.assertTrue(check_health(base + "/api/health"))
                self.assertEqual(healthcheck_main([base + "/api/health"]), 0)
            finally:
                self._stop(httpd, thread)

    def test_health_returns_503_when_data_dir_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            httpd, thread, base = self._serve(host="127.0.0.1", port=0, data_dir=missing)
            try:
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(base + "/api/health", timeout=5)
                self.assertEqual(ctx.exception.code, 503)
                payload = json.loads(ctx.exception.read().decode("utf-8"))
                self.assertFalse(payload["ok"])
                self.assertFalse(payload["data_dir_ready"])
                self.assertFalse(check_health(base + "/api/health"))
                self.assertEqual(healthcheck_main([base + "/api/health"]), 1)
            finally:
                self._stop(httpd, thread)

    def test_parse_args_reads_environment_and_enforces_localhost_guard(self):
        env = {
            "DIVVY_HOST": "0.0.0.0",
            "DIVVY_PORT": "9876",
            "DIVVY_ALLOW_NON_LOCAL": "1",
            "DIVVY_DATA_DIR": "/data",
        }
        with patch.dict(os.environ, env, clear=False):
            args = parse_args([])
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 9876)
        self.assertTrue(args.allow_non_local)
        self.assertEqual(args.data_dir, "/data")

        blocked_env = {
            "DIVVY_HOST": "0.0.0.0",
            "DIVVY_ALLOW_NON_LOCAL": "0",
        }
        with patch.dict(os.environ, blocked_env, clear=False), self.assertRaises(
            SystemExit
        ):
            parse_args([])

    def test_healthcheck_rejects_invalid_port_env(self):
        with patch.dict(os.environ, {"DIVVY_PORT": "not-a-port"}, clear=False):
            self.assertEqual(healthcheck_main([]), 1)
        with patch.dict(os.environ, {"DIVVY_PORT": "70000"}, clear=False):
            self.assertEqual(healthcheck_main([]), 1)


class SelfHostConfigTests(unittest.TestCase):
    def test_dockerfile_hardening_and_healthcheck(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.12-slim", dockerfile)
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn("EXPOSE 8765", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn("divvy_ui.healthcheck", dockerfile)
        self.assertIn("DIVVY_DATA_DIR=/data", dockerfile)
        self.assertIn("samples/demo-trades.synthetic.csv", dockerfile)

    def test_dockerignore_excludes_private_data_and_secrets(self):
        dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        for entry in (
            ".git/",
            ".env",
            ".env.*",
            "secrets/",
            "backups/",
            "trades.csv",
            "*.csv",
            "!samples/demo-trades.synthetic.csv",
            "*.xlsx",
            "loss-carryforward.json",
            "local-data/",
        ):
            self.assertIn(entry, dockerignore)

    def test_compose_defaults_to_localhost_and_persistent_volume(self):
        self.assertFalse((ROOT / "docker-compose.yml").exists())
        compose = (ROOT / "compose.yml").read_text(encoding="utf-8")
        self.assertNotIn("version:", compose)
        self.assertIn("name: divvy", compose)
        self.assertIn("host_ip: ${DIVVY_BIND_ADDRESS:-127.0.0.1}", compose)
        self.assertIn('published: "${DIVVY_PORT:-8765}"', compose)
        self.assertIn("target: 8765", compose)
        self.assertIn("source: divvy_data", compose)
        self.assertIn("target: /data", compose)
        self.assertIn("read_only: true", compose)
        self.assertIn("no-new-privileges:true", compose)
        self.assertIn("ALL", compose)
        self.assertIn("divvy_ui.healthcheck", compose)
        self.assertIn("start_interval:", compose)
        self.assertIn("required: false", compose)
        self.assertIn('DIVVY_DATA_DIR: "/data"', compose)

    def test_env_example_and_gitignore_secret_boundaries(self):
        env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("DIVVY_BIND_ADDRESS=127.0.0.1", env_example)
        self.assertIn("DIVVY_PORT=8765", env_example)
        self.assertIn("Never commit .env", env_example)

        ignored = subprocess.check_output(
            [
                "git",
                "check-ignore",
                "-v",
                ".env",
                ".env.local",
                "secrets/api.key",
                "backups/divvy-data.tar.gz",
            ],
            cwd=ROOT,
            text=True,
        )
        self.assertIn(".env", ignored)
        self.assertIn(".env.local", ignored)
        self.assertIn("secrets/api.key", ignored)
        self.assertIn("backups/divvy-data.tar.gz", ignored)

        tracked_check = subprocess.run(
            ["git", "check-ignore", "-q", ".env.example"],
            cwd=ROOT,
            check=False,
        )
        self.assertEqual(tracked_check.returncode, 1)

    def test_docs_cover_backup_restore_and_secrets(self):
        doc = (ROOT / "docs" / "docker-compose.md").read_text(encoding="utf-8")
        for needle in (
            "## Quick start",
            "## Persistent volume",
            "## Healthcheck",
            "## Backup and restore",
            "sha256sum",
            "divvy_data",
            "127.0.0.1",
            ".env.example",
        ):
            self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
