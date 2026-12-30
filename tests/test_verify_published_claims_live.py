from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

import scripts.verify_published_claims_live as live


def test_all_four_official_providers_must_match(monkeypatch) -> None:
    probes = (
        ("pypi", lambda: ("1.15.1", "")),
        ("npm", lambda: ("1.15.1", "")),
        ("github_release", lambda: ("1.15.0", "")),
        ("mcp_registry", lambda: (None, "timeout")),
    )
    monkeypatch.setattr(live, "PROVIDERS", probes)
    assert live.verify_claim("1.15.1") == [
        "github_release: expected 1.15.1, got 1.15.0",
        "mcp_registry: timeout",
    ]


def test_provider_schema_is_fail_closed(monkeypatch) -> None:
    monkeypatch.setattr(live, "_get_json", lambda url: (200, {"wrong": {}}, ""))
    assert live.pypi_latest() == (None, "unexpected response schema")
    assert live.npm_latest() == (None, "unexpected response schema")
    assert live.github_latest_release() == (None, "unexpected response schema")
    assert live.mcp_registry_latest() == (None, "unexpected response schema")


@pytest.mark.parametrize(
    ("probe", "body", "url_fragment"),
    [
        (live.pypi_latest, {"info": {"version": "1.15.1"}}, "pypi.org/pypi/kinocut/json"),
        (
            live.mcp_registry_latest,
            {"server": {"version": "1.15.1"}},
            "servers/tech.kyanitelabs%2Fkinocut/versions/latest",
        ),
    ],
)
def test_provider_happy_schemas_and_urls(monkeypatch, probe, body, url_fragment) -> None:
    observed = []

    def get_json(url):
        observed.append(url)
        return 200, body, ""

    monkeypatch.setattr(live, "_get_json", get_json)
    assert probe() == ("1.15.1", "")
    assert url_fragment in observed[0]


class _Response:
    status = 200

    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.body[:limit]


def test_get_json_applies_timeout_and_response_cap(monkeypatch) -> None:
    observed = {}

    def open_ok(request, timeout):
        observed["timeout"] = timeout
        return _Response(b"x" * (live.MAX_RESPONSE_BYTES + 1))

    monkeypatch.setattr(live.urllib.request, "urlopen", open_ok)
    assert live._get_json("https://example.invalid")[2] == "response exceeded byte limit"
    assert observed["timeout"] == live.TIMEOUT

    monkeypatch.setattr(
        live.urllib.request,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(TimeoutError("slow")),
    )
    status, body, error = live._get_json("https://example.invalid")
    assert (status, body) == (0, None)
    assert "slow" in error

    monkeypatch.setattr(
        live.urllib.request,
        "urlopen",
        lambda request, timeout: (_ for _ in ()).throw(HTTPError(request.full_url, 503, "unavailable", {}, None)),
    )
    assert live._get_json("https://example.invalid") == (503, None, "HTTP 503")


@pytest.mark.parametrize(
    ("probes", "expected"),
    [(("1.15.1", ""), 0), (("1.15.0", ""), 1)],
)
def test_main_requires_all_provider_results(monkeypatch, tmp_path: Path, probes, expected: int) -> None:
    claims = tmp_path / "claims.json"
    claims.write_text(json.dumps({"published_version": "1.15.1"}), encoding="utf-8")
    monkeypatch.setattr(live, "PROVIDERS", tuple((name, lambda result=probes: result) for name in ("a", "b", "c", "d")))
    assert live.main(["--claims", str(claims)]) == expected


def test_settle_window_reprobes_only_lagging_providers(monkeypatch) -> None:
    calls = {"pypi": 0, "npm": 0}
    npm_versions = iter(["1.16.5", "1.16.5", "2.0.0"])

    def pypi():
        calls["pypi"] += 1
        return "2.0.0", ""

    def npm():
        calls["npm"] += 1
        return next(npm_versions), ""

    now = [0.0]
    monkeypatch.setattr(live, "PROVIDERS", (("pypi", pypi), ("npm", npm)))
    failures = live.verify_claim(
        "2.0.0", settle_seconds=60, interval=15, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0]
    )
    assert failures == []
    assert calls == {"pypi": 1, "npm": 3}


def test_settle_window_still_fails_closed_after_deadline(monkeypatch) -> None:
    now = [0.0]
    monkeypatch.setattr(live, "PROVIDERS", (("npm", lambda: ("1.16.5", "")),))
    failures = live.verify_claim(
        "2.0.0", settle_seconds=30, interval=15, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0]
    )
    assert failures == ["npm: expected 2.0.0, got 1.16.5"]
    assert now[0] == 30


def test_github_token_is_sent_only_to_the_github_api(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    assert live._headers("https://api.github.com/repos/o/r/releases/latest")["Authorization"] == "Bearer t0ken"
    assert "Authorization" not in live._headers("https://pypi.org/pypi/kinocut/json")
    assert "Authorization" not in live._headers("https://api.github.com.evil.example/x")
    monkeypatch.delenv("GITHUB_TOKEN")
    assert "Authorization" not in live._headers("https://api.github.com/repos/o/r/releases/latest")


def test_verify_pages_surface_happy_and_failure_modes(monkeypatch) -> None:
    good_catalog = {
        "linkset": [
            {
                "anchor": "https://kinocut.dev/",
                "service-desc": [
                    {"href": "https://kinocut.dev/llms.txt"},
                    {"href": "https://kyanitelabs.github.io/kinocut/server.json"},
                ],
                "service-doc": [
                    {"href": "https://kyanitelabs.github.io/kinocut/llms-full.txt"},
                    {"href": "https://github.com/KyaniteLabs/kinocut#readme"},
                ],
            }
        ]
    }
    monkeypatch.setattr(live, "site_llms_has_version", lambda v, url="": (v, ""))

    def _ok_json(url: str):
        if url.endswith("/server.json"):
            return 200, {"version": "2.6.0"}, ""
        if url.endswith("/.well-known/mcp.json"):
            return 200, {"name": "tech.kyanitelabs/kinocut"}, ""
        if url.endswith("/.well-known/api-catalog"):
            return 200, good_catalog, ""
        if url.endswith("/downloads/latest.json"):
            return 200, {"version": "2.6.0"}, ""
        raise AssertionError(url)

    monkeypatch.setattr(live, "_get_json", _ok_json)
    monkeypatch.setattr(live, "_check_http_ok", lambda url, method="HEAD": (True, "HTTP 200"))
    assert live.verify_pages_surface("2.6.0") == []

    # Missing .well-known/mcp.json fails closed.
    monkeypatch.setattr(
        live,
        "_get_json",
        lambda url: (404, None, "HTTP 404") if url.endswith("/mcp.json") else _ok_json(url),
    )
    assert any("pages_mcp_json" in msg for msg in live.verify_pages_surface("2.6.0"))

    # Stale server.json fails closed.
    monkeypatch.setattr(
        live,
        "_get_json",
        lambda url: (200, {"version": "2.5.0"}, "") if url.endswith("/server.json") else _ok_json(url),
    )
    assert any("pages_server_json" in msg and "2.5.0" in msg for msg in live.verify_pages_surface("2.6.0"))

    # Dead owned api-catalog href fails closed.
    monkeypatch.setattr(live, "_get_json", _ok_json)
    monkeypatch.setattr(
        live,
        "_check_http_ok",
        lambda url, method="HEAD": (False, "HTTP 404") if "llms-full.txt" in url else (True, "HTTP 200"),
    )
    assert any("pages_api_catalog" in msg and "llms-full.txt" in msg for msg in live.verify_pages_surface("2.6.0"))

    # Absent latest.json (404) is tolerated while the transition ships.
    monkeypatch.setattr(live, "_check_http_ok", lambda url, method="HEAD": (True, "HTTP 200"))
    monkeypatch.setattr(
        live,
        "_get_json",
        lambda url: (404, None, "HTTP 404") if url.endswith("/downloads/latest.json") else _ok_json(url),
    )
    assert live.verify_pages_surface("2.6.0") == []

    # Stale latest.json fails closed.
    monkeypatch.setattr(
        live,
        "_get_json",
        lambda url: (200, {"version": "2.5.0"}, "") if url.endswith("/downloads/latest.json") else _ok_json(url),
    )
    assert any("pages_chrome_zip" in msg and "2.5.0" in msg for msg in live.verify_pages_surface("2.6.0"))


def test_verify_pages_surface_settle_window_and_cli_flag(monkeypatch, tmp_path: Path) -> None:
    calls: list[set[str] | None] = []
    now = [0.0]

    def _probe(claimed: str, base_url: str, *, only: set[str] | None = None) -> dict[str, str]:
        calls.append(only)
        return {} if len(calls) >= 2 else {"pages_mcp_json": "pages_mcp_json: HTTP 404"}

    monkeypatch.setattr(live, "_probe_pages_checks", _probe)
    assert (
        live.verify_pages_surface(
            "2.6.0",
            settle_seconds=30,
            interval=15,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            clock=lambda: now[0],
        )
        == []
    )
    assert calls == [None, {"pages_mcp_json"}]
    assert now[0] == 15

    claims = tmp_path / "claims.json"
    claims.write_text(json.dumps({"published_version": "2.6.0"}), encoding="utf-8")
    monkeypatch.setattr(live, "PROVIDERS", (("pypi", lambda: ("2.6.0", "")),))
    monkeypatch.setattr(live, "verify_pages_surface", lambda claimed, settle_seconds=0: ["pages_mcp_json: HTTP 404"])
    assert live.main(["--claims", str(claims), "--check-pages"]) == 1
