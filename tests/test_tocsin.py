"""Tests for tocsin. Uses a local HTTP server; no real network."""

from __future__ import annotations

import json
import os
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import tocsin
from tocsin.__main__ import main


class MockServer:
    def __init__(self):
        self.requests: list[dict] = []
        self.statuses: list[int] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                parent.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                status = parent.statuses.pop(0) if parent.statuses else 200
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if status == 200:
                    self.wfile.write(b'{"status":1}')
                else:
                    self.wfile.write(b'{"status":0}')

            def log_message(self, format, *args):
                return

        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._env = os.environ.copy()
        self._tmp = TemporaryDirectory()
        os.chdir(self._tmp.name)
        os.environ["HOME"] = self._tmp.name
        for key in list(os.environ):
            if key.startswith(("PUSHOVER_", "TOCSIN_")):
                del os.environ[key]
        tocsin.configure(None)
        self.server = MockServer()

    def tearDown(self):
        self.server.close()
        tocsin.configure(None)
        os.chdir(self._cwd)
        os.environ.clear()
        os.environ.update(self._env)
        self._tmp.cleanup()

    def write_toml(self, name: str, text: str) -> str:
        path = Path(self._tmp.name) / name
        path.write_text(text)
        return str(path)


class TestSend(IsolatedTest):
    def test_no_config_is_silent_success(self):
        results = tocsin.send("t", "m")
        self.assertEqual(results, {})
        self.assertTrue(results.ok)
        self.assertEqual(self.server.requests, [])

    def test_pushover_and_webhook(self):
        hook = f"{self.server.url}/hook"
        n = tocsin.Tocsin(
            tocsin.pushover("tok", "usr", url=f"{self.server.url}/1/messages.json"),
            tocsin.webhook(hook, "s3cret"),
            source="lpap",
        )
        results = n.send(
            "s8 done",
            "valA 3.71e-3 @135k",
            priority=1,
            data={"step": 135_000},
            url="https://example.com/run",
            url_title="run",
        )
        self.assertTrue(results.ok)
        self.assertEqual(list(results), ["pushover", "webhook"])
        self.assertEqual(len(self.server.requests), 2)

        form = urllib.parse.parse_qs(self.server.requests[0]["body"].decode())
        self.assertEqual(form["token"], ["tok"])
        self.assertEqual(form["user"], ["usr"])
        self.assertEqual(form["title"], ["s8 done"])
        self.assertEqual(form["message"], ["valA 3.71e-3 @135k"])
        self.assertEqual(form["priority"], ["1"])
        self.assertEqual(form["url"], ["https://example.com/run"])
        self.assertEqual(form["url_title"], ["run"])
        self.assertNotIn("retry", form)

        posted = self.server.requests[1]
        self.assertEqual(posted["path"], "/hook")
        self.assertTrue(
            tocsin.verify(posted["body"], posted["headers"].get("x-hub-signature-256"), "s3cret")
        )
        payload = json.loads(posted["body"])
        self.assertEqual(payload["title"], "s8 done")
        self.assertEqual(payload["message"], "valA 3.71e-3 @135k")
        self.assertEqual(payload["priority"], 1)
        self.assertEqual(payload["data"], {"step": 135000})
        self.assertEqual(payload["source"], "lpap")
        self.assertIn("T", payload["ts"])
        self.assertTrue(payload["ts"].endswith("Z"))

    def test_emergency_priority_sets_retry_expire(self):
        n = tocsin.Tocsin(tocsin.pushover("t", "u", url=f"{self.server.url}/p"))
        self.assertTrue(n.send("t", "m", priority=2).ok)
        form = urllib.parse.parse_qs(self.server.requests[0]["body"].decode())
        self.assertEqual(form["retry"], ["60"])
        self.assertEqual(form["expire"], ["3600"])

    def test_verify_rejects_bad_signatures(self):
        body = b'{"title":"x"}'
        sig = "sha256=" + __import__("hmac").new(b"s3cret", body, "sha256").hexdigest()
        self.assertTrue(tocsin.verify(body, sig, "s3cret"))
        self.assertFalse(tocsin.verify(body, sig, "wrong"))
        self.assertFalse(tocsin.verify(body, None, "s3cret"))
        self.assertFalse(tocsin.verify(body, "not-a-sig", "s3cret"))


class TestConfig(IsolatedTest):
    def test_from_toml_reuses_lpap_layout(self):
        path = self.write_toml(
            "secrets.toml",
            f"""
[huggingface]
token = "hf_ignored"

[pushover]
token = "tok"
user = "usr"
url = "{self.server.url}/p"

[webhook]
url = "{self.server.url}/hook"
secret = "s3cret"
""",
        )
        n = tocsin.Tocsin.from_toml(path)
        self.assertTrue(n.send("t", "m").ok)
        self.assertEqual([r["path"] for r in self.server.requests], ["/p", "/hook"])

    def test_from_env(self):
        os.environ.update(
            {
                "PUSHOVER_TOKEN": "tok",
                "PUSHOVER_USER": "usr",
                "TOCSIN_WEBHOOK_URL": f"{self.server.url}/hook",
                "TOCSIN_WEBHOOK_SECRET": "s3cret",
                "TOCSIN_SOURCE": "pi",
            }
        )
        # from_env has no pushover url override, so only webhook is pointed at the mock.
        n = tocsin.Tocsin.from_env()
        self.assertEqual(len(n.backends), 2)
        self.assertEqual(n.source, "pi")
        results = tocsin.Tocsin(n.backends[1], source=n.source).send("t", "m")
        self.assertTrue(results.ok)
        payload = json.loads(self.server.requests[0]["body"])
        self.assertEqual(payload["source"], "pi")

    def test_load_overlays_env_on_file(self):
        path = self.write_toml(
            "secrets.toml",
            f"""
[pushover]
token = "file-token"
user = "file-user"
url = "{self.server.url}/p"
""",
        )
        os.environ["PUSHOVER_TOKEN"] = "env-token"
        os.environ["TOCSIN_WEBHOOK_URL"] = f"{self.server.url}/hook"
        os.environ["TOCSIN_WEBHOOK_SECRET"] = "s3cret"
        n = tocsin.Tocsin.load(path)
        self.assertTrue(n.send("t", "m").ok)
        form = urllib.parse.parse_qs(self.server.requests[0]["body"].decode())
        self.assertEqual(form["token"], ["env-token"])
        self.assertEqual(form["user"], ["file-user"])
        self.assertEqual(self.server.requests[1]["path"], "/hook")

    def test_load_finds_secrets_toml_in_cwd(self):
        self.write_toml(
            "secrets.toml",
            f"""
[webhook]
url = "{self.server.url}/hook"
secret = "s3cret"
""",
        )
        results = tocsin.send("t", "m")
        self.assertTrue(results.ok)
        self.assertEqual(self.server.requests[0]["path"], "/hook")

    def test_incomplete_backend_is_skipped(self):
        path = self.write_toml(
            "partial.toml",
            f"""
[pushover]
token = "tok"
[webhook]
url = "{self.server.url}/hook"
secret = "s3cret"
""",
        )
        n = tocsin.Tocsin.from_toml(path)
        self.assertEqual(len(n.backends), 1)
        self.assertTrue(n.send("t", "m").ok)
        self.assertEqual([r["path"] for r in self.server.requests], ["/hook"])

    def test_module_configure(self):
        tocsin.configure(tocsin.Tocsin(tocsin.webhook(f"{self.server.url}/hook", "s3cret")))
        self.assertTrue(tocsin.send("t", "m").ok)
        self.assertEqual(self.server.requests[0]["path"], "/hook")


class TestFailSoft(IsolatedTest):
    def test_http_403_does_not_retry_or_raise(self):
        self.server.statuses = [403]
        n = tocsin.Tocsin(tocsin.webhook(f"{self.server.url}/hook", "s3cret"))
        results = n.send("t", "m")
        self.assertFalse(results.ok)
        self.assertEqual(results["webhook"], "HTTP 403")
        self.assertEqual(len(self.server.requests), 1)

    def test_http_500_is_retried_once(self):
        self.server.statuses = [500, 200]
        n = tocsin.Tocsin(tocsin.webhook(f"{self.server.url}/hook", "s3cret"))
        results = n.send("t", "m")
        self.assertTrue(results.ok)
        self.assertEqual(len(self.server.requests), 2)

    def test_connection_error_does_not_raise(self):
        n = tocsin.Tocsin(tocsin.webhook("http://127.0.0.1:1/hook", "s3cret"))
        results = n.send("t", "m")
        self.assertFalse(results.ok)
        self.assertIsInstance(results["webhook"], str)
        self.assertTrue(len(results["webhook"]) > 0)


class TestCLI(IsolatedTest):
    def test_cli_success_and_no_backends(self):
        path = self.write_toml(
            "secrets.toml",
            f"""
[webhook]
url = "{self.server.url}/hook"
secret = "s3cret"
""",
        )
        self.assertEqual(main(["hello", "world", "-c", path, "--source", "cli"]), 0)
        payload = json.loads(self.server.requests[0]["body"])
        self.assertEqual(payload["title"], "hello")
        self.assertEqual(payload["message"], "world")
        self.assertEqual(payload["source"], "cli")
        empty = self.write_toml("empty.toml", "[huggingface]\ntoken = \"x\"\n")
        self.assertEqual(main(["t", "m", "-c", empty]), 2)

    def test_cli_reports_backend_failure(self):
        self.server.statuses = [403]
        path = self.write_toml(
            "secrets.toml",
            f"""
[webhook]
url = "{self.server.url}/hook"
secret = "s3cret"
""",
        )
        self.assertEqual(main(["t", "m", "-c", path]), 1)


if __name__ == "__main__":
    unittest.main()
