"""The voice desktop web service on a live loopback socket (ADR-0010): bind, token, origin, bodies, envelopes."""

from __future__ import annotations

import http.client
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "benchmarks" / "voice"))
sys.path.insert(0, str(_ROOT / "tests"))

from conversation._support import small_fixture  # noqa: E402

from kinocut.client.conversation import ConversationClient  # noqa: E402
from kinocut.contracts.capability import SPEECH_COMPONENT_ORDER, VoiceSessionReport  # noqa: E402
from kinocut.contracts.conversation import TurnResult  # noqa: E402
from kinocut.runtime.protocol import parse_record  # noqa: E402
from kinocut.voice.providers import TtsUtterance  # noqa: E402
from kinocut.web.voice import VoiceDesktopService, serve_voice  # noqa: E402
from kinocut.web.voice.desktop_service import CONTENT_SECURITY_POLICY  # noqa: E402

TURN = {
    "op": "turn",
    "command_id": "c1",
    "epoch": 1,
    "base_revision_id": None,
    "utterance": "remove seconds six through eight",
}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback never goes through a proxy


def call(service: VoiceDesktopService, path: str, *, method: str = "GET", body: bytes | None = None, **headers: str):
    """One request over the live socket; header underscores become dashes (Content_Type -> Content-Type)."""
    request = urllib.request.Request(service.origin + path, data=body, method=method)  # noqa: S310 - loopback only
    for name, value in headers.items():
        request.add_header(name.replace("_", "-"), value)
    try:
        with _OPENER.open(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def authorized(service: VoiceDesktopService, **extra: str) -> dict[str, str]:
    return {"Origin": service.origin, "Authorization": f"Bearer {service.token}", **extra}


def post(service: VoiceDesktopService, path: str, payload: object) -> tuple[int, dict]:
    status, _, body = call(
        service,
        path,
        method="POST",
        body=json.dumps(payload).encode(),
        **authorized(service, Content_Type="application/json"),
    )
    return status, json.loads(body)


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    media, _manifest = small_fixture(tmp_path_factory.mktemp("clip"))
    return Path(media)


@pytest.fixture
def service(clip: Path, tmp_path: Path) -> Iterator[VoiceDesktopService]:
    client = ConversationClient(project_dir=tmp_path / "store", session_id="session:web", strict_profile=False)
    client.open_clip(clip)
    started = VoiceDesktopService(client)
    started.start()
    try:
        yield started
    finally:
        started.stop()


class _FakeTts:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def synthesize(self, utterance_id: str, text: str) -> TtsUtterance:
        self.calls.append(text)
        return TtsUtterance(utterance_id, text, "fake", None, True)


def test_binds_loopback_only(service: VoiceDesktopService) -> None:
    assert service.server is not None
    assert service.server.server_address == ("127.0.0.1", service.port)
    assert service.url == f"http://127.0.0.1:{service.port}/" and service.token not in service.url
    status, _, _ = call(service, "/health")
    assert status == 200


def test_health_needs_no_token_and_leaks_nothing(service: VoiceDesktopService) -> None:
    status, headers, body = call(service, "/health")
    assert (status, body) == (200, b'{"ok":true}')
    assert headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
    assert headers["Cache-Control"] == "no-store" and headers["Referrer-Policy"] == "no-referrer"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert service.token.encode() not in body


def test_foreign_origin_refused(service: VoiceDesktopService) -> None:
    _, _, body = call(service, "/state", **authorized(service))
    before = parse_record(json.loads(body)["record"])
    status, _, body = call(service, "/state", Origin="http://evil.example", Authorization=f"Bearer {service.token}")
    assert (status, json.loads(body)) == (403, {"error": "forbidden_origin"})
    _, _, body = call(service, "/state", **authorized(service))
    assert parse_record(json.loads(body)["record"]) == before


def test_missing_or_wrong_token_refused(service: VoiceDesktopService) -> None:
    status, _, body = call(service, "/state", Origin=service.origin)
    assert (status, json.loads(body)) == (401, {"error": "unauthorized"})
    status, _, body = call(service, "/state", Origin=service.origin, Authorization="Bearer not-the-token")
    assert (status, json.loads(body)) == (401, {"error": "unauthorized"})
    assert service.token.encode() not in body


def test_own_origin_accepted(service: VoiceDesktopService) -> None:
    for origin in (service.origin, f"http://localhost:{service.port}"):
        status, _, body = call(service, "/state", Origin=origin, Authorization=f"Bearer {service.token}")
        assert status == 200
        assert parse_record(json.loads(body)["record"]).session_id == "session:web"
    status, _, body = call(service, "/state", Authorization=f"Bearer {service.token}")  # no Origin at all
    assert (status, json.loads(body)) == (403, {"error": "forbidden_origin"})


def test_command_returns_canonical_envelope(service: VoiceDesktopService) -> None:
    status, result = post(service, "/command", TURN)
    assert status == 200
    turn = parse_record(result["record"])
    assert isinstance(turn, TurnResult)
    assert turn.receipt is not None and turn.receipt.outcome == "committed"
    assert turn.snapshot.active_cut is not None
    assert (turn.snapshot.active_cut.range.start_frame, turn.snapshot.active_cut.range.end_frame) == (144, 192)
    # A taken command id is never re-applied: the replay is refused as command_id_reuse, deterministically,
    # and the revision it produced is untouched.
    _, replay = post(service, "/command", TURN)
    refused = parse_record(replay["record"])
    assert isinstance(refused, TurnResult)
    assert refused.receipt is not None
    assert (refused.receipt.outcome, refused.receipt.rejection_code) == ("rejected", "command_id_reuse")
    assert (refused.snapshot.revision_number, refused.snapshot.active_cut) == (
        turn.snapshot.revision_number,
        turn.snapshot.active_cut,
    )
    assert post(service, "/command", TURN)[1] == replay


def test_events_run_live_loop_and_drop_echo(service: VoiceDesktopService) -> None:
    session = service.client.session
    session.tts = _FakeTts()
    events = [
        {"kind": "final", "text": "remove seconds six through eight", "at": 1.0},
        {"kind": "speech_stopped", "text": "", "at": 3.0},
    ]
    status, result = post(service, "/events", {"events": events})
    assert status == 200
    assert [turn["receipt"]["outcome"] for turn in result["turns"]] == ["committed"]
    assert parse_record(result["state"]).active_cut is not None
    assert len(result["spoken"]) == 1 and result["muted"] is False
    echo = {"kind": "final", "text": result["spoken"][0]["text"], "at": 4.0}
    status, result = post(service, "/events", {"events": [echo, {"kind": "speech_stopped", "text": "", "at": 6.0}]})
    assert status == 200 and result["turns"] == []
    assert session.dropped_echoes == 1


def test_bad_json_and_oversize_refused(service: VoiceDesktopService) -> None:
    status, _, body = call(
        service, "/command", method="POST", body=b"{not json", **authorized(service, Content_Type="application/json")
    )
    assert (status, json.loads(body)) == (400, {"error": "invalid_json"})
    status, _, body = call(
        service,
        "/command",
        method="POST",
        body=b" " * (70 * 1024),
        **authorized(service, Content_Type="application/json"),
    )
    assert (status, json.loads(body)) == (413, {"error": "body_too_large"})
    status, _, body = call(
        service, "/command", method="POST", body=b"{}", **authorized(service, Content_Type="text/plain")
    )
    assert (status, json.loads(body)) == (415, {"error": "unsupported_media_type"})
    status, _, body = call(service, "/command", method="POST", body=b"{}", **authorized(service))
    assert status == 415  # urllib's default form content type is not JSON either
    connection = http.client.HTTPConnection("127.0.0.1", service.port, timeout=10)
    try:
        connection.putrequest("POST", "/command")
        for name, value in authorized(service, Content_Type="application/json").items():
            connection.putheader(name.replace("_", "-"), value)
        connection.endheaders()  # no Content-Length at all
        response = connection.getresponse()
        assert (response.status, json.loads(response.read())) == (411, {"error": "length_required"})
    finally:
        connection.close()


def test_invalid_command_refused(service: VoiceDesktopService) -> None:
    status, body = post(service, "/command", {"op": "nope"})
    assert (status, body) == (400, {"error": "invalid_command"})
    status, body = post(service, "/events", {"events": [{"kind": "shout", "text": "x", "at": 1.0}]})
    assert (status, body) == (400, {"error": "invalid_command"})
    status, body = post(service, "/events", {"events": [{"kind": "final", "text": "x", "at": []}]})
    assert (status, body) == (400, {"error": "invalid_command"})
    status, body = post(service, "/events", [])
    assert (status, body) == (400, {"error": "invalid_command"})


def test_unknown_path_and_method_refused(service: VoiceDesktopService) -> None:
    status, _, body = call(service, "/nope", **authorized(service))
    assert (status, json.loads(body)) == (404, {"error": "not_found"})
    status, headers, body = call(service, "/command", **authorized(service))
    assert (status, json.loads(body)) == (405, {"error": "method_not_allowed"})
    assert headers["Allow"] == "POST"


def test_capabilities_truthful(service: VoiceDesktopService) -> None:
    status, _, body = call(service, "/capabilities", **authorized(service))
    assert status == 200
    report = parse_record(json.loads(body)["record"])
    assert isinstance(report, VoiceSessionReport)
    assert report.offline_ready is False
    assert tuple(component.component for component in report.components) == SPEECH_COMPONENT_ORDER
    asr = next(component for component in report.components if component.component == "asr")
    assert asr.availability == "unavailable"


def test_index_page_policy(service: VoiceDesktopService) -> None:
    status, headers, body = call(service, "/")  # a browser navigation carries neither Origin nor token
    assert (status, headers["Content-Type"]) == (200, "text/html; charset=utf-8")
    assert headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
    assert headers["X-Frame-Options"] == "DENY"
    html = body.decode()
    assert "<title>KinoCut Voice</title>" in html
    assert '<meta http-equiv="Content-Security-Policy"' in html and CONTENT_SECURITY_POLICY[:60] in html
    assert re.findall(r'(?:src|href)="([^"]*)"', html) == ["/app.js"]  # no other host, no favicon fetch
    assert "<form" not in html  # a submitted form would put the token field into a URL
    status, headers, body = call(service, "/app.js")
    assert (status, headers["Content-Type"]) == (200, "application/javascript")
    assert "http://" not in body.decode() and "onerror=" not in html
    status, _, body = call(service, "/", Origin="http://evil.example")
    assert (status, json.loads(body)) == (403, {"error": "forbidden_origin"})


def test_stop_is_idempotent(service: VoiceDesktopService) -> None:
    port = service.port
    service.stop()
    service.stop()
    assert service.server is None
    with pytest.raises(urllib.error.URLError):
        _OPENER.open(f"http://127.0.0.1:{port}/health", timeout=10)


def test_serve_voice_writes_token_file(clip: Path, tmp_path: Path) -> None:
    client = ConversationClient(project_dir=tmp_path / "store", session_id="session:web", strict_profile=False)
    client.open_clip(clip)
    token_path = tmp_path / "run" / "token"
    token_path.parent.mkdir()
    served = serve_voice(client, token_path=token_path)
    try:
        assert token_path.read_bytes() == served.token.encode()
        assert token_path.stat().st_mode & 0o777 == 0o600
        assert served.url == served.origin + "/" and served.token not in served.url
        status, _, _ = call(served, "/state", **authorized(served))
        assert status == 200
    finally:
        served.stop()
