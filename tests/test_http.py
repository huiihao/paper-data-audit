from __future__ import annotations

import http.server
import threading
import unittest
from pathlib import Path
from unittest import mock

from paperaudit import openalex
from paperaudit.http import FetchError, HttpClient


class _QuotaHandler(http.server.BaseHTTPRequestHandler):
    calls = 0

    def do_GET(self):  # noqa: N802 - stdlib naming
        type(self).calls += 1
        body = b'{"error":"Rate limit exceeded","message":"Insufficient budget"}'
        self.send_response(429)
        self.send_header("Retry-After", "999")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401 - silence test server
        return


class HttpClientTests(unittest.TestCase):
    def test_quota_429_fails_fast_with_detail(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuotaHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = HttpClient(cache_dir=None, min_interval=0)
            url = f"http://127.0.0.1:{server.server_port}/works"
            with self.assertRaises(FetchError) as ctx:
                client.get(url, retries=2)
            self.assertEqual(ctx.exception.status, 429)
            self.assertIn("Insufficient budget", str(ctx.exception))
            self.assertEqual(_QuotaHandler.calls, 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_openalex_api_key_is_added_only_to_request_url(self):
        with mock.patch.dict("os.environ", {"OPENALEX_API_KEY": "test-key"}):
            query = openalex._params({"filter": "x"}, "me@example.org")
            url = openalex._request_url("https://api.openalex.org/authors", query)
        self.assertNotIn("api_key", query)
        self.assertIn("mailto=me%40example.org", query)
        self.assertIn("api_key=test-key", url)
        with mock.patch.dict("os.environ", {}, clear=True):
            query = openalex._params({"filter": "x"}, None)
            url = openalex._request_url("https://api.openalex.org/authors", query)
        self.assertNotIn("api_key", query)
        self.assertNotIn("api_key", url)


if __name__ == "__main__":
    unittest.main()
