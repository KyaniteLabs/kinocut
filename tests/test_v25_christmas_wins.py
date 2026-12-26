"""Regression tests for the v2.5.0 Christmas Gift runtime, media, theme, and CI wins."""

from __future__ import annotations

import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from kinocut import Client, encoder_contract, engine, mp4_faststart
from kinocut.bounded_process import run_bounded
from kinocut.errors import MCPVideoError
from kinocut.encoder_contract import resolve_hdr_10bit_conversion
from kinocut.ffmpeg_helpers import _clear_ffprobe_json_cache, _run_ffprobe_json
from kinocut.film_chemistry_themes import resolve_active_theme, save_theme_config
from kinocut.omarchy_theme import detect_omarchy_theme
from kinocut.process_guardian_native import get_native_guardian_executable
from kinocut.tool_docstrings import compact_input_schema, compact_wire_description
from kinocut.visual_intelligence.analysis import _GrayFrameEvidenceSink


def _make_clip(path: Path, *, duration: float = 1.5, hdr: bool = False, hlg: bool = False) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=320x180:rate=24:duration={duration}",
    ]
    if not hdr:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}"])
        cmd.extend(["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-aac_tns", "0"])
    else:
        cmd.extend(["-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"])
        if hlg:
            cmd.extend(["-x265-params", "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc"])
        else:
            cmd.extend(["-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67"])
    cmd.append(str(path))
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_ffprobe_json_cache_hits_isolates_mutations_and_invalidates(tmp_path: Path) -> None:
    clip = tmp_path / "c.mp4"
    _make_clip(clip, duration=0.5)
    _clear_ffprobe_json_cache()
    first = _run_ffprobe_json(str(clip))
    first["format"]["duration"] = "MUTATED"
    second = _run_ffprobe_json(str(clip))
    assert second["format"]["duration"] != "MUTATED"
    # Touch mtime -> must re-probe cleanly
    st = clip.stat()
    os.utime(clip, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    third = _run_ffprobe_json(str(clip))
    assert third["streams"]


def test_persistent_ffmpeg_capability_cache_roundtrip_and_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KINOCUT_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("KINOCUT_DISABLE_CAPABILITY_CACHE", raising=False)
    monkeypatch.setattr("kinocut.data_dirs.crush_home", lambda: tmp_path)
    encoder_contract.clear_encoder_probe_cache()
    assert encoder_contract.probe_encoder_available("libx264", smoke=True) is True
    cap_file = tmp_path / "ffmpeg_capabilities.json"
    assert cap_file.is_file()
    payload = json.loads(cap_file.read_text(encoding="utf-8"))
    assert payload.get("version") == 1
    encoder_contract.clear_encoder_probe_cache()
    assert not cap_file.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX native guardian test")
def test_native_guardian_executes_and_matches_python_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KINOCUT_NATIVE_GUARDIAN", "1")
    native_bin = get_native_guardian_executable()
    if native_bin is None:
        pytest.skip("C compiler unavailable on host")
    assert os.access(native_bin, os.X_OK)
    res_native = run_bounded([sys.executable, "-c", "print('ok'); raise SystemExit(7)"], timeout=5)
    assert res_native.returncode == 7
    assert res_native.stdout.strip() == "ok"
    monkeypatch.setenv("KINOCUT_NATIVE_GUARDIAN", "0")
    res_py = run_bounded([sys.executable, "-c", "print('ok'); raise SystemExit(7)"], timeout=5)
    assert res_py.returncode == 7
    assert res_py.stdout.strip() == "ok"


def test_mp4_faststart_table_vectorized_matches_co64_promotion_and_rejects_overflow() -> None:
    count = 256
    entries = np.arange(100, 100 + count * 8, 8, dtype=">u4")
    payload = b"\x00\x00\x00\x00" + struct.pack(">I", count) + entries.tobytes()
    kind, out = mp4_faststart._table(b"stco", payload, 16, 100, 10_000)
    assert kind == b"stco"
    shifted = np.frombuffer(out, dtype=">u4", offset=8, count=count)
    assert np.array_equal(shifted, entries + 16)

    big_delta = 1 << 32
    kind64, out64 = mp4_faststart._table(b"stco", payload, big_delta, 100, 10_000)
    assert kind64 == b"co64"
    shifted64 = np.frombuffer(out64, dtype=">u8", offset=8, count=count)
    assert int(shifted64[0]) == 100 + big_delta

    huge_payload = b"\x00\x00\x00\x00" + struct.pack(">I", 1) + struct.pack(">Q", (1 << 64) - 2)
    with pytest.raises(MCPVideoError):
        mp4_faststart._table(b"co64", huge_payload, 4, 0, 1 << 64)


def test_gray_frame_evidence_sink_streams_with_deferred_first_frame() -> None:
    aw, ah = 32, 18
    sink = _GrayFrameEvidenceSink(aw, ah, 2.0, 2.0, None)
    f0 = bytes([10]) * (aw * ah)
    f1 = bytes([200]) * (aw * ah)
    sink.write(f0[:100])
    sink.write(f0[100:] + f1)
    evidences, cuts = sink.finish()
    assert len(evidences) == 2
    assert len(cuts) == 1


def test_merge_restamps_aac_priming_to_zero_and_hdr_trim_tonemaps_bt709(tmp_path: Path) -> None:
    src = tmp_path / "src.mp4"
    hdr_partial = tmp_path / "hdr_partial.mp4"
    hdr_hlg = tmp_path / "hdr_hlg.mp4"
    _make_clip(src, duration=2.0, hdr=False)
    _make_clip(hdr_partial, duration=1.0, hdr=True, hlg=False)
    _make_clip(hdr_hlg, duration=1.0, hdr=True, hlg=True)

    c = Client()
    t1 = tmp_path / "t1.mp4"
    t2 = tmp_path / "t2.mp4"
    merged = tmp_path / "merged.mp4"
    c.trim(str(src), start=0.1, duration=0.8, output_path=str(t1))
    c.trim(str(src), start=1.0, duration=0.8, output_path=str(t2))
    c.merge([str(t1), str(t2)], output_path=str(merged))
    v_merge = _run_ffprobe_json(str(merged))["streams"][0]
    assert abs(float(v_merge["start_time"])) < 1e-4

    for idx, hdr_in in enumerate((hdr_partial, hdr_hlg)):
        out = tmp_path / f"sdr_{idx}.mp4"
        c.trim(str(hdr_in), start=0.1, duration=0.6, output_path=str(out))
        vs = _run_ffprobe_json(str(out))["streams"][0]
        assert vs["pix_fmt"] == "yuv420p"
        assert vs.get("color_space") == "bt709"
        assert vs.get("color_transfer") == "bt709"
        assert vs.get("color_primaries") == "bt709"

    with patch.dict(os.environ, {"KINOCUT_PRESERVE_10BIT": "1"}):
        _, extra_10, codec_10 = resolve_hdr_10bit_conversion((str(hdr_hlg),), "libx264", None, ["-pix_fmt", "yuv420p"])
        assert codec_10 == "libx265"
        assert "yuv420p10le" in extra_10


def test_omarchy_theme_detection_and_config_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    light_dir = tmp_path / "omarchy-light"
    (light_dir / "theme").mkdir(parents=True)
    (light_dir / "theme.name").write_text("Tokyo Light\n", encoding="utf-8")
    (light_dir / "theme" / "light.mode").write_text("", encoding="utf-8")
    det_light = detect_omarchy_theme(light_dir)
    assert det_light is not None and (det_light["system"], det_light["polarity"]) == ("silver-halide", "light")

    warm_dir = tmp_path / "omarchy-warm"
    (warm_dir / "theme").mkdir(parents=True)
    (warm_dir / "theme.name").write_text("Kanagawa\n", encoding="utf-8")
    det_warm = detect_omarchy_theme(warm_dir)
    assert det_warm is not None and (det_warm["system"], det_warm["polarity"]) == ("safelight-fixer", "dark")

    cfg = tmp_path / "theme.json"
    monkeypatch.setenv("KINOCUT_OMARCHY_DIR", str(warm_dir))
    save_theme_config(system="omarchy", config_path=cfg)
    active = resolve_active_theme(config_path=cfg)
    assert active["requested_system"] == "omarchy"
    assert active["system"] == "safelight-fixer"
    assert active["resolved_polarity"] == "dark"


def test_compact_wire_description_and_schema_helpers() -> None:
    doc = "Trim a clip cleanly.\n\nExtra tutorial paragraph.\n\nReturns:\n    dict output."
    assert compact_wire_description(doc) == "Trim a clip cleanly."
    schema = {
        "type": "object",
        "required": ["path"],
        "properties": {"path": {"type": "string", "description": "Long verbose description."}},
    }
    compacted = compact_input_schema(schema)
    assert "description" not in compacted["properties"]["path"]
    assert "description" in schema["properties"]["path"]
    assert compacted["required"] == ["path"]


def test_lazy_engine_exports_and_ci_shard_partition() -> None:
    assert "trim" in dir(engine) and callable(engine.trim)
    spec = importlib.util.spec_from_file_location("run_full_suite", Path("scripts/run_full_suite.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    s1 = mod._select_shard_targets((1, 2))
    s2 = mod._select_shard_targets((2, 2))
    assert s1 and s2
    assert set(s1).isdisjoint(set(s2))
    all_files = {p.as_posix() for p in Path("tests").rglob("test_*.py")}
    assert set(s1) | set(s2) == all_files


def test_quality_check_and_storyboard_single_pass_real_clip() -> None:
    with tempfile.TemporaryDirectory() as td:
        clip = Path(td) / "qc.mp4"
        _make_clip(clip, duration=1.5)
        c = Client()
        rep = c.quality_check(str(clip))
        assert len(rep["checks"]) == 7
        sb = c.storyboard(str(clip), output_dir=str(Path(td) / "sb"), frame_count=4)
        assert len(sb.frames) == 4
        assert sb.grid and Path(sb.grid).is_file()
