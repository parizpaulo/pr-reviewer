import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from pr_reviewer.ui.server import TOKEN_HEADER, make_handler
from pr_reviewer.ui.service import UiError

TOKEN = "segredo-de-teste"


class UiServerTest(unittest.TestCase):
    def setUp(self):
        self.service = mock.Mock()
        self.service.options.return_value = {"models": ["sonnet"]}
        self.service.start_review.return_value = 7
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = make_handler(self.service, TOKEN, self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="GET", body=None, headers=None):
        all_headers = {TOKEN_HEADER: TOKEN, "Content-Type": "application/json"}
        all_headers.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                         method=method, headers=all_headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read().decode(errors="replace"), response.headers
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(), error.headers

    def test_api_without_token_is_forbidden(self):
        status, _, _ = self.request("/api/options", headers={TOKEN_HEADER: "errado"})
        self.assertEqual(status, 403)
        self.service.options.assert_not_called()

    def test_foreign_origin_is_forbidden_even_with_token(self):
        status, _, _ = self.request("/api/reviews", "POST", {"url": "x"},
                                    headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.service.start_review.assert_not_called()

    def test_foreign_host_is_forbidden(self):
        status, _, _ = self.request("/api/options", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(status, 403)

    def test_authorized_calls_reach_service(self):
        status, body, _ = self.request("/api/reviews", "POST",
                                       {"url": "u", "model": "sonnet", "effort": "low",
                                        "max_budget_usd": 1})
        self.assertEqual((status, json.loads(body)), (202, {"id": 7}))
        self.service.start_review.assert_called_once_with("u", "sonnet", "low", 1, None)

    def test_service_errors_keep_their_status(self):
        self.service.publish.side_effect = UiError("só aprovado", 409)
        status, body, _ = self.request("/api/findings/3/publish", "POST", {})
        self.assertEqual((status, json.loads(body)["error"]), (409, "só aprovado"))

    def test_history_passes_query_and_rejects_bad_period(self):
        with mock.patch("pr_reviewer.ui.server.insights.history", return_value=[{"pr": 1}]) as history:
            status, body, _ = self.request("/api/history?from=2026-10-01&to=2026-10-07&source=auto")
        self.assertEqual((status, json.loads(body)), (200, [{"pr": 1}]))
        self.assertEqual(history.call_args.args[2:], ("2026-10-01", "2026-10-07", "auto"))
        status, _, _ = self.request("/api/usage?from=2026-13-01")
        self.assertEqual(status, 400)

    def test_auto_review_route_returns_detail_or_404(self):
        self.service.config.data_dir = Path("/tmp/x")
        with mock.patch("pr_reviewer.ui.server.insights.auto_review", side_effect=[{"id": "auto-3"}, None]) as auto:
            status, body, _ = self.request("/api/auto-reviews/3")
            self.assertEqual((status, json.loads(body)), (200, {"id": "auto-3"}))
            self.assertEqual(auto.call_args.args[1:], (Path("/tmp/x/reports"), 3))
            status, _, _ = self.request("/api/auto-reviews/4")
        self.assertEqual(status, 404)

    def test_index_carries_token_and_security_headers(self):
        status, body, headers = self.request("/", headers={TOKEN_HEADER: ""})
        self.assertEqual(status, 200)
        self.assertIn(TOKEN, body)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_icons_are_served_as_png(self):
        status, _, headers = self.request("/static/icons/happy.png")
        self.assertEqual((status, headers["Content-Type"]), (200, "image/png"))
        self.assertEqual(self.request("/static/icons/happy-face.png")[0], 200)

    def test_only_known_static_files_are_served(self):
        for path in ("/static/../config.toml", "/static/config.toml", "/config.toml",
                     "/static/icons/../../config.toml", "/static/icons/nope.png",
                     "/static/icons/Happy.png", "/static/icons/happy-face-x.png"):
            self.assertEqual(self.request(path)[0], 404)

    def test_non_json_body_is_rejected(self):
        status, _, _ = self.request("/api/preview", "POST", {"url": "u"},
                                    headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)


if __name__ == "__main__":
    unittest.main()
