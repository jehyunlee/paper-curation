"""Exercise report sharing against a synthetic upstream, never a real job."""
from __future__ import annotations

import http.client
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from kg.report_bridge import MAX_REQUEST_BYTES, ReportBridge
from kg.serve import create_server


class FakeAI4S(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def respond(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls.append((self.command, self.path, body, dict(self.headers)))
        time.sleep(self.server.delay)
        status, payload, headers = self.server.reply
        self.send_response(status)
        self.send_header("Content-Length", str(len(payload)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(payload)
        except BrokenPipeError:
            pass


class ReportBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.kg = self.root / "kg"
        self.paper = self.root / "papers" / "001_Paper"
        self.kg.mkdir()
        self.paper.mkdir(parents=True)
        (self.kg / "index.html").write_text("trusted KG")
        (self.paper / "index.html").write_text("untrusted review")
        (self.paper / "figure.svg").write_text("<svg/>")
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI4S)
        self.upstream.calls = []
        self.upstream.delay = 0
        self.upstream.reply = (200, b'{"jobs":[],"reports":[],"examples":{},"errors":[]}', {
            "Content-Type": "application/json; charset=utf-8",
        })
        self.url = f"http://127.0.0.1:{self.upstream.server_port}"
        self.server = create_server(0, kg_root=self.kg, papers_root=self.paper.parent,
                                    report_upstream=self.url, report_timeout=0.15)
        self.port = self.server.server_port
        self.threads = []
        for server in (self.upstream, self.server):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.threads.append(thread)

    def tearDown(self):
        for server in (self.server, self.upstream):
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, path="/api/research", method="GET", body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def post(self, path="/api/research", body=b'{"question":"synthetic test"}', headers=None):
        selected = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        selected.update(headers or {})
        return self.request(path, "POST", body, selected)

    def test_status_uses_exact_shared_response_and_no_cookies(self):
        expected = {"jobs": [{"id": "test", "state": "running"}], "reports": [],
                    "examples": {"writing_guide": {"status": "ready"}}, "errors": []}
        self.upstream.reply = (200, json.dumps(expected).encode(), {
            "Content-Type": "application/json", "Set-Cookie": "upstream-secret=not-forwarded",
        })
        status, body, headers = self.request(headers={"Cookie": "browser-secret=not-forwarded"})
        self.assertEqual((status, json.loads(body)), (200, expected))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn("Cookie", self.upstream.calls[0][3])
        self.assertEqual(self.upstream.calls[0][:3], ("GET", "/api/research", b""))

    def test_mutations_preserve_body_status_and_use_upstream_origin_once(self):
        for path, status, payload in (
            ("/api/research", 201, b'{"id":"new-job","state":"running"}'),
            ("/api/research/approve", 400, b'{"error":"draft marker remains"}'),
            ("/api/research/delete", 409, b'{"error":"job still running"}'),
        ):
            with self.subTest(path=path):
                self.upstream.calls.clear()
                self.upstream.reply = (status, payload, {"Content-Type": "application/json"})
                body = b'{"question":"test","dir":"sample","id":"sample"}'
                actual, result, _ = self.post(path, body)
                self.assertEqual((actual, result), (status, payload))
                self.assertEqual(len(self.upstream.calls), 1)
                method, target, sent, headers = self.upstream.calls[0]
                self.assertEqual((method, target, sent), ("POST", path, body))
                self.assertEqual(headers["Origin"], self.url)
                self.assertEqual(headers["Host"], self.url.removeprefix("http://"))

    def test_download_get_and_head_preserve_bytes_and_unicode_filename(self):
        payload = b"PK\x03\x04synthetic HWPX"
        disposition = "attachment; filename=\"report.hwpx\"; filename*=UTF-8''%ED%95%9C%EA%B8%80.hwpx"
        self.upstream.reply = (200, payload, {
            "Content-Type": "application/hwp+zip", "Content-Disposition": disposition,
        })
        for method in ("GET", "HEAD"):
            status, body, headers = self.request("/reports?dir=sample&kind=hwpx", method)
            self.assertEqual(status, 200)
            self.assertEqual(body, payload if method == "GET" else b"")
            self.assertEqual(int(headers["Content-Length"]), len(payload))
            self.assertEqual(headers["Content-Disposition"], disposition)
            self.assertEqual(self.upstream.calls[-1][0], "GET")

    def test_non_report_routes_query_injection_and_wrong_methods_never_forward(self):
        for path, method in (
            ("/api/update", "POST"), ("/api/retract", "POST"), ("/api/peer", "GET"),
            ("/api/research/approve", "GET"), ("/reports?dir=sample&kind=hwpx", "POST"),
            ("/api/research?upstream=http://evil.example", "GET"),
            ("/api/research/job?id=a&id=b", "GET"), ("/api/research?bad", "GET"),
            ("http://evil.example/api/research", "POST"),
        ):
            with self.subTest(path=path, method=method):
                status, body, _ = (self.post(path, headers={"Host": f"127.0.0.1:{self.port}"})
                                   if method == "POST" else self.request(path))
                self.assertIn(status, {400, 404, 405})
                self.assertIn("error", json.loads(body))
        self.assertEqual(self.upstream.calls, [])

    def test_dns_rebinding_and_cross_origin_are_blocked_before_forwarding(self):
        for headers in (
            {"Host": f"evil.example:{self.port}"}, {"Host": f"127.0.0.1:{self.port + 1}"},
            {"Host": f"user@127.0.0.1:{self.port}"}, {"Host": f"@127.0.0.1:{self.port}"},
            {"Origin": "null"},
            {"Origin": f"http://localhost:{self.port}"},
            {"Origin": f"https://127.0.0.1:{self.port}"},
            {"Origin": f"http://127.0.0.1:{self.port}/path"},
            {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.post(headers=headers)[0], 403)
                self.assertEqual(self.request(headers=headers)[0], 403)
        self.assertEqual(self.upstream.calls, [])
        self.assertEqual(self.post(headers={"Sec-Fetch-Site": "same-origin"})[0], 200)
        self.assertEqual(self.post(headers={"Host": f"localhost:{self.port}",
                                           "Origin": f"http://localhost:{self.port}"})[0], 200)

    def test_malformed_bodies_and_oversize_requests_never_forward(self):
        for body, headers, expected in (
            (b"{}", {"Content-Type": "text/plain"}, 403),
            (b"not JSON", {}, 400), (b"[]", {}, 400), (b"null", {}, 400),
            (b'{"x":' * 10000 + b'0' + b'}' * 10000, {}, 400),
            (b"", {"Content-Length": "invalid"}, 400),
            (b"", {"Content-Length": "9" * 4500}, 413),
            (b"", {"Content-Length": str(MAX_REQUEST_BYTES + 1)}, 413),
            (b"", {"Transfer-Encoding": "chunked"}, 400),
        ):
            with self.subTest(headers=headers, body=body[:40]):
                status, payload, _ = self.post(body=body, headers=headers)
                self.assertEqual(status, expected)
                self.assertIn("error", json.loads(payload))
        self.assertEqual(self.upstream.calls, [])

    def test_redirect_wrong_service_and_missing_download_are_visible_errors(self):
        for path, reply, expected in (
            ("/api/research", (302, b"redirect", {"Location": "/api/update"}), 502),
            ("/api/research", (200, b"<html>wrong service</html>", {"Content-Type": "text/html"}), 502),
            ("/api/research/job?id=missing", (404, b"not found", {"Content-Type": "text/plain"}), 404),
            ("/reports?dir=missing&kind=hwpx", (404, b"not found", {"Content-Type": "text/plain"}), 404),
            ("/reports?dir=empty&kind=hwpx", (200, b"", {"Content-Type": "application/hwp+zip"}), 502),
            ("/reports?dir=bad&kind=hwpx", (200, b"<script>bad()</script>", {"Content-Type": "text/html"}), 502),
        ):
            with self.subTest(path=path, reply=reply):
                self.upstream.calls.clear()
                self.upstream.reply = reply
                status, body, headers = self.request(path)
                self.assertEqual(status, expected)
                self.assertIn("error", json.loads(body))
                self.assertNotIn("Location", headers)
                self.assertEqual(len(self.upstream.calls), 1)

    def test_timeout_has_uncertain_post_outcome_and_never_retries(self):
        self.upstream.delay = 0.4
        status, body, _ = self.post()
        self.assertEqual(status, 504)
        self.assertIn("이미 접수", json.loads(body)["error"])
        self.assertEqual(len(self.upstream.calls), 1)

    def test_oversize_upstream_response_is_not_silently_truncated(self):
        self.upstream.reply = (200, json.dumps({"jobs": [], "padding": "x" * 80}).encode(), {
            "Content-Type": "application/json",
        })
        with patch("kg.report_bridge.MAX_STATUS_BYTES", 64):
            status, body, _ = self.request()
        self.assertEqual(status, 502)
        self.assertIn("너무 커서", json.loads(body)["error"])

    def test_connection_refused_is_visible_without_starting_any_server(self):
        closed = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI4S)
        port = closed.server_port
        closed.server_close()
        response = ReportBridge(f"http://127.0.0.1:{port}").request("GET", "/api/research")
        self.assertEqual(response.status, 503)
        self.assertIn("실행 중", json.loads(response.body)["error"])

    def test_local_review_is_sandboxed_and_main_app_accepts_normal_navigation(self):
        for path in ("/papers/001_Paper/index.html", "/papers/001_Paper/figure.svg"):
            status, _, headers = self.request(path)
            self.assertEqual(status, 200)
            self.assertIn("sandbox", headers["Content-Security-Policy"])
            self.assertNotIn("allow-same-origin", headers["Content-Security-Policy"])
        status, _, headers = self.request("/", headers={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Security-Policy"], "frame-ancestors 'self'")
        self.assertEqual(self.request("/", headers={"Host": f"evil.example:{self.port}"})[0], 403)

    def test_duplicate_security_and_framing_headers_never_forward(self):
        for header, value in (
            ("Host", f"127.0.0.1:{self.port}"), ("Origin", f"http://127.0.0.1:{self.port}"),
            ("Content-Length", "2"), ("Content-Type", "application/json"),
            ("Sec-Fetch-Site", "same-origin"),
        ):
            with self.subTest(header=header):
                connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
                try:
                    connection.putrequest("POST", "/api/research")
                    connection.putheader("Content-Type", "application/json")
                    connection.putheader("Content-Length", "2")
                    connection.putheader("Origin", f"http://127.0.0.1:{self.port}")
                    connection.putheader("Sec-Fetch-Site", "same-origin")
                    connection.putheader(header, value)
                    connection.endheaders(b"{}")
                    response = connection.getresponse()
                    self.assertIn(response.status, {400, 403})
                    response.read()
                finally:
                    connection.close()
        self.assertEqual(self.upstream.calls, [])

    def test_only_fixed_loopback_upstreams_are_accepted(self):
        for value in (
            "https://127.0.0.1:18765", "http://example.com", "http://10.0.0.1:18765",
            "http://127.0.0.1:0", "http://user@127.0.0.1:18765", "http://:pass@127.0.0.1",
            "http://127.0.0.1:18765/path", "http://127.0.0.1:18765?url=evil",
            "http://127.0.0.1:18765#fragment", "http://127.0.0.1:18765\n",
            "http://127.0.0.1:18765?", "http://127.0.0.1:18765#",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ReportBridge(value)
        self.assertEqual(ReportBridge("http://localhost:18765").host, "127.0.0.1")
        self.assertEqual(ReportBridge("http://[::1]:18765/").host, "::1")


if __name__ == "__main__":
    unittest.main()
