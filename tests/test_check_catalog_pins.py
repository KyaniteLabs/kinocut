"""Tests for scripts/check_catalog_pins.py (Contents API auth, 403/429 handling, Homebrew URL)."""

from __future__ import annotations

import importlib.util
import io
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CATALOG = _load("check_catalog_pins", ROOT / "scripts" / "check_catalog_pins.py")
BREW = _load("generate_homebrew_formula", ROOT / "scripts" / "generate_homebrew_formula.py")


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._buf = io.BytesIO(body)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_pins_in_parses_generated_homebrew_formula_without_version_line() -> None:
    formula = BREW.render_formula(version="2.6.1", sha256="a" * 64)
    assert 'version "' not in formula
    assert CATALOG.pins_in(formula) == {"2.6.1"}


def test_github_contents_api_sends_bearer_token_and_raw_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setenv("GITHUB_TOKEN", "tok-test")

    def fake_open(req, timeout=30):
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        if "homebrew-tap" in req.full_url:
            return _FakeResponse(BREW.render_formula(version="2.6.1", sha256="a" * 64).encode("utf-8"))
        return _FakeResponse(b"install: uvx kinocut==2.6.1\n")

    rc = CATALOG.main(["--latest", "2.6.1", "--external-advisory"], opener=fake_open)
    assert rc == 0
    assert seen
    for url, headers in seen:
        assert url.startswith("https://api.github.com/repos/")
        assert headers["authorization"] == "Bearer tok-test"
        assert headers["accept"] == "application/vnd.github.raw"


def test_rate_limit_429_reports_clean_stale_line_without_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    def fake_open(req, timeout=30):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)  # type: ignore[arg-type]

    rc = CATALOG.main(["--latest", "2.6.1", "--external-advisory"], opener=fake_open)
    out = capsys.readouterr().out
    assert rc == 1
    assert "stale (HTTP 429" in out
    assert "ADVISORY Hermes Agent catalog: stale (HTTP 429" in out
