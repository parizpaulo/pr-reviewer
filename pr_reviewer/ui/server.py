import hmac
import json
import logging
import re
import secrets
import webbrowser
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .. import digest, feedback, notifications, team_rules
from ..config import PROJECT_ROOT
from . import daemon_status, insights
from .service import ReviewService, UiError

log = logging.getLogger(__name__)

WEB_DIR = PROJECT_ROOT / "web"
JS = "text/javascript; charset=utf-8"
STATIC_FILES = {
    "styles.css": "text/css; charset=utf-8",
    "app.js": JS,
    "fx.js": JS,
    "insights.js": JS,
    "charts.js": JS,
    "ops.js": JS,
    "notifications.js": JS,
    "rules.js": JS,
    "settings.js": JS,
    "theme-boot.js": JS,
    "vendor/motion.js": JS,
}
MAX_BODY_BYTES = 64 * 1024
TOKEN_HEADER = "X-PR-Reviewer-Token"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; img-src 'self' data: https://avatars.githubusercontent.com; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
ICON_ROUTE = re.compile(r"^icons/([a-z]+(?:-face)?)\.png$")
DIGEST_ROUTE = re.compile(r"^/api/digests/(\d{4}-W\d{2})$")
REVIEW_ROUTE = re.compile(r"^/api/reviews/(\d+)$")
AUTO_REVIEW_ROUTE = re.compile(r"^/api/auto-reviews/(\d+)$")
FINDING_ROUTE = re.compile(r"^/api/findings/(\d+)$")
RULE_ROUTE = re.compile(r"^/api/rules/(ui-\d+)$")
PUBLISH_ROUTE = re.compile(r"^/api/findings/(\d+)/publish$")


def make_handler(service: ReviewService, token: str, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{host}" for host in allowed_hosts}

    class Handler(BaseHTTPRequestHandler):
        server_version = "pr-reviewer"

        def log_message(self, fmt, *args):
            log.debug("ui http: " + fmt, *args)

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode(),
                       "application/json; charset=utf-8")

        def _error(self, status: int, message: str) -> None:
            self._json(status, {"error": message})

        def _trusted_origin(self) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                return False
            origin = self.headers.get("Origin")
            return origin is None or origin in allowed_origins

        def _authorized(self) -> bool:
            sent = self.headers.get(TOKEN_HEADER, "")
            return self._trusted_origin() and hmac.compare_digest(sent, token)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                raise UiError("corpo grande demais", 413)
            if self.headers.get_content_type() != "application/json":
                raise UiError("use Content-Type application/json", 415)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                raise UiError("JSON inválido") from None
            if not isinstance(data, dict):
                raise UiError("JSON precisa ser um objeto")
            return data

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if not path.startswith("/api/"):
                return self._static(path)
            self._api("GET", path)

        def do_POST(self) -> None:
            self._api("POST", self.path.split("?", 1)[0])

        def do_PATCH(self) -> None:
            self._api("PATCH", self.path.split("?", 1)[0])

        def do_DELETE(self) -> None:
            self._api("DELETE", self.path.split("?", 1)[0])

        def _static(self, path: str) -> None:
            if not self._trusted_origin():
                return self._error(HTTPStatus.FORBIDDEN, "origem não permitida")
            if path in ("/", "/index.html"):
                html = (WEB_DIR / "index.html").read_text().replace("__PR_REVIEWER_TOKEN__", token)
                return self._send(HTTPStatus.OK, html.encode(), "text/html; charset=utf-8")
            name = path.removeprefix("/static/")
            if name in STATIC_FILES:
                return self._send(HTTPStatus.OK, (WEB_DIR / name).read_bytes(), STATIC_FILES[name])
            icon = ICON_ROUTE.match(name)
            if icon and (WEB_DIR / "icons" / f"{icon.group(1)}.png").is_file():
                return self._send(HTTPStatus.OK, (WEB_DIR / "icons" / f"{icon.group(1)}.png").read_bytes(),
                                  "image/png")
            self._error(HTTPStatus.NOT_FOUND, "não encontrado")

        def _api(self, method: str, path: str) -> None:
            if not self._authorized():
                return self._error(HTTPStatus.FORBIDDEN, "sem autorização")
            self.query = parse_qs(urlsplit(self.path).query)
            try:
                status, payload = self._route(method, path)
            except UiError as error:
                return self._error(error.status, str(error))
            except (insights.InvalidPeriod, team_rules.InvalidRule) as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
            except LookupError:
                return self._error(HTTPStatus.NOT_FOUND, "não encontrado")
            except Exception:
                log.exception("ui: erro em %s %s", method, path)
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "erro interno, veja o log")
            self._json(status, payload)

        def _repos(self) -> tuple[str, ...]:
            return tuple(repo.name for repo in service.config.repos)

        def _rules(self) -> dict:
            hits = team_rules.stats(service.store.query)
            return {
                "rules": [{**rule.as_dict(), "stats": hits.get(rule.id)}
                          for rule in team_rules.all_rules(service.store.query)],
                "repos": [name.split("/")[-1] for name in self._repos()],
                "severities": list(team_rules.SEVERITIES),
            }

        def _arg(self, name: str) -> str | None:
            return self.query.get(name, [None])[0]

        def _route(self, method: str, path: str):
            if method == "GET" and path == "/api/options":
                return HTTPStatus.OK, service.options()
            if method == "POST" and path == "/api/preview":
                return HTTPStatus.OK, service.preview(self._read_json().get("url", ""))
            if method == "GET" and path == "/api/reviews":
                return HTTPStatus.OK, service.store.list_reviews()
            if method == "GET" and path == "/api/recent":
                return HTTPStatus.OK, insights.recent(service.store)
            if method == "GET" and path == "/api/history":
                return HTTPStatus.OK, insights.history(service.store, service.config.github_user,
                                                       self._arg("from"), self._arg("to"),
                                                       self._arg("source") or "all")
            if method == "GET" and path == "/api/quality":
                return HTTPStatus.OK, insights.quality(service.store, self._arg("from"), self._arg("to"))
            if method == "POST" and path == "/api/quality/refresh":
                return HTTPStatus.OK, feedback.collect(service.config, service.store.query, service.store.execute)
            if method == "GET" and path == "/api/daemon":
                return HTTPStatus.OK, daemon_status.snapshot(service.config, service.store)
            if method == "POST" and path == "/api/daemon/pause":
                daemon_status.set_paused(service.store, bool(self._read_json().get("paused")))
                return HTTPStatus.OK, daemon_status.snapshot(service.config, service.store)
            if method == "GET" and path == "/api/rules":
                return HTTPStatus.OK, self._rules()
            if method == "POST" and path == "/api/rules":
                team_rules.create(service.store.query, self._read_json(), self._repos())
                return HTTPStatus.CREATED, self._rules()
            if method == "PATCH" and (match := RULE_ROUTE.match(path)):
                team_rules.update(service.store.query, match.group(1), self._read_json(), self._repos())
                return HTTPStatus.OK, self._rules()
            if method == "DELETE" and (match := RULE_ROUTE.match(path)):
                team_rules.delete(service.store.query, match.group(1))
                return HTTPStatus.OK, self._rules()
            if method == "GET" and path == "/api/notifications":
                return HTTPStatus.OK, notifications.recent(service.store.query, service.store.execute)
            if method == "POST" and path == "/api/notifications/read":
                notifications.mark_all_read(service.store.execute)
                return HTTPStatus.OK, notifications.recent(service.store.query, service.store.execute)
            if method == "GET" and path == "/api/digests":
                return HTTPStatus.OK, service.store.query(
                    "SELECT week, period_start, period_end, created_at, summary FROM digests ORDER BY week DESC")
            if method == "POST" and path == "/api/digests/generate":
                monday, sunday = digest.previous_week(date.today())
                markdown, summary = digest.build(service.store, service.config.github_user, monday, sunday)
                digest.save(service.store, monday, sunday, markdown, summary)
                return HTTPStatus.OK, {"week": digest.week_key(monday)}
            if method == "GET" and (match := DIGEST_ROUTE.match(path)):
                rows = service.store.query("SELECT * FROM digests WHERE week = ?", (match.group(1),))
                if not rows:
                    raise UiError("resumo não encontrado", 404)
                return HTTPStatus.OK, rows[0]
            if method == "GET" and path == "/api/usage":
                return HTTPStatus.OK, insights.usage(service.store, service.config.github_user,
                                                     self._arg("from"), self._arg("to"))
            if method == "POST" and path == "/api/reviews":
                data = self._read_json()
                review_id = service.start_review(data.get("url", ""), data.get("model"),
                                                 data.get("effort"), data.get("max_budget_usd"),
                                                 data.get("since_sha"))
                return HTTPStatus.ACCEPTED, {"id": review_id}
            if method == "GET" and (match := REVIEW_ROUTE.match(path)):
                return HTTPStatus.OK, service.review_detail(int(match.group(1)))
            if method == "GET" and (match := AUTO_REVIEW_ROUTE.match(path)):
                detail = insights.auto_review(service.store, service.config.data_dir / "reports", int(match.group(1)))
                if detail is None:
                    raise UiError("review automático não encontrado", 404)
                return HTTPStatus.OK, detail
            if method == "PATCH" and (match := FINDING_ROUTE.match(path)):
                data = self._read_json()
                return HTTPStatus.OK, service.update_finding(int(match.group(1)), data.get("body"),
                                                             data.get("status"))
            if method == "POST" and (match := PUBLISH_ROUTE.match(path)):
                return HTTPStatus.OK, service.publish(int(match.group(1)))
            raise UiError("rota não encontrada", 404)

    return Handler


def serve(service: ReviewService, port: int, open_browser: bool = True) -> None:
    token = secrets.token_urlsafe(32)
    interrupted = service.store.fail_interrupted()
    if interrupted:
        log.warning("ui: %d review(s) interrompido(s) no último start marcados como erro", interrupted)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(service, token, port))
    url = f"http://127.0.0.1:{port}"
    log.info("interface em %s (Ctrl+C para parar)", url)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
