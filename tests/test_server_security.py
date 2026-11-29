"""Request-boundary regressions; all providers are stubbed and traffic is loopback."""

import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from server import ALLOWED_HOSTS, AtlasServer


class StubRefresh:
    def status(self):
        return {"status": "idle", "running": False}

    def start(self):
        return {"status": "running", "running": True}

    def configure(self, payload):
        return {"configured": True}


class RequestBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.refresh = StubRefresh()
        cls.server = AtlasServer(("127.0.0.1", 0), data_path=Path(cls.temp.name) / "missing.json",
                                 refresh_manager=cls.refresh)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.host = "127.0.0.1:" + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temp.cleanup()

    def request(self, method, path, body=None, headers=()):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.putrequest(method, path, skip_host=True)
            conn.putheader("Host", self.host)
            for key, value in headers:
                conn.putheader(key, value)
            if body is not None:
                if isinstance(body, str):
                    body = body.encode()
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def mutation_headers(self):
        return [("Origin", "http://" + self.host), ("Content-Type", "application/json")]

    def test_security_policy_allows_map_resources_but_not_inline_scripts(self):
        for path in ("/", "/api/health"):
            with self.subTest(path=path):
                status, headers, _ = self.request("GET", path)
                self.assertEqual(status, 200)
                policy = headers["Content-Security-Policy"]
                self.assertIn("script-src 'self';", policy)
                self.assertIn("connect-src 'self';", policy)
                self.assertIn("worker-src 'self';", policy)
                self.assertIn("https://tile.openstreetmap.org ", policy)
                self.assertIn("https://*.tile.openstreetmap.org", policy)
                self.assertIn("object-src 'none';", policy)
                self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")

    def test_cross_site_api_reads_do_not_trigger_geocoding(self):
        with patch.object(self.server.geocoder, "search") as search:
            for headers in ([("Sec-Fetch-Site", "cross-site")],
                            [("Sec-Fetch-Site", "same-site")],
                            [("Origin", "https://unrelated.example")],
                            [("Origin", "null")]):
                status, _, _ = self.request("GET", "/api/geocode?q=123+Example+Street", headers=headers)
                self.assertEqual(status, 403)
            search.assert_not_called()
        for headers in ([], [("Sec-Fetch-Site", "same-origin")], [("Origin", "http://" + self.host)]):
            self.assertEqual(self.request("GET", "/api/health", headers=headers)[0], 200)

    def test_malformed_origins_and_ambiguous_headers_cannot_mutate(self):
        with patch.object(self.refresh, "start") as start:
            for suffix in ("/", "/path", "?query=1", "#fragment", "@unrelated.example"):
                headers = [("Origin", "http://" + self.host + suffix), ("Content-Type", "application/json")]
                self.assertEqual(self.request("POST", "/api/refresh", "{}", headers)[0], 403)
            headers = [("Origin", "http://["), ("Content-Type", "application/json")]
            self.assertEqual(self.request("POST", "/api/refresh", "{}", headers)[0], 403)
            for name, value, expected in (("Origin", "http://" + self.host, 403),
                                          ("Sec-Fetch-Site", "same-origin", 403),
                                          ("Content-Type", "application/json", 415),
                                          ("X-Forwarded-Host", "localhost", 403)):
                headers = self.mutation_headers()
                if name in ("Sec-Fetch-Site", "X-Forwarded-Host"):
                    headers.append((name, value))
                headers.append((name, value))
                self.assertEqual(self.request("POST", "/api/refresh", "{}", headers)[0], expected)
            start.assert_not_called()

    def test_authenticated_loopback_proxy_authority_is_supported(self):
        with patch("server.ALLOWED_HOSTS", ALLOWED_HOSTS | {"private.example"}):
            headers = [("Origin", "https://private.example"), ("X-Forwarded-Host", "private.example"),
                       ("Content-Type", "application/json")]
            self.assertEqual(self.request("POST", "/api/refresh", "{}", headers)[0], 202)
            for forwarded in ("unrelated.example", "private.example, unrelated.example"):
                blocked = [(key, forwarded if key == "X-Forwarded-Host" else value) for key, value in headers]
                self.assertEqual(self.request("POST", "/api/refresh", "{}", blocked)[0], 403)

    def test_ambiguous_or_large_query_is_rejected_before_provider_dispatch(self):
        with patch.object(self.server.geocoder, "search") as search:
            paths = ("/api/geocode?q=first&q=second", "/api/geocode?" + "&".join(f"p{i}=1" for i in range(17)),
                     "/api/geocode?q=" + "x" * 4096, "http://localhost/api/geocode?q=example",
                     "/api/geocode?q=example#fragment")
            for path in paths:
                with self.subTest(path=path[:80]):
                    self.assertEqual(self.request("GET", path)[0], 400)
            search.assert_not_called()

    def test_invalid_json_never_reaches_mutation_or_reflects_input(self):
        marker = "private-synthetic-value"
        invalid = (b'{"api_key":"' + marker.encode() + b'",',
                   '{"api_key":"' + marker + '","api_key":"duplicate"}',
                   '{"limit":NaN}', '{"limit":Infinity}', '{"limit":-Infinity}',
                   '{"limit":1e999}', '{"nested":{"limit":-1e999}}',
                   b'{"api_key":"\xff"}', '[1,2]', '{"nested":' + '[' * 18 + '0' + ']' * 18 + '}')
        with patch.object(self.refresh, "configure") as configure:
            for body in invalid:
                with self.subTest(body=repr(body)[:60]):
                    status, _, raw = self.request("POST", "/api/provider", body, self.mutation_headers())
                    self.assertEqual(status, 400)
                    self.assertNotIn(marker, raw.decode())
                    self.assertIn("error", json.loads(raw))
            configure.assert_not_called()


class WorkerLimitTests(unittest.TestCase):
    def test_overload_fails_fast_and_capacity_returns_after_completion(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingRefresh(StubRefresh):
            def status(self):
                entered.set()
                release.wait(5)
                return super().status()

        with tempfile.TemporaryDirectory() as temp:
            server = AtlasServer(("127.0.0.1", 0), data_path=Path(temp) / "missing.json",
                                 refresh_manager=BlockingRefresh(), max_workers=1)
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            first_result = []

            def request(path):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    conn.request("GET", path)
                    response = conn.getresponse()
                    result = response.status, response.getheader("Retry-After"), response.read()
                    return result
                finally:
                    conn.close()

            first = threading.Thread(target=lambda: first_result.append(request("/api/refresh")), daemon=True)
            try:
                first.start()
                self.assertTrue(entered.wait(2), "The first request did not reach the blocking handler")
                status, retry_after, body = request("/api/health")
                self.assertEqual(status, 503)
                self.assertEqual(retry_after, "1")
                self.assertIn("busy", json.loads(body)["error"])
                release.set()
                first.join(3)
                self.assertFalse(first.is_alive())
                self.assertEqual(first_result[0][0], 200)
                # A completed response can arrive just before the worker releases
                # its slot; acquire/release it to synchronize without sleeps.
                self.assertTrue(server._request_slots.acquire(timeout=2))
                server._request_slots.release()
                self.assertEqual(request("/api/health")[0], 200)
            finally:
                release.set()
                first.join(3)
                server.shutdown()
                server.server_close()
                server_thread.join()


if __name__ == "__main__":
    unittest.main()
