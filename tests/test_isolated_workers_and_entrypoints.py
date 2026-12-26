"""Behavioral tests for isolated workers, entrypoints, and compatibility facades."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from array import array
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import hyperframes_ops, hyperframes_preview_lifecycle, process_guardian
from kinocut.hyperframes import compositions as hf_compositions
from kinocut.hyperframes import ops as hf_ops
from kinocut.hyperframes import pipeline as hf_pipeline
from kinocut.hyperframes import preview as hf_preview
from kinocut.music_grid import __main__ as music_grid_main
from kinocut_sound.mix._errors import MixError
from kinocut_sound.mix._wav import pcm_to_wav
from kinocut_sound.public import asr_worker, mix_worker
from kinocut_sound.public.adapters import _minimal_plan
from kinocut_sound.public.mix_files import open_root, require_safe_filesystem
from kinocut_sound.timeline import Cue, CueKind, Timeline


class _GuardianExit(BaseException):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def test_hyperframes_legacy_facades_reexport_canonical_symbols() -> None:
    assert hyperframes_ops.render is hf_ops.render
    assert hyperframes_ops.compositions is hf_compositions.compositions
    assert hyperframes_ops.render_and_post is hf_pipeline.render_and_post
    assert hyperframes_preview_lifecycle.stop_preview is hf_preview.stop_preview
    assert hyperframes_preview_lifecycle.stop_all_previews is hf_preview.stop_all_previews
    assert hyperframes_preview_lifecycle.release_preview is hf_preview.release_preview


def test_music_grid_cli_passes_on_beat_and_fails_off_beat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    on_beat = tmp_path / "on_beat.json"
    on_beat.write_text(json.dumps([{"name": "hit", "time": "0.5s"}]), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["music_grid", str(on_beat), "--bpm", "120"])
    assert music_grid_main.main() == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True

    off_beat = tmp_path / "off_beat.json"
    off_beat.write_text(json.dumps([{"name": "miss", "time": "0.33s"}]), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["music_grid", str(off_beat), "--bpm", "120"])
    assert music_grid_main.main() == 1
    assert json.loads(capsys.readouterr().out)["passed"] is False


@pytest.mark.skipif(os.name != "posix", reason="POSIX pipe semantics required")
def test_process_guardian_alive_protocol_guards_and_nonretaining_exec(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_fd, write_fd = os.pipe()
    try:
        assert process_guardian._alive(read_fd) is True
        os.close(write_fd)
        write_fd = -1
        assert process_guardian._alive(read_fd) is False
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)

    exit_codes: list[int] = []
    killed_groups: list[tuple[int, int]] = []
    main_thread = threading.main_thread()

    def fake_exit(code: int) -> None:
        if threading.current_thread() is main_thread:
            exit_codes.append(code)
            raise _GuardianExit(code)

    monkeypatch.setattr(os, "_exit", fake_exit)
    monkeypatch.setattr(os, "getpgrp", os.getpid)
    monkeypatch.setattr(os, "getppid", lambda: 999999)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: killed_groups.append((pgid, sig)))

    with pytest.raises(_GuardianExit):
        process_guardian._native_exit(0)
    assert exit_codes[-1] == 0

    orig_popen = subprocess.Popen
    monkeypatch.setattr(
        process_guardian.subprocess,
        "Popen",
        lambda cmd, **kw: orig_popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            pass_fds=kw.get("pass_fds", ()),
        ),
    )

    def run_main(argv: list[str]) -> tuple[int, bytes]:
        exit_codes.clear()
        before_threads = set(threading.enumerate())
        alive_r, alive_w = os.pipe()
        err_r, err_w = os.pipe()
        monkeypatch.setattr(
            sys,
            "argv",
            ["guardian", "999999", str(alive_r), str(err_w), "-1", "", "-1", *argv],
        )
        try:
            with pytest.raises(_GuardianExit):
                process_guardian.main()
            with contextlib.suppress(OSError):
                os.close(err_w)
            err_w = -1
            payload = os.read(err_r, 64)
            return exit_codes[0], payload
        finally:
            if alive_w >= 0:
                with contextlib.suppress(OSError):
                    os.close(alive_w)
                alive_w = -1
            for thread in set(threading.enumerate()) - before_threads:
                thread.join(timeout=2.0)
            leftover = [t for t in set(threading.enumerate()) - before_threads if t.is_alive()]
            for fd in (alive_r, err_r, err_w):
                if fd >= 0:
                    with contextlib.suppress(OSError):
                        os.close(fd)
            assert not leftover, f"guardian watcher thread(s) still alive: {leftover}"

    bad_code, _ = run_main(["MISSING_SEPARATOR", sys.executable])
    assert bad_code == 127 and len(killed_groups) >= 1

    ok_code, ok_err = run_main(["--", sys.executable, "-c", "raise SystemExit(0)"])
    assert ok_code == 0 and ok_err == b"R"

    miss_code, miss_err = run_main(["--", "/nonexistent-kinocut-guardian-binary"])
    assert miss_code == 127 and miss_err.startswith(b"E")


def test_asr_worker_main_strips_python_env_and_sanitizes_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    fake_env = {"PYTHONPATH": "/tmp/evil", "PYTHONHOME": "/tmp/home", "PATH": os.environ.get("PATH", "")}
    monkeypatch.setattr(os, "environ", fake_env)
    monkeypatch.setattr(sys, "argv", ["asr_worker", "probe"])

    def boom() -> dict:
        raise RuntimeError("/secret/model/path failed")

    monkeypatch.setattr(asr_worker, "probe", boom)
    rc = asr_worker.main()
    assert rc == 1
    assert "PYTHONPATH" not in fake_env and "PYTHONHOME" not in fake_env
    parsed = json.loads(capsys.readouterr().out)
    assert parsed == {"error": "backend_failed", "exception_type": "RuntimeError"}

    monkeypatch.setattr(asr_worker, "probe", lambda: {"available": True})
    assert asr_worker.main() == 0
    assert json.loads(capsys.readouterr().out) == {"available": True}


def test_asr_worker_recognize_validates_pcm_and_checkpoint_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import numpy as np

    monkeypatch.chdir(tmp_path)
    fake_torch = SimpleNamespace(set_num_threads=lambda _n: None)
    fake_whisper = SimpleNamespace(
        _MODELS={
            "base": "https://example.invalid/models/abc123/base.pt",
            "base.en": "https://example.invalid/models/def456/base.en.pt",
        },
        __version__="0.0-test",
        load_model=lambda _p, device="cpu": SimpleNamespace(
            transcribe=lambda _pcm, **_kw: {"text": "hi", "segments": [{"start": 0.0, "end": 0.5, "text": "hi"}]}
        ),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "whisper", fake_whisper)
    assert asr_worker.probe() == {
        "available": True,
        "version": "0.0-test",
        "models": {"base": "abc123", "base.en": "def456"},
    }

    (tmp_path / "source.f32").write_bytes(b"")
    (tmp_path / "config.json").write_text(json.dumps({"threads": 1, "resampled": True}), encoding="utf-8")
    assert asr_worker.recognize() == {"error": "invalid_preprocessed_audio"}

    np.array([0.1, -0.1, 0.2], dtype="<f4").tofile(tmp_path / "source.f32")
    ckpt = tmp_path / "checkpoint.pt"
    ckpt.write_bytes(b"weights")
    (tmp_path / "config.json").write_text(
        json.dumps({"threads": 1, "resampled": True, "model_digest": "0" * 64}), encoding="utf-8"
    )
    assert asr_worker.recognize() == {"error": "checkpoint_changed"}

    digest = hashlib.sha256(b"weights").hexdigest()
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "threads": 1,
                "resampled": True,
                "model_digest": digest,
                "language": "en",
                "decode": {},
                "max_output_bytes": 1024,
            }
        ),
        encoding="utf-8",
    )
    assert asr_worker.recognize() == {"recognized": True}
    assert json.loads((tmp_path / "recognition.json").read_text(encoding="utf-8"))["text"] == "hi"


def test_mix_worker_main_validation_and_inprocess_bundle_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["mix_worker", "1"])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"{}")))
    assert mix_worker.main() == 1
    assert json.loads(capsys.readouterr().out)["code"] == "mix_input_invalid"

    monkeypatch.setattr(sys, "argv", ["mix_worker", "3", "4"])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"x" * (mix_worker.MAX_MIX_REQUEST_BYTES + 1))))
    assert mix_worker.main() == 1
    assert json.loads(capsys.readouterr().out)["code"] == "mix_input_invalid"

    try:
        require_safe_filesystem()
    except MixError:
        pytest.skip("descriptor-relative exclusive mix publication unavailable")

    rate = 22050
    wav_bytes = pcm_to_wav(array("h", [5000] * 4410), sample_rate_hz=rate)
    (tmp_path / "clip.wav").write_bytes(wav_bytes)
    timeline = Timeline(
        cues=(Cue(cue_id="a", source_ref="clip.wav", start_seconds=0, duration_seconds=0.2, kind=CueKind.LINE),),
        tail_seconds=0.05,
    )
    payload = json.dumps(
        {
            "plan": _minimal_plan(timeline=timeline, lines=()).model_dump(mode="json"),
            "clips": [
                {
                    "cue_id": "a",
                    "path": "clip.wav",
                    "stem_id": "dialogue",
                    "sha256": "sha256:" + hashlib.sha256(wav_bytes).hexdigest(),
                }
            ],
            "transitions": [],
            "output_path": "bundle.zip",
        }
    )
    bundle_path = tmp_path / "bundle.zip"
    out_fd = os.open(bundle_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with open_root(str(tmp_path)) as root_fd:
            summary = mix_worker.render_to_stage(payload, root_fd, out_fd)
    finally:
        os.close(out_fd)

    assert summary["within_tolerance"] is True
    with zipfile.ZipFile(bundle_path) as archive:
        names = set(archive.namelist())
        assert {"master.wav", "receipt.json"}.issubset(names)
