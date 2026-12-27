"""Parity, streaming-sink, cache, and no-NumPy fallback tests for v2.5 compute/memory optimizations."""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import random
import struct
import subprocess
import sys
from array import array
from pathlib import Path

import pytest

from kinocut import revideo_deps_cache, revideo_engine
from kinocut.aivideo.inspection import temporal_checks as tc_mod
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError
from kinocut.music_grid import grid as grid_mod
from kinocut.product import highlight_discovery as hd_mod
from kinocut.subtitle_ink_probe import _InkFrameSink, _PROBE_INK_DELTA, _ink_box
from kinocut_sound.delivery import StemLayout
from kinocut_sound.mix import _wav as mix_wav
from kinocut_sound.mix import crossfade as cf_mod
from kinocut_sound.mix import ducking as duck_mod
from kinocut_sound.mix import pcm_ops as pcm_mod
from kinocut_sound.mix import stems as stems_mod
from kinocut_sound.mix.automated_routing import AutomatedRouting
from kinocut_sound.mix.bus_sends import BusSendGraph
from kinocut_sound.routing import AutomationEnvelope, AutomationPoint, Bus, PanLaw, Routing, SendReturn, Track


def _ref_ink_box_py(frame: bytes, width: int, height: int) -> tuple[int, int, int, int] | None:
    background = frame[0]
    table = bytes(255 if abs(value - background) > _PROBE_INK_DELTA else 0 for value in range(256))
    blank = bytes((background,)) * width
    top = None
    bottom = left = right = 0
    for y in range(height):
        row = frame[y * width : (y + 1) * width]
        if row == blank:
            continue
        marked = row.translate(table).rstrip(b"\x00")
        if not marked:
            continue
        if top is None:
            top, left = y, width
        bottom = y + 1
        left = min(left, len(marked) - len(marked.lstrip(b"\x00")))
        right = max(right, len(marked))
    return None if top is None else (left, top, right - left, bottom - top)


@pytest.mark.parametrize("width,height", [(64, 48), (67, 131), (8, 65)])
@pytest.mark.parametrize("bg", [0, 10, 24, 25, 128, 230, 231, 250, 255])
def test_ink_box_and_sink_match_reference_across_backgrounds_and_chunks(width: int, height: int, bg: int) -> None:
    blank = bytes([bg] * (width * height))
    assert _ink_box(blank, width, height) is None
    assert _ref_ink_box_py(blank, width, height) is None

    inked = bytearray(blank)
    val_a = bg + 25 if bg <= 230 else bg - 25
    val_b = bg + 24 if bg <= 231 else bg - 24  # exactly on delta boundary: must NOT count as ink
    inked[(height // 3) * width + 1] = val_a
    inked[(height - 1) * width + (width - 2)] = val_a
    inked[2 * width + 2] = val_b
    frame_b = bytes(inked)
    expected = _ref_ink_box_py(frame_b, width, height)
    assert _ink_box(frame_b, width, height) == expected

    # Split 3 frames across awkward non-aligned chunk boundaries.
    stream = memoryview(blank + frame_b + blank)
    sink = _InkFrameSink(width, height)
    pos = 0
    step = max(1, (width * height) // 5 + 3)
    while pos < len(stream):
        sink.write(stream[pos : pos + step])
        pos += step
    sink.flush()
    assert sink.remainder == 0
    assert sink.boxes == [None, expected, None]


def test_temporal_frame_sink_chunked_streaming_parity() -> None:
    rng = random.Random(123)
    fs = 160 * 90
    frames = [bytes(rng.randrange(256) for _ in range(fs)) for _ in range(5)]
    raw = memoryview(b"".join(frames))
    sink = tc_mod._TemporalFrameSink(fs)
    step = 4099
    for pos in range(0, len(raw), step):
        sink.write(raw[pos : pos + step])
    sink.flush()
    obs, opening_closing = sink.finish((0.0, 0.1, 0.2, 0.3, 0.4))
    assert len(obs) == 5
    for i, item in enumerate(obs):
        assert item.mean_luma == pytest.approx(sum(frames[i]) / fs, abs=1e-12)
        assert item.signature == "sha256:" + hashlib.sha256(frames[i]).hexdigest()
        expected_diff = 0.0 if i == 0 else sum(abs(a - b) for a, b in zip(frames[i - 1], frames[i], strict=True)) / fs
        assert item.difference_from_previous == pytest.approx(expected_diff, abs=1e-12)
    expected_oc = sum(abs(a - b) for a, b in zip(frames[0], frames[-1], strict=True)) / fs
    assert opening_closing == pytest.approx(expected_oc, abs=1e-12)


def test_highlight_rms_sink_handles_partial_tail_and_odd_byte() -> None:
    samples = [1000, -2000, 3000, -4000, 5000]
    raw = struct.pack(f"<{len(samples)}h", *samples) + b"\xaa"  # trailing odd byte dropped
    sink = hd_mod._PcmRmsWindowSink(2, 8)
    for pos in range(0, len(raw), 3):
        sink.write(memoryview(raw)[pos : pos + 3])
    sink.flush()
    assert len(sink.rms_values) == 3
    for (ts, rms), chunk, start in zip(
        sink.rms_values,
        (samples[:2], samples[2:4], samples[4:]),
        (0, 2, 4),
        strict=True,
    ):
        expected_rms = math.sqrt(sum(s * s for s in chunk) / len(chunk)) / 32768.0
        assert ts == round((start + len(chunk) / 2.0) / 8, 3)
        assert rms == pytest.approx(expected_rms, abs=1e-12)


def test_bpm_pcm16_parity_and_silence_rejection() -> None:
    pcm = array("h", (int(20000 * ((i % 4000) < 200)) for i in range(480000))).tobytes()
    assert grid_mod._estimate_bpm_from_pcm16(pcm) == pytest.approx(120.0, abs=0.1)
    with pytest.raises(ValueError, match="No repeating onsets"):
        grid_mod._estimate_bpm_from_pcm16(bytes(80000))


def test_mix_pcm_ops_stems_ducking_crossfade_and_routing_bit_exact() -> None:
    rng = random.Random(99)
    n = 4800 * 2
    vals = [rng.randint(-28000, 28000) for _ in range(n)]
    pcm_clip = array("h", vals)
    canvas = array("d", [0.0]) * n
    pcm_mod._overlay(canvas, pcm_clip, -4)
    pcm_mod._scale_in_place(canvas, (1.1, 0.7))
    quantized = pcm_mod._quantize_pcm16(canvas)
    ref_canvas = array("d", [0.0]) * n
    for i, v in enumerate(vals):
        idx = i - 4
        if 0 <= idx < n:
            ref_canvas[idx] += v
    for i in range(n):
        ref_canvas[i] *= 1.1 if (i & 1) == 0 else 0.7
    assert quantized == array("h", (max(-32768, min(32767, round(x))) for x in ref_canvas))

    # Ties-to-even boundary check
    tie_arr = array("d", [-2.5, -1.5, -0.5, 0.5, 1.5, 2.5, 40000.0, -40000.0])
    assert pcm_mod._quantize_pcm16(tie_arr) == array("h", [-2, -2, 0, 0, 2, 2, 32767, -32768])

    # Stems recombination
    wav_a = mix_wav.pcm_to_wav(array("h", vals), sample_rate_hz=48000, channel_count=2)
    wav_b = mix_wav.pcm_to_wav(array("h", [v // 2 for v in vals]), sample_rate_hz=48000, channel_count=2)
    bundle = stems_mod.build_stem_bundle(
        layout=StemLayout(stem_ids=("a", "b")),
        stem_wavs={"a": wav_a, "b": wav_b},
    )
    recombined = stems_mod.recombine_stems(bundle)
    expected_stem = array(
        "h", (max(-32768, min(32767, a + b)) for a, b in zip(vals, [v // 2 for v in vals], strict=True))
    )
    assert recombined == mix_wav.pcm_to_wav(expected_stem, sample_rate_hz=48000, channel_count=2)

    # Crossfade bit-exact parity
    cf = cf_mod.crossfade_pair(wav_a, wav_b, fade_seconds=0.02)
    fade_n = round(0.02 * 48000)
    fs = fade_n * 2
    ref_cf = array("h", vals[: n - fs])
    for i in range(fade_n):
        t = i / float(fade_n)
        for ch in range(2):
            a = vals[n - fs + i * 2 + ch]
            b = vals[i * 2 + ch] // 2
            ref_cf.append(max(-32768, min(32767, int((1.0 - t) * a + t * b))))
    ref_cf.extend(v // 2 for v in vals[fs:])
    assert cf == mix_wav.pcm_to_wav(ref_cf, sample_rate_hz=48000, channel_count=2)

    # Ducking bit-exact parity
    sp_wav = mix_wav.pcm_to_wav(
        array("h", (16000 if (i // 800) % 2 == 0 else 0 for i in range(n))),
        sample_rate_hz=48000,
        channel_count=2,
    )
    ducked = duck_mod.duck_bed_under_speech(sp_wav, wav_a)
    sp_dec, _, _ = mix_wav.decode_pcm_wav(sp_wav)
    bd_dec, _, _ = mix_wav.decode_pcm_wav(wav_a)
    attack_n = max(1, int(48000 * 20.0 / 1000.0))
    release_n = max(1, int(48000 * 200.0 / 1000.0))
    target = 10.0 ** (-12.0 / 20.0)
    gain = 1.0
    ref_duck = array("h")
    for i in range(0, n, 2):
        level = max(abs(sp_dec[i]), abs(sp_dec[i + 1])) / 32768.0
        active = level > 0.02
        gain = max(target, gain - (1.0 - target) / attack_n) if active else min(1.0, gain + (1.0 - target) / release_n)
        ref_duck.append(max(-32768, min(32767, round(bd_dec[i] * gain))))
        ref_duck.append(max(-32768, min(32767, round(bd_dec[i + 1] * gain))))
    assert ducked == mix_wav.pcm_to_wav(ref_duck, sample_rate_hz=48000, channel_count=2)

    # AutomatedRouting bit-exact parity for CONSTANT_POWER pan + gain envelope
    routing = Routing(
        tracks=(
            Track(
                track_id="t1",
                destination_bus_id="dialogue",
                gain_db=0.0,
                pan_position=0.0,
                pan_law=PanLaw.CONSTANT_POWER,
                muted=False,
                soloed=False,
            ),
        ),
        buses=(Bus(bus_id="dialogue", kind="dialogue", gain_db=0.0),),
        envelopes=(
            AutomationEnvelope(
                target_track_id="t1",
                parameter="gain_db",
                points=(AutomationPoint(time_seconds=0.0, value=-6.0), AutomationPoint(time_seconds=0.05, value=3.0)),
            ),
            AutomationEnvelope(
                target_track_id="t1",
                parameter="pan_position",
                points=(AutomationPoint(time_seconds=0.0, value=-1.0), AutomationPoint(time_seconds=0.08, value=1.0)),
            ),
        ),
    )
    auto = AutomatedRouting(
        routing,
        {"c1": "t1"},
        2,
        ("dialogue",),
        ("c1",),
        sample_rate_hz=48000,
        output_frames=4800,
        cue_starts={"c1": 0},
    )
    routed_np = auto.process_sources({"c1": wav_a}, 48000)["c1"]
    ar_mod_np = sys.modules["kinocut_sound.mix.automated_routing"]._np
    try:
        sys.modules["kinocut_sound.mix.automated_routing"]._np = None
        routed_py = auto.process_sources({"c1": wav_a}, 48000)["c1"]
    finally:
        sys.modules["kinocut_sound.mix.automated_routing"]._np = ar_mod_np
    assert routed_np == routed_py

    # BusSendGraph pre/post-fader parity
    send_graph = BusSendGraph(
        (Bus(bus_id="a", kind="dialogue", gain_db=-3.0), Bus(bus_id="b", kind="ambience", gain_db=0.0)),
        (SendReturn(send_id="s1", source_bus_id="a", destination_bus_id="b", gain_db=-6.0, post_fader=False),),
        frame_count=128,
        channels=2,
    )
    canvases_a = {"a": array("h", vals[:256]), "b": array("h", vals[256:512])}
    canvases_b = {"a": array("h", vals[:256]), "b": array("h", vals[256:512])}
    send_graph.process_buses(canvases_a)
    old_pcm_np = pcm_mod._np
    try:
        pcm_mod._np = None
        send_graph.process_buses(canvases_b)
    finally:
        pcm_mod._np = old_pcm_np
    assert canvases_a == canvases_b


@contextlib.contextmanager
def _pcm_ops_numpy(enabled: bool):
    """Run a block with the numpy fast path on, or forced off so the pure-Python path answers."""
    saved = pcm_mod._np
    if not enabled:
        pcm_mod._np = None
    try:
        yield
    finally:
        pcm_mod._np = saved


_BOTH_PATHS = pytest.mark.parametrize("use_numpy", [True, False])


@_BOTH_PATHS
@pytest.mark.parametrize(
    "sample,error",
    [(float("nan"), ValueError), (float("inf"), OverflowError), (float("-inf"), OverflowError)],
)
def test_mix_pcm_ops_reject_non_finite_samples_on_both_paths(use_numpy: bool, sample: float, error: type) -> None:
    """A sample that cannot be rounded to an integer fails the render; it never becomes silence or a click."""
    if use_numpy and pcm_mod._np is None:
        pytest.skip("numpy is not installed")
    source = array("d", [0.0, 1000.0, sample, -2000.0])
    with _pcm_ops_numpy(use_numpy), pytest.raises(error):
        pcm_mod._quantize_into_pcm16(array("h", [0]) * 4, source)


@_BOTH_PATHS
@pytest.mark.parametrize(
    "sample,error",
    [(float("nan"), ValueError), (float("inf"), OverflowError), (float("-inf"), OverflowError)],
)
def test_mix_overlay_scaled_rejects_non_finite_source_on_both_paths(
    use_numpy: bool, sample: float, error: type
) -> None:
    if use_numpy and pcm_mod._np is None:
        pytest.skip("numpy is not installed")
    with _pcm_ops_numpy(use_numpy), pytest.raises(error):
        pcm_mod._overlay_scaled(array("h", [0]) * 4, array("d", [0.0, 0.5, sample, 0.0]), 1.0)


@_BOTH_PATHS
@pytest.mark.parametrize(
    "factor,error", [(float("nan"), ValueError), (float("inf"), OverflowError), (float("-inf"), OverflowError)]
)
def test_mix_scale_in_place_rejects_non_finite_gain_on_both_paths(use_numpy: bool, factor: float, error: type) -> None:
    if use_numpy and pcm_mod._np is None:
        pytest.skip("numpy is not installed")
    with _pcm_ops_numpy(use_numpy), pytest.raises(error):
        pcm_mod._scale_in_place(array("h", [100, -100, 200, -200]), (factor,))


@_BOTH_PATHS
def test_mix_quantize_rejects_a_short_target_on_both_paths(use_numpy: bool) -> None:
    """A sample buffer longer than its target is a caller bug; the tail is not dropped silently."""
    if use_numpy and pcm_mod._np is None:
        pytest.skip("numpy is not installed")
    with _pcm_ops_numpy(use_numpy), pytest.raises(IndexError):
        pcm_mod._quantize_into_pcm16(array("h", [0]) * 4, array("d", [0.0] * 8))


@_BOTH_PATHS
def test_mix_overlay_scaled_rejects_a_short_canvas_on_both_paths(use_numpy: bool) -> None:
    if use_numpy and pcm_mod._np is None:
        pytest.skip("numpy is not installed")
    with _pcm_ops_numpy(use_numpy), pytest.raises(IndexError):
        pcm_mod._overlay_scaled(array("d", [50.0] * 4), array("d", [1.0] * 8), 1.0)


def test_revideo_deps_cache_hits_rejects_symlinks_and_respects_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("KINOCUT_OFFLINE", raising=False)
    _resolve_override.cache_clear()
    try:
        tmpl = tmp_path / "template"
        tmpl.mkdir()
        (tmpl / "package.json").write_text('{"name":"t"}\n', encoding="utf-8")
        (tmpl / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
        calls = 0

        def fake_npm(_args: list[str], cwd: Path, _timeout: float) -> subprocess.CompletedProcess[str]:
            nonlocal calls
            calls += 1
            nm = cwd / "node_modules"
            nm.mkdir()
            (nm / "marker.txt").write_text("ok", encoding="utf-8")
            return subprocess.CompletedProcess(["npm"], 0, "", "")

        p1 = tmp_path / "p1"
        p2 = tmp_path / "p2"
        p1.mkdir()
        p2.mkdir()
        assert revideo_deps_cache.ensure_cached_template_node_modules(p1, 30, fake_npm, template_dir=tmpl)
        assert revideo_deps_cache.ensure_cached_template_node_modules(p2, 30, fake_npm, template_dir=tmpl)
        assert calls == 1
        assert (p1 / "node_modules").is_symlink() and (p2 / "node_modules").is_symlink()
        assert (p2 / "node_modules" / "marker.txt").read_text(encoding="utf-8") == "ok"

        # Planted symlink at cache entry refuses to trust it.
        entry = tmp_path / "data" / "cache" / "revideo-deps" / revideo_deps_cache.template_deps_cache_key(tmpl)
        outside = tmp_path / "outside"
        outside.mkdir()
        (entry / "node_modules" / "marker.txt").unlink()
        (entry / "node_modules").rmdir()
        (entry / "node_modules").symlink_to(outside, target_is_directory=True)
        p3 = tmp_path / "p3"
        p3.mkdir()
        assert not revideo_deps_cache.ensure_cached_template_node_modules(p3, 30, fake_npm, template_dir=tmpl)

        # Offline mode still fails closed before cache lookup.
        monkeypatch.setenv("KINOCUT_OFFLINE", "1")
        with pytest.raises(MCPVideoError) as exc:
            revideo_engine._install_validated(p3, 30)
        assert exc.value.code == "offline_network_blocked"
    finally:
        _resolve_override.cache_clear()


def test_all_v25_optimizations_work_without_numpy() -> None:
    script = """
import importlib, importlib.abc, math, struct, sys
from array import array

class BlockNumpy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "numpy" or fullname.startswith("numpy."):
            raise ImportError("blocked numpy")
        return None

for key in [k for k in list(sys.modules) if k == "numpy" or k.startswith("numpy.")]:
    del sys.modules[key]
importlib.invalidate_caches()
sys.meta_path.insert(0, BlockNumpy())

from kinocut.subtitle_ink_probe import _InkFrameSink, _ink_box
from kinocut.aivideo.inspection.temporal_checks import _TemporalFrameSink, _pixel_frame_difference
from kinocut.product.highlight_discovery import _PcmRmsWindowSink
from kinocut.music_grid.grid import _estimate_bpm_from_pcm16
from kinocut_sound.delivery import StemLayout
from kinocut_sound.mix import _wav, crossfade, ducking, pcm_ops, stems

f = bytearray([128] * (32 * 16))
f[5 * 32 + 4] = 255
assert _ink_box(f, 32, 16) == (4, 5, 1, 1)
isink = _InkFrameSink(32, 16)
isink.write(memoryview(f))
isink.flush()
assert isink.boxes == [(4, 5, 1, 1)]

assert _pixel_frame_difference(b"\\x00\\xff", b"\\xff\\x00") == 255.0
tsink = _TemporalFrameSink(4)
tsink.write(memoryview(b"\\x00\\x00\\x00\\x00\\x10\\x10\\x10\\x10"))
tsink.flush()
obs, oc = tsink.finish((0.0, 0.1))
assert len(obs) == 2 and oc == 16.0

rsink = _PcmRmsWindowSink(2, 4)
rsink.write(memoryview(struct.pack("<4h", 16384, -16384, 0, 0)))
rsink.flush()
assert len(rsink.rms_values) == 2 and abs(rsink.rms_values[0][1] - 0.5) < 1e-9

pcm = array("h", (int(20000 * ((i % 4000) < 200)) for i in range(480000))).tobytes()
assert abs(_estimate_bpm_from_pcm16(pcm) - 120.0) < 0.1

a = array("h", [1000] * 400)
wa = _wav.pcm_to_wav(a, sample_rate_hz=8000, channel_count=2)
bundle = stems.build_stem_bundle(layout=StemLayout(stem_ids=("x", "y")), stem_wavs={"x": wa, "y": wa})
assert stems.recombine_stems(bundle)
assert crossfade.crossfade_pair(wa, wa, fade_seconds=0.01)
assert ducking.duck_bed_under_speech(wa, wa)
c = array("d", [0.0]) * 400
pcm_ops._overlay(c, a, 0)
pcm_ops._scale_in_place(c, (0.5, 0.5))
assert pcm_ops._quantize_pcm16(c)[0] == 500
"""
    wt = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(wt)}
    proc = subprocess.run(
        [sys.executable, "-c", script], cwd=str(wt), env=env, capture_output=True, text=True, check=False, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
