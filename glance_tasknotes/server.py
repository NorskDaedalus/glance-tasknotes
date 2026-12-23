"""The HTTP side: the widget Glance fetches, the script it loads, and the endpoint that ticks tasks."""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from . import __version__, actions, render
from .dates import today as today_in
from .query import QueryError, parse_query, select
from .settings import SETTINGS_FILE
from .vault import Vault

log = logging.getLogger(__name__)
_STATIC = Path(__file__).with_name("static")
_MAX_BODY = 4096
_LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_KEY_PARAM = re.compile(r"([?&]key=)[^&\s]*")


def _hostname(header: str) -> str:
    """The host part of a Host header, without the port: ``localhost:8787`` -> ``localhost``."""
    host = (header or "").strip().lower()
    if host.startswith("["):
        return host[1 : host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class App:
    def __init__(self, vault: Vault, key: Optional[str] = None, local_only: bool = False):
        self.vault = vault
        self.key = key or None
        # With no key, the only protection is "only this machine can reach it". Insisting on a local Host name
        # also stops a web page from reaching in through DNS rebinding.
        self.local_only = local_only and not self.key
        # Each checkbox carries a signature for exactly its note and occurrence. Only someone who was allowed
        # to load the widget has one, which is what stops other websites from ticking your tasks.
        seed = (self.key or os.urandom(32).hex()).encode()
        self._secret = sha256(b"glance-tasknotes/sign/" + seed).digest()

    def sign(self, path: str, instance: str) -> str:
        return hmac.new(self._secret, f"{path}\0{instance}".encode(), sha256).hexdigest()[:32]

    def verify(self, path: str, instance: str, token: Any) -> bool:
        return isinstance(token, str) and hmac.compare_digest(self.sign(path, instance), token)

    def authorized(self, authorization: str, params: Dict[str, List[str]]) -> bool:
        if not self.key:
            return True
        offered = authorization[7:].strip() if authorization.lower().startswith("bearer ") else None
        if offered is None and params.get("key"):
            offered = params["key"][-1]
        return bool(offered) and hmac.compare_digest(offered.encode(), self.key.encode())

    # -- the widget ---------------------------------------------------------------------------
    def render_widget(self, params: Dict[str, List[str]]) -> Tuple[str, str]:
        """Return (title, html)."""
        title = _CONTROL.sub(" ", (params.get("title") or ["Tasks"])[-1]).strip()[:80] or "Tasks"
        vault = self.vault
        problem = vault.problem()
        if problem:
            return title, render.message("I can’t read your vault", problem)
        cfg, tz = vault.settings(), vault.tz()
        today = today_in(tz)
        try:
            query = parse_query(params, cfg, today)
            hour_cycle = (params.get("hour_cycle") or ["24h"])[-1].strip().lower()
            if hour_cycle not in ("12h", "24h"):
                raise QueryError("“hour_cycle” should be 12h or 24h.")
            meta_words = [w for v in params.get("meta", ["tags,projects"]) for w in v.replace(",", " ").split()]
            if any(w not in ("tags", "projects", "contexts", "none") for w in meta_words):
                raise QueryError("“meta” can list tags, projects, contexts, or be none.")
            group = (params.get("group") or ["day"])[-1].strip().lower()
            if group not in ("day", "none"):
                raise QueryError("“group” should be day or none.")
        except QueryError as exc:
            return title, render.message("Check this widget’s options", str(exc))

        tasks = vault.tasks()
        if not tasks and not cfg.found:
            return title, render.message(
                "No TaskNotes tasks found",
                f"There’s no {SETTINGS_FILE.as_posix()} in {vault.root}, and no notes tagged #{cfg.task_tag}. "
                "Make sure the path is the vault’s root folder and TaskNotes is installed in it.",
            )
        rows = select(tasks, query, cfg, today, tz)
        hidden = max(0, len(rows) - query.limit)
        ctx = render.Context(
            settings=cfg, vault_name=vault.name, today=today, tz=tz, sign=self.sign, hour_cycle=hour_cycle,
            meta=[] if "none" in meta_words else meta_words, headings=group == "day",
        )
        return title, render.widget(rows[: query.limit], hidden, query, ctx)


def _make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"glance-tasknotes/{__version__}"

        def log_message(self, fmt: str, *args: Any) -> None:  # route access logs through logging
            log.debug("%s - %s", self.address_string(), _KEY_PARAM.sub(r"\1***", fmt % args))

        def _host_allowed(self) -> bool:
            return not app.local_only or _hostname(self.headers.get("Host", "")) in _LOCAL_NAMES

        def _refuse_host(self) -> None:
            html = render.message(
                "This address isn’t allowed",
                "The service has no access key, so it only answers to localhost. Set TASKNOTES_GLANCE_KEY (and give "
                "the same key to Glance) to use it under another name.",
            )
            self._send(403, html.encode(), "text/html; charset=utf-8", self._widget_headers("Tasks"))

        # -- plumbing ---------------------------------------------------------------------------
        def _send(self, status: int, body: bytes, content_type: str, headers: Optional[Dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: Dict[str, Any], cors: bool = False) -> None:
            self._send(status, json.dumps(payload).encode(), "application/json; charset=utf-8",
                       self._cors() if cors else None)

        @staticmethod
        def _cors() -> Dict[str, str]:
            return {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type",
                "Access-Control-Allow-Private-Network": "true",
                "Access-Control-Max-Age": "600",
            }

        def _widget_headers(self, title: str) -> Dict[str, str]:
            # Header values travel as latin-1 in http.server; sending UTF-8 bytes through it keeps accents intact.
            return {
                "Widget-Title": title.encode("utf-8").decode("latin-1"),
                "Widget-Content-Type": "html",
            }

        # -- routes -----------------------------------------------------------------------------
        def do_GET(self) -> None:
            if not self._host_allowed():
                return self._refuse_host()
            url = urlsplit(self.path)
            params = parse_qs(url.query, keep_blank_values=False)
            try:
                if url.path == "/widget":
                    if not app.authorized(self.headers.get("Authorization", ""), params):
                        html = render.message("Not authorised", "The access key Glance sent doesn’t match this service’s key.")
                        return self._send(401, html.encode(), "text/html; charset=utf-8", self._widget_headers("Tasks"))
                    title, html = app.render_widget(params)
                    return self._send(200, html.encode(), "text/html; charset=utf-8", self._widget_headers(title))
                if url.path == "/glance-tasknotes.js":
                    body = (_STATIC / "glance-tasknotes.js").read_bytes()
                    return self._send(200, body, "application/javascript; charset=utf-8", {"Cache-Control": "no-cache"})
                if url.path == "/health":
                    ok = app.vault.problem() is None
                    return self._json(200 if ok else 503, {"ok": ok, "version": __version__})
                if url.path == "/":
                    text = "glance-tasknotes is running. Point a Glance extension widget at /widget.\n"
                    return self._send(200, text.encode(), "text/plain; charset=utf-8")
                self._send(404, b"Not found\n", "text/plain; charset=utf-8")
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # never leave Glance with a blank widget
                log.exception("Widget request failed")
                html = render.message("Something went wrong", "The service hit an error; its log has the details.")
                self._send(200, html.encode(), "text/html; charset=utf-8", self._widget_headers("Tasks"))

        do_HEAD = do_GET

        def do_OPTIONS(self) -> None:
            if not self._host_allowed():
                return self._refuse_host()
            self._send(204, b"", "text/plain", self._cors())

        def do_POST(self) -> None:
            if not self._host_allowed():
                return self._json(403, {"ok": False, "error": "This address isn’t allowed."}, cors=True)
            if urlsplit(self.path).path != "/api/complete":
                return self._json(404, {"ok": False, "error": "Not found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > _MAX_BODY:
                    return self._json(413, {"ok": False, "error": "That request is the wrong size."}, cors=True)
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    return self._json(400, {"ok": False, "error": "That request wasn’t understood."}, cors=True)
                path, instance, done = body.get("id"), body.get("instance") or "", body.get("done")
                restore = body.get("restore")
                if not (isinstance(path, str) and isinstance(instance, str) and isinstance(done, bool)):
                    return self._json(400, {"ok": False, "error": "That request wasn’t understood."}, cors=True)
                if not app.verify(path, instance, body.get("token")):
                    return self._json(403, {"ok": False, "error": "This page is out of date. Reload it and try again."}, cors=True)
                result = actions.set_done(app.vault, path, instance, done, restore if isinstance(restore, str) else None)
                self._json(200, result, cors=True)
            except actions.ActionError as exc:
                self._json(exc.status, {"ok": False, "error": exc.message}, cors=True)
            except PermissionError as exc:
                log.error("Can't write to the vault: %s", exc)
                self._json(500, {"ok": False, "error": (
                    "I can’t write to that note (permission denied). If the service runs in Docker, run it as the "
                    "user that owns your vault and mount the vault read-write.")}, cors=True)
            except (ValueError, json.JSONDecodeError):
                self._json(400, {"ok": False, "error": "That request wasn’t understood."}, cors=True)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                log.exception("Updating a task failed")
                self._json(500, {"ok": False, "error": "Something went wrong while saving. The service log has details."}, cors=True)

    return Handler


def make_server(app: App, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), _make_handler(app))
    server.daemon_threads = True
    return server
