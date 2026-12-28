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


def test_hdr_input_without_tonemap_keeps_its_own_tags(tmp_path: Path) -> None:
    """Without zscale or tonemap a PQ/HLG input is left untouched; it is never stamped as BT.709."""
    hdr = tmp_path / "hdr_hlg.mp4"
    _make_clip(hdr, duration=0.4, hdr=True, hlg=True)
    real_available = encoder_contract._check_filter_available

    def without_zscale(name: str) -> bool:
        return False if name == "zscale" else real_available(name)

    with patch.object(encoder_contract, "_check_filter_available", without_zscale):
        assert encoder_contract._hdr_sdr_tonemap_chain("hdr_transfer") is None
        # A BT.2020 input without an HDR transfer still takes the matrix-only chain.
        assert encoder_contract._hdr_sdr_tonemap_chain("bt2020_untagged") == encoder_contract._COLORSPACE_SDR_CHAIN
        with pytest.warns(UserWarning, match=r"\[HDR GUARDRAIL\]"):
            vf, extra, codec = resolve_hdr_10bit_conversion((str(hdr),), "libx264", None, ["-pix_fmt", "yuv420p"])
    assert (vf, extra, codec) == (None, ["-pix_fmt", "yuv420p"], None)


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


def test_omarchy_state_dir_precedence_colors_toml_light_and_config_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KINOCUT_OMARCHY_DIR", raising=False)
    xdg_state = tmp_path / "state"
    xdg_config = tmp_path / "config"
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg_state))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_config))

    # Legacy ~/.config/omarchy/current fallback when state dir is absent.
    legacy = xdg_config / "omarchy" / "current"
    (legacy / "theme").mkdir(parents=True)
    (legacy / "theme.name").write_text("Kanagawa\n", encoding="utf-8")
    (legacy / "theme" / "colors.toml").write_text('mode = "dark"\nbackground = "#1f1f28"\n', encoding="utf-8")
    det_legacy = detect_omarchy_theme(include_path=True)
    assert det_legacy is not None
    assert (det_legacy["theme_name"], det_legacy["system"], det_legacy["polarity"]) == (
        "Kanagawa",
        "safelight-fixer",
        "dark",
    )
    assert det_legacy["source_dir"] == str(legacy)

    # Modern ~/.local/state/omarchy/current takes precedence over legacy config dir.
    modern = xdg_state / "omarchy" / "current"
    (modern / "theme").mkdir(parents=True)
    (modern / "theme.name").write_text("tokyo-night\n", encoding="utf-8")
    (modern / "theme" / "colors.toml").write_text(
        'mode = "dark"\naccent = "#7aa2f7"\nbackground = "#1a1b26"\n', encoding="utf-8"
    )
    det_tokyo = detect_omarchy_theme(include_path=True)
    assert det_tokyo is not None
    assert (det_tokyo["theme_name"], det_tokyo["system"], det_tokyo["polarity"], det_tokyo["source_dir"]) == (
        "tokyo-night",
        "ecn2-bath",
        "dark",
        str(modern),
    )

    # Explicit mode = "light" in colors.toml resolves to silver-halide/light even without dark luma > 140.
    (modern / "theme.name").write_text("catppuccin-latte\n", encoding="utf-8")
    (modern / "theme" / "colors.toml").write_text(
        'mode = "light"\naccent = "#1e66f5"\nbackground = "#4c4f69"\n', encoding="utf-8"
    )
    det_latte = detect_omarchy_theme(include_path=True)
    assert det_latte is not None
    assert (det_latte["system"], det_latte["polarity"], det_latte["reason"]) == (
        "silver-halide",
        "light",
        "colors_toml_light_mode",
    )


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


def test_cli_dispatch_honors_handler_module_monkeypatches(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from kinocut.cli import handlers_advanced, handlers_effects, handlers_hyperframes

    seen: list[str] = []
    monkeypatch.setattr("kinocut.hyperframes_engine.render", lambda *_a, **_k: {"success": True})
    monkeypatch.setattr(
        handlers_hyperframes,
        "_with_spinner",
        lambda label, fn, *a, **kw: seen.append(f"hf:{label}") or fn(*a, **kw),
    )
    hf_args = SimpleNamespace(
        command="hyperframes-render",
        project_path="proj",
        output="out.mp4",
        fps=None,
        width=None,
        height=None,
        quality=None,
        output_format="mp4",
        workers=None,
        crf=None,
        video_bitrate=None,
        docker=False,
        hdr=False,
        sdr=False,
        gpu=False,
        browser_gpu=False,
        no_browser_gpu=False,
        quiet=False,
        strict=False,
        strict_all=False,
        max_concurrent_renders=None,
        strict_variables=False,
    )
    assert handlers_hyperframes.handle_hyperframes_commands(hf_args, use_json=True) is True
    assert seen == ["hf:Rendering proj..."]

    monkeypatch.setattr("kinocut.quality_guardrails.quality_check", lambda *_a, **_k: {"all_passed": True})
    monkeypatch.setattr(handlers_advanced, "_with_spinner", lambda _l, fn, *a, **kw: fn(*a, **kw))
    monkeypatch.setattr(handlers_advanced, "_out", lambda res, *_a, **_kw: seen.append(f"adv:{res['all_passed']}"))
    adv_args = SimpleNamespace(command="video-quality-check", input="a.mp4", fail_on_warning=True, profile="default")
    assert handlers_advanced.handle_advanced_commands(adv_args, use_json=True) is True
    assert seen[-1] == "adv:True"

    monkeypatch.setattr(handlers_effects, "_with_spinner", lambda *_a, **_kw: "fx.mp4")
    monkeypatch.setattr(handlers_effects, "_format_path_panel", lambda title, path: seen.append(f"fx:{title}:{path}"))
    fx_args = SimpleNamespace(
        command="effect-vignette", input="a.mp4", output="fx.mp4", intensity=0.5, radius=0.8, smoothness=0.5
    )
    assert handlers_effects.handle_effect_command(fx_args, use_json=False) is True
    assert seen[-1] == "fx:Vignette applied:fx.mp4"


def test_compact_wire_surface_preserves_catalog_invariant_search_and_describe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from kinocut.server_app import mcp
    from kinocut.server_tools_basic import search_tools
    from kinocut.server_tools_families import describe_operation
    from kinocut.tool_registry import SURFACE, configure_tool_surface, discovery_catalog

    prev_mode = SURFACE.mode
    try:
        monkeypatch.delenv("KINOCUT_VERBOSE_TOOL_DOCS", raising=False)
        monkeypatch.delenv("KINOCUT_COMPACT_SCHEMAS", raising=False)
        configure_tool_surface("all")
        tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
        catalog = {row["name"]: row for row in discovery_catalog()}
        assert catalog["audio_preset"]["description"] == (tools["audio_preset"].description or "")
        hits = search_tools("ui-whoosh-up")
        assert any(item["name"] == "audio_preset" for item in hits["tools"])

        monkeypatch.setenv("KINOCUT_COMPACT_SCHEMAS", "1")
        configure_tool_surface("all")
        compact_tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
        assert "description" not in compact_tools["video_trim"].input_schema["properties"]["input_path"]
        described = describe_operation("video_trim")
        assert described["inputSchema"]["properties"]["input_path"].get("description")
    finally:
        monkeypatch.delenv("KINOCUT_COMPACT_SCHEMAS", raising=False)
        configure_tool_surface(prev_mode)


def test_ffprobe_json_cache_bypasses_when_run_command_monkeypatched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kinocut import ffmpeg_helpers

    clip = tmp_path / "c.mp4"
    _make_clip(clip, duration=0.5)
    _clear_ffprobe_json_cache()
    warm = _run_ffprobe_json(str(clip))
    assert warm["streams"]

    calls: list[list[str]] = []

    def fake_run_command(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        calls.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps({"format": {"duration": "9.99"}, "streams": []}),
            stderr="",
        )

    monkeypatch.setattr(ffmpeg_helpers, "_run_command", fake_run_command)
    bypassed = _run_ffprobe_json(str(clip))
    assert len(calls) == 1
    assert bypassed["format"]["duration"] == "9.99"
