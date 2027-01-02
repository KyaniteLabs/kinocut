"""The KinoCut voice desktop web service (V03, KLH-281): a loopback-only surface over one open
:class:`~kinocut.client.conversation.ConversationClient`. The transport rules follow ADR-0010 and are the
contract the Security seat reviews:

* **Bind.** ``127.0.0.1`` only, never ``0.0.0.0``; there is no host parameter anywhere. The OS picks the
  port unless :meth:`VoiceDesktopService.start` is given one.
* **Token.** One per service instance (``secrets.token_urlsafe(32)``), carried only as
  ``Authorization: Bearer <token>`` and compared with ``hmac.compare_digest``. It never travels in a URL
  and is never written into a response body or a log line. ``GET /health`` needs no token. ``GET /`` and
  ``GET /app.js`` are the public static page (a browser navigation cannot carry an Authorization
  header) and hold no secret.
* **Origin.** Every API route also requires an ``Origin`` equal to the service's own origin
  (``http://127.0.0.1:PORT``; ``http://localhost:PORT`` on the same port is accepted). The Origin check
  runs first: any other Origin is ``403 forbidden_origin``; a missing or wrong token is
  ``401 unauthorized``. A foreign Origin is refused on the static routes too.
* **Bodies.** POST bodies are JSON: ``Content-Type: application/json`` (else ``415``), one valid
  ``Content-Length`` (else ``411``; chunked bodies are not accepted), at most 64 KiB (else ``413``),
  well-formed JSON (else ``400 invalid_json``). Errors are ``{"error": "<closed code>"}``; the token and
  exception text are never echoed.
* **Headers.** Every response carries ``Cache-Control: no-store``, ``Referrer-Policy: no-referrer``,
  ``X-Content-Type-Options: nosniff``, ``X-Frame-Options: DENY`` and the page's CSP. Nothing is logged: a
  client that puts a secret into a URL must not find it in a log.

Routes: ``GET /`` (the page), ``GET /app.js``, ``GET /health`` (body exactly ``{"ok":true}``),
``POST /events`` (ASR events to turns through the live loop), ``POST /command`` (one adapter command to one
canonical envelope), ``GET /state``, ``GET /capabilities``. Unknown paths are ``404 not_found``; a known
path with the wrong method is ``405 method_not_allowed`` with an ``Allow`` header.

The live loop runs on the browser's clock: every event carries ``at`` in seconds since Start, each event is
fed and ticked at the batch's latest time, and a batch that ends with ``speech_stopped`` completes the
finalizer's quiet window in the same request (the browser only reports that speech stopped after its
recogniser already observed the pause), so the turn is answered to the request that ended it. All session
access is serialized under one lock: the server is threaded, the session is not.
"""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
import re
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from kinocut.client.conversation import ConversationClient
from kinocut.contracts.conversation import TurnResult
from kinocut.errors import MCPVideoError
from kinocut.runtime.protocol import envelope_bytes
from kinocut.voice.providers import AsrEvent, EspeakTts
from kinocut.voice.session import ConversationCommandError

HOST = "127.0.0.1"  # the only address this module can bind; it is never a parameter
MAX_BODY_BYTES = 64 * 1024
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; connect-src 'self'; media-src 'self'; style-src 'self'"
)
_AUTH_HEADER = "Authorization"
_JSON = "application/json"

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_DRAIN_BYTES = 1024 * 1024  # the most a refused POST body is read and discarded, so the peer sees the refusal
_ROUTES: dict[str, frozenset[str]] = {
    "/": frozenset({"GET"}),
    "/app.js": frozenset({"GET"}),
    "/favicon.ico": frozenset({"GET"}),  # browsers request it on navigation; answered empty, no console error
    "/health": frozenset({"GET"}),
    "/events": frozenset({"POST"}),
    "/command": frozenset({"POST"}),
    "/state": frozenset({"GET"}),
    "/capabilities": frozenset({"GET"}),
}
_STATIC: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript"),
}
_PUBLIC_ROUTES = frozenset({"/health", "/", "/app.js", "/favicon.ico"})  # no token
_EVENT_KINDS = frozenset({"speech_started", "partial", "final", "speech_stopped"})
_DIGITS = re.compile(r"[0-9]{1,10}")
_PUBLIC_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_PROTOCOL_CODES: dict[int, str] = {
    400: "bad_request",
    404: "not_found",
    405: "method_not_allowed",
    408: "request_timeout",
    411: "length_required",
    413: "body_too_large",
    414: "uri_too_long",
    431: "headers_too_large",
    501: "method_not_allowed",
    505: "http_version_unsupported",
}

_logger = logging.getLogger(__name__)


def _error_body(code: str) -> bytes:
    return json.dumps({"error": code}, separators=(",", ":")).encode("utf-8")


def _json(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def _public_code(code: str) -> str:
    """A ``MCPVideoError`` code is published only when it is a plain closed-vocabulary identifier."""
    return code if isinstance(code, str) and _PUBLIC_CODE.fullmatch(code) else "error"


def _reject_constant(name: str) -> None:
    raise ValueError(f"JSON constants are not allowed: {name}")


def _quiet_window_end(now: float, window: float) -> float:
    """The first instant that compares as ``window`` after ``now`` (``3.8 - 3.0 < 0.8`` in binary)."""
    end = now + window
    while end - now < window:
        end = math.nextafter(end, math.inf)
    return end


def _event_batch(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or set(payload) - {"events"}:
        raise ValueError("an events body carries only an events list")
    events = payload.get("events")
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    for item in events:
        kind = item.get("kind") if isinstance(item, dict) else None
        if not isinstance(kind, str) or kind not in _EVENT_KINDS:
            raise ValueError("an event is an object with a known kind")
    return events


def _write_token(path: str | os.PathLike[str], token: str) -> None:
    """The token file is created with mode 0600 and never follows a symlink; its directory is the caller's."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)  # a pre-existing file may have been broader
        os.write(fd, token.encode("ascii"))
    finally:
        os.close(fd)


class VoiceDesktopService:
    """One open conversation client served to a browser on the same host."""

    def __init__(self, client: ConversationClient) -> None:
        self._client = client
        self._lock = threading.Lock()
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self.token = secrets.token_urlsafe(32)
        self.port = 0
        session = client.session
        # The browser is a live microphone: a transcript repeating what the speaker just said is echo,
        # and the spoken lines need a voice when the host has one.
        session.echo = True
        if session.tts is None:
            espeak = EspeakTts()
            if espeak.available:
                session.tts = espeak

    @property
    def client(self) -> ConversationClient:
        return self._client

    @property
    def origin(self) -> str:
        return f"http://{HOST}:{self.port}"

    @property
    def url(self) -> str:
        return f"{self.origin}/"

    @property
    def server(self) -> _Server | None:
        return self._server

    def accepts_origin(self, origin: str) -> bool:
        return origin in {self.origin, f"http://localhost:{self.port}"}

    def authorized(self, header: str | None) -> bool:
        """Constant-time check of the bearer header; a non-ASCII header is simply not the token."""
        given = (header or "").strip()
        return given.isascii() and hmac.compare_digest(given, f"Bearer {self.token}")

    def start(self, *, port: int = 0) -> tuple[str, int, str]:
        """Serve on ``127.0.0.1`` (port 0 lets the OS choose) from a daemon thread; returns origin, port, token."""
        if self._server is not None:
            raise RuntimeError("the service is already started")
        server = _Server((HOST, port), _Handler)
        server.service = self
        self._thread = threading.Thread(target=server.serve_forever, name="kinocut-voice-desktop", daemon=True)
        self._server = server
        self.port = server.server_address[1]
        self._thread.start()
        return self.origin, self.port, self.token

    def stop(self) -> None:
        """Stop serving and release the port; calling it again is a no-op."""
        server, thread = self._server, self._thread
        if server is None:
            return
        self._server = self._thread = None
        server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(timeout=5.0)

    def events(self, payload: object) -> dict[str, Any]:
        """One batch of ASR events -> the turns it closed, the spoken lines, the mute flag and the state."""
        batch = _event_batch(payload)
        session = self._client.session
        turns: list[TurnResult] = []
        with self._lock:
            now = 0.0
            for item in batch:
                try:
                    event = AsrEvent.from_dict(item)
                except TypeError as exc:  # a JSON list or object where a scalar belongs
                    raise ValueError("an event field has the wrong type") from exc
                if not math.isfinite(event.at):
                    raise ValueError("an event time is finite")
                now = max(now, event.at)
                turns += session.feed(event)
                turns += session.tick(now)
            if batch[-1]["kind"] == "speech_stopped":
                turns += session.tick(_quiet_window_end(now, session.config.end_of_utterance_s))
            return {
                "turns": [turn.model_dump(mode="json") for turn in turns],
                "spoken": [
                    {"utterance_id": u.utterance_id, "text": u.text, "audio_path": u.audio_path} for u in session.spoken
                ],
                "muted": bool(session.muted),
                "state": envelope_bytes(session.state()).decode(),
            }

    def command(self, payload: object) -> dict[str, Any]:
        """One adapter command -> its canonical envelope string."""
        with self._lock:
            record = self._client.session.run_command(payload)
        return {"record": envelope_bytes(record).decode()}

    def state_record(self) -> dict[str, Any]:
        with self._lock:
            return {"record": envelope_bytes(self._client.session.state()).decode()}

    def capabilities_record(self) -> dict[str, Any]:
        return {"record": ConversationClient.capability_bytes().decode()}


class _Server(ThreadingHTTPServer):
    """The loopback listener; every handler reads ``service`` from it."""

    daemon_threads = True  # a stuck connection never blocks stop()
    service: VoiceDesktopService


class _Handler(BaseHTTPRequestHandler):
    """Transport only: policy lives in :class:`VoiceDesktopService`; nothing here touches the session directly."""

    protocol_version = "HTTP/1.1"
    timeout = 10  # a stalled peer never pins a handler thread

    @property
    def service(self) -> VoiceDesktopService:
        return cast("_Server", self.server).service

    def version_string(self) -> str:
        return "kinocut-voice"

    def log_message(self, template: str, *args: object) -> None:
        return None  # never log request lines: a client may have put a secret in one

    def _handle(self) -> None:
        try:
            status, body, content_type, allow = self._respond()
        except (ConversationCommandError, ValueError):
            status, body, content_type, allow = 400, _error_body("invalid_command"), _JSON, None
        except MCPVideoError as exc:
            status, body, content_type, allow = 400, _error_body(_public_code(exc.code)), _JSON, None
        except Exception:
            _logger.exception("kinocut voice desktop: a request failed")  # the traceback never holds the token
            status, body, content_type, allow = 500, _error_body("internal_error"), _JSON, None
        try:
            self._send(status, body, content_type, allow)
        except OSError:
            self.close_connection = True  # the peer is gone

    def _respond(self) -> tuple[int, bytes, str, str | None]:
        path = urlsplit(self.path).path
        service = self.service
        methods = _ROUTES.get(path)
        if path == "/health":
            return (
                (200, b'{"ok":true}', _JSON, None)
                if self.command == "GET"
                else self._refuse(405, "method_not_allowed", methods)
            )
        if path == "/favicon.ico":
            return (
                (204, b"", _JSON, None) if self.command == "GET" else self._refuse(405, "method_not_allowed", methods)
            )
        origin = (self.headers.get("Origin") or "").strip()
        if origin and not service.accepts_origin(origin):
            return self._refuse(403, "forbidden_origin")
        if path not in _PUBLIC_ROUTES:
            if not origin:
                return self._refuse(403, "forbidden_origin")
            if not service.authorized(self.headers.get(_AUTH_HEADER)):
                return self._refuse(401, "unauthorized")
        if methods is None:
            return 404, _error_body("not_found"), _JSON, None
        if self.command not in methods:
            return self._refuse(405, "method_not_allowed", methods)
        if path in _STATIC:
            return self._static(path)
        if self.command == "POST":
            return self._post(path)
        record = service.state_record() if path == "/state" else service.capabilities_record()
        return 200, _json(record), _JSON, None

    def _static(self, path: str) -> tuple[int, bytes, str, None]:
        name, content_type = _STATIC[path]
        try:
            body = (_STATIC_DIR / name).read_bytes()  # a fixed name: no request input reaches the path
        except OSError:
            return 500, _error_body("static_missing"), _JSON, None
        return 200, body, content_type, None

    def _post(self, path: str) -> tuple[int, bytes, str, str | None]:
        media = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if media != "application/json":
            return self._refuse(415, "unsupported_media_type")
        length = self._content_length()
        if self.headers.get("Transfer-Encoding") or length is None:
            return self._refuse(411, "length_required")
        if length > MAX_BODY_BYTES:
            return self._refuse(413, "body_too_large")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
            return 400, _error_body("invalid_json"), _JSON, None
        service = self.service
        result = service.events(payload) if path == "/events" else service.command(payload)
        return 200, _json(result), _JSON, None

    def _content_length(self) -> int | None:
        """The one declared body length, or None when the request does not carry exactly one plain number."""
        values = self.headers.get_all("Content-Length") or []
        if len(values) != 1 or not _DIGITS.fullmatch(values[0].strip()):
            return None
        return int(values[0])

    def _refuse(
        self, status: int, code: str, allow: frozenset[str] | None = None
    ) -> tuple[int, bytes, str, str | None]:
        self._drain()
        return status, _error_body(code), _JSON, ", ".join(sorted(allow)) if allow else None

    def _drain(self) -> None:
        """Read and discard a refused body (bounded) so the peer reads the refusal instead of a reset."""
        length = self._content_length()
        if self.command != "POST" or length is None or self.headers.get("Transfer-Encoding"):
            return
        remaining = min(length, _DRAIN_BYTES)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                return
            remaining -= len(chunk)

    def _send(self, status: int, body: bytes, content_type: str, allow: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        if allow:
            self.send_header("Allow", allow)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def handle_expect_100(self) -> bool:
        """Refuse an oversized body before the peer sends it."""
        length = self._content_length()
        if length is not None and length > MAX_BODY_BYTES:
            self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return False
        return super().handle_expect_100()

    def send_error(self, code: int | HTTPStatus, message: str | None = None, explain: str | None = None) -> None:
        """Protocol failures get the same JSON and headers; the base error page would echo the reason."""
        status = int(code)
        try:
            fallback = "bad_request" if status < 500 else "internal_error"
            self._send(status, _error_body(_PROTOCOL_CODES.get(status, fallback)), _JSON)
        except OSError:
            self.close_connection = True

    do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = do_CONNECT = _handle


def serve_voice(
    client: ConversationClient,
    *,
    port: int = 0,
    token_path: str | os.PathLike[str] | None = None,
) -> VoiceDesktopService:
    """Start the desktop service for an open client; with ``token_path`` the token is written there as 0600."""
    service = VoiceDesktopService(client)
    try:
        service.start(port=port)
        if token_path is not None:
            _write_token(token_path, service.token)
    except BaseException:
        service.stop()
        raise
    return service


__all__ = ["HOST", "VoiceDesktopService", "serve_voice"]
