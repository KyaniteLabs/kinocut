"""Unit tests for scripts/publish_chrome_webstore.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "publish_chrome_webstore", ROOT / "scripts" / "publish_chrome_webstore.py"
)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class _FakeResp:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeResp:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_publish_archive_succeeds(tmp_path: Path) -> None:
    archive = tmp_path / "kinocut-chrome-companion-2.6.1.zip"
    archive.write_bytes(b"PK-fake-zip")
    calls: list[tuple[str, str]] = []

    def fake_open(req, timeout=30):
        calls.append((req.method, req.full_url))
        if "oauth2" in req.full_url:
            return _FakeResp({"access_token": "tok"})
        if "/upload/" in req.full_url:
            return _FakeResp({"uploadState": "SUCCESS"})
        return _FakeResp({"status": ["OK"]})

    res = MOD.publish_archive(
        archive,
        extension_id="ext123",
        client_id="cid",
        client_secret="csec",  # noqa: S106 - unit test fixture
        refresh_token="rtok",  # noqa: S106 - unit test fixture
        opener=fake_open,
    )
    assert res == {"status": ["OK"]}
    assert [m for m, _u in calls] == ["POST", "PUT", "POST"]


def test_publish_archive_rejects_failed_upload(tmp_path: Path) -> None:
    archive = tmp_path / "kinocut-chrome-companion-2.6.1.zip"
    archive.write_bytes(b"PK-fake-zip")

    def fake_open(req, timeout=30):
        if "oauth2" in req.full_url:
            return _FakeResp({"access_token": "tok"})
        return _FakeResp({"uploadState": "FAILURE"})

    with pytest.raises(RuntimeError, match="FAILURE"):
        MOD.publish_archive(
            archive,
            extension_id="ext123",
            client_id="cid",
            client_secret="csec",  # noqa: S106 - unit test fixture
            refresh_token="rtok",  # noqa: S106 - unit test fixture
            opener=fake_open,
        )
