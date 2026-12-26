"""Behavioral tests for native messaging, workload doctor, render control, shorts plan, object matte media, and loopback downloads."""

from __future__ import annotations

import http.server
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

from kinocut import doctor_workload, native_messaging
from kinocut.ai_engine import download as download_mod
from kinocut.errors import MCPVideoError
from kinocut.object_matte import media as matte_media
from kinocut.product import shorts_plan
from kinocut.projectstore import render_control


def _frame(payload: dict) -> bytes:
    raw = json.dumps(payload).encode("utf-8")
    return struct.pack("<I", len(raw)) + raw


def _read_all_frames(buf: io.BytesIO) -> list[dict]:
    buf.seek(0)
    messages: list[dict] = []
    while True:
        msg = native_messaging.read_frame(buf)
        if msg is None:
            return messages
        messages.append(msg)


@pytest.fixture(scope="module")
def tiny_media(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("runtime_services")
    still = root / "still.png"
    Image.new("RGB", (32, 32), color=(90, 140, 220)).save(still)
    video = root / "clip.mp4"
    if shutil.which("ffmpeg") is not None:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=32x32:rate=10:duration=0.4",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=44100:duration=0.4",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(video),
            ],
            check=True,
            timeout=60,
        )
    return {"root": root, "still": still, "video": video}


def test_native_messaging_stdio_roundtrip_and_manifest_cli(
    tiny_media: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reqs = [
        {"id": 1, "action": "ping"},
        {"id": 2, "action": "doctor"},
        {"id": 3, "action": "bogus_action"},
    ]
    if tiny_media["video"].is_file():
        reqs.extend(
            [
                {"id": 4, "action": "info", "params": {"input_path": str(tiny_media["video"])}},
                {
                    "id": 5,
                    "action": "quality_check",
                    "params": {"input_path": str(tiny_media["video"]), "profile": "default"},
                },
                {
                    "id": 6,
                    "action": "review_card",
                    "params": {
                        "input_path": str(tiny_media["video"]),
                        "output_path": str(tmp_path / "card.html"),
                        "frame_count": 2,
                    },
                },
            ]
        )
    in_buf = io.BytesIO(b"".join(_frame(r) for r in reqs))
    out_buf = io.BytesIO()
    assert native_messaging.serve_stdio(in_buf, out_buf) == 0
    replies = {msg["id"]: msg for msg in _read_all_frames(out_buf)}
    assert replies[1]["success"] is True and "protocol" in replies[1]
    assert replies[2]["success"] is True and "summary" in replies[2]
    assert replies[3]["success"] is False and replies[3]["error"]["code"] == "unsupported_action"
    if tiny_media["video"].is_file():
        assert replies[4]["success"] is True and "info" in replies[4]
        assert replies[5]["success"] is True and "report" in replies[5]
        assert replies[6]["success"] is True and (tmp_path / "card.html").is_file()

    assert native_messaging.main(["--install", "--uninstall"]) == 2
    assert native_messaging.main(["--install", "--extension-id", "a" * 32, "--target-dir", str(tmp_path)]) == 0
    install_payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert Path(install_payload["manifest_path"]).is_file()
    assert native_messaging.main(["--uninstall", "--target-dir", str(tmp_path)]) == 0
    capsys.readouterr()


def test_doctor_workload_evaluates_presets_and_plan_without_host_paths(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg not installed")
    for workload in ("repurpose", "subtitles", "offline-transcription", "hardware-export"):
        report = doctor_workload.run_workload_diagnostics(
            workload,
            include_paths=False,
            advertised_encoders={"libx264"},
        )
        assert report["success"] is True and report["workload"] == workload
        assert "encoders" in report and "summary" in report

    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps({"steps": [{"op": "repurpose"}, {"op": "transcribe"}], "encoder": "libx264"}), encoding="utf-8"
    )
    plan_report = doctor_workload.run_workload_diagnostics(
        "plan",
        plan_path=str(plan),
        include_paths=False,
        advertised_encoders={"libx264"},
    )
    assert plan_report["success"] is True and "libx264" in plan_report["encoders"]["usable"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX session semantics required")
def test_render_control_tracks_live_and_stopped_session_groups() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert render_control.group_quiescent(proc.pid) is False
    finally:
        proc.terminate()
        proc.wait(timeout=5)
    assert render_control.group_quiescent(proc.pid) is True
    assert render_control.stop_runner_group(proc.pid, lambda: False) == "stopped"
    assert render_control.stop_runner_group(os.getpid(), lambda: True) == "identity_unverified"

    before_threads = set(threading.enumerate())
    with render_control.watch_runner_stop(lambda: False):
        assert any(t.name == "kinocut-render-stop" for t in threading.enumerate())
    assert set(threading.enumerate()) - before_threads == set()


def test_shorts_plan_create_save_load_roundtrip(tiny_media: dict[str, Path], tmp_path: Path) -> None:
    if not tiny_media["video"].is_file():
        pytest.skip("FFmpeg not installed")
    out_dir = tmp_path / "shorts"
    plan = shorts_plan.create_shorts_plan(
        str(tiny_media["video"]),
        output_dir=str(out_dir),
        project_dir=str(tmp_path),
        platforms=["youtube-shorts"],
    )
    shorts_plan.save_shorts_plan(plan)
    loaded = shorts_plan.load_shorts_plan(str(out_dir))
    payload = shorts_plan.shorts_plan_payload(loaded, include_plan_path=False)
    assert loaded.job_id == plan.job_id
    assert "plan_path" not in payload and payload["platforms"] == ["youtube-shorts"]


def test_object_matte_media_reads_still_and_video_frames(tiny_media: dict[str, Path]) -> None:
    still = str(tiny_media["still"])
    assert matte_media.is_still(still) is True
    img = matte_media.load_still(still)
    assert img.size == (32, 32)
    mask = Image.new("L", (16, 16), color=200)
    assert matte_media.apply_alpha(img, mask, invert=False).getpixel((0, 0))[3] == 200
    assert matte_media.apply_alpha(img, mask, invert=True).getpixel((0, 0))[3] == 55
    assert next(iter(matte_media.iter_source_frames(still))).size == (32, 32)

    if tiny_media["video"].is_file():
        video = str(tiny_media["video"])
        assert matte_media.is_still(video) is False
        fps, frames, width, height = matte_media.refuse_overlong_video(video)
        assert fps > 0 and frames >= 1 and (width, height) == (32, 32)
        matte_media.refuse_scratch(width, height, frames, False, str(tiny_media["root"]))
        decoded = list(matte_media.iter_source_frames(video))
        assert len(decoded) == frames and all(frame.size == (32, 32) for frame in decoded)


def test_download_blocks_ssrf_and_streams_over_real_loopback_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for bad in (
        "http://127.0.0.1/a.mp4",
        "http://[::1]/a.mp4",
        "http://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
        "http://example.com/a\n.mp4",
    ):
        assert download_mod._is_safe_url(bad) is False
        with pytest.raises(MCPVideoError) as exc:
            download_mod._download_direct_url(bad, str(tmp_path))
        assert exc.value.code == "ssrf_blocked"

    body = b"0123456789abcdef" * 4

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(download_mod, "_is_blocked_ip", lambda _ip: False)
        saved = download_mod._download_direct_url(f"http://127.0.0.1:{port}/clip.mp4", str(tmp_path))
        assert Path(saved).read_bytes() == body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
