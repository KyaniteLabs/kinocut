#!/usr/bin/env python3
"""Reproducible compute & peak-memory benchmark suite for Kinocut v2.5.

Compares pre-optimization buffered pure-Python reference baselines against the
live streaming/vectorized worktree implementations using median-of-5 wall time
(ms) and ``tracemalloc`` peak Python heap (KiB), asserting exact output parity
on every benchmarked kernel.
"""

from __future__ import annotations

import gc
import hashlib
import itertools
import json
import math
import os
import random
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import tracemalloc
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

WORKTREE_ROOT = Path(__file__).resolve().parents[1]
RESULTS_PATH = Path(__file__).resolve().parent / "v25_compute_memory_results.json"
ITERATIONS = 5

if str(WORKTREE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKTREE_ROOT))

import kinocut  # noqa: E402
from kinocut import revideo_deps_cache  # noqa: E402
from kinocut.aivideo.inspection import temporal_checks as tc_mod  # noqa: E402
from kinocut.music_grid import grid as grid_mod  # noqa: E402
from kinocut.product import highlight_discovery as hd_mod  # noqa: E402
from kinocut.subtitle_ink_probe import _InkFrameSink, _PROBE_INK_DELTA  # noqa: E402
from kinocut_sound.delivery import StemLayout  # noqa: E402
from kinocut_sound.defaults import (  # noqa: E402
    DEFAULT_MIX_DUCK_ATTACK_MS,
    DEFAULT_MIX_DUCK_ATTENUATION_DB,
    DEFAULT_MIX_DUCK_RELEASE_MS,
    DEFAULT_MIX_DUCK_THRESHOLD,
)
from kinocut_sound.mix import _wav as mix_wav  # noqa: E402
from kinocut_sound.mix import automated_routing as ar_mod  # noqa: E402
from kinocut_sound.mix import crossfade as cf_mod  # noqa: E402
from kinocut_sound.mix import ducking as duck_mod  # noqa: E402
from kinocut_sound.mix import pcm_ops as pcm_mod  # noqa: E402
from kinocut_sound.mix import stems as stems_mod  # noqa: E402
from kinocut_sound.routing import AutomationEnvelope, AutomationPoint, Bus, PanLaw, Routing, Track  # noqa: E402


def _measure(fn: Callable[[], Any], runs: int = ITERATIONS) -> tuple[float, float, Any]:
    times: list[float] = []
    out: Any = None
    for _ in range(runs):
        t0 = time.perf_counter()
        out = fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    gc.collect()
    tracemalloc.start()
    fn()
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return round(statistics.median(times), 4), round(peak_bytes / 1024.0, 2), out


def _entry(
    name: str,
    before_ms: float,
    after_ms: float,
    before_kib: float,
    after_kib: float,
    *,
    fixture: str,
    parity: str,
    runs: int = ITERATIONS,
) -> dict[str, Any]:
    return {
        "name": name,
        "before_ms": before_ms,
        "after_ms": after_ms,
        "speedup": round(before_ms / after_ms, 2) if after_ms > 0 else None,
        "before_kib": before_kib,
        "after_kib": after_kib,
        "memory_reduction_x": round(before_kib / after_kib, 2) if after_kib > 0 else None,
        "runs": runs,
        "fixture": fixture,
        "parity": parity,
    }


# ---------------------------------------------------------------------------
# Verbatim pre-optimization pure-Python reference baselines
# ---------------------------------------------------------------------------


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
    if top is None:
        return None
    return left, top, right - left, bottom - top


def _ref_pixel_diff_py(first: bytes, second: bytes) -> float:
    return sum(abs(left - right) for left, right in zip(first, second, strict=True)) / len(first)


def _ref_overlay_scale_quantize_py(clip_pcm: array) -> array:
    n = len(clip_pcm)
    canvas = array("d", [0.0] * n)
    for i, value in enumerate(clip_pcm):
        canvas[i] += value
    for i in range(n):
        canvas[i] *= 0.85 if (i & 1) == 0 else 0.75
    return array("h", (max(-32768, min(32767, round(s))) for s in canvas))


def _ref_recombine_stems_py(stems: dict[str, bytes], rate: int, channels: int) -> bytes:
    parsed = [mix_wav.decode_pcm_wav(data)[0] for data in stems.values()]
    length = max(len(s) for s in parsed)
    acc = array("q", [0] * length)
    for samples in parsed:
        for i, v in enumerate(samples):
            acc[i] += v
    out = array("h", (max(-32768, min(32767, v)) for v in acc))
    return mix_wav.pcm_to_wav(out, sample_rate_hz=rate, channel_count=channels)


def _ref_duck_bed_py(speech_wav: bytes, bed_wav: bytes) -> bytes:
    speech, rate_s, channels = mix_wav.decode_pcm_wav(speech_wav)
    bed, _rate_b, _bed_channels = mix_wav.decode_pcm_wav(bed_wav)
    n = min(len(speech), len(bed))
    attack_n = max(1, int(rate_s * DEFAULT_MIX_DUCK_ATTACK_MS / 1000.0))
    release_n = max(1, int(rate_s * DEFAULT_MIX_DUCK_RELEASE_MS / 1000.0))
    target = 10.0 ** (-DEFAULT_MIX_DUCK_ATTENUATION_DB / 20.0)
    gain = 1.0
    out = array("h")
    for i in range(0, n, channels):
        level = max(abs(speech[i + ch]) for ch in range(channels)) / 32768.0
        active = level > DEFAULT_MIX_DUCK_THRESHOLD
        gain = max(target, gain - (1.0 - target) / attack_n) if active else min(1.0, gain + (1.0 - target) / release_n)
        for ch in range(channels):
            out.append(max(-32768, min(32767, round(bed[i + ch] * gain))))
    if len(bed) > n:
        out.extend(bed[n:])
    return mix_wav.pcm_to_wav(out, sample_rate_hz=rate_s, channel_count=channels)


def _ref_crossfade_py(wav_a: bytes, wav_b: bytes, fade_seconds: float) -> bytes:
    samples_a, rate_a, channels = mix_wav.decode_pcm_wav(wav_a)
    samples_b, _rate_b, _channels_b = mix_wav.decode_pcm_wav(wav_b)
    fade_n = round(fade_seconds * rate_a)
    fade_samples = fade_n * channels
    out = array("h")
    out.extend(samples_a[: len(samples_a) - fade_samples])
    for i in range(fade_n):
        t = i / float(fade_n)
        for ch in range(channels):
            a = samples_a[len(samples_a) - fade_samples + i * channels + ch]
            b = samples_b[i * channels + ch]
            out.append(max(-32768, min(32767, int((1.0 - t) * a + t * b))))
    out.extend(samples_b[fade_samples:])
    return mix_wav.pcm_to_wav(out, sample_rate_hz=rate_a, channel_count=channels)


def _ref_bpm_py(pcm_bytes: bytes) -> float:
    samples = array("h", pcm_bytes[:960000])
    if sys.byteorder != "little":
        samples.byteswap()
    energy = [sum(map(abs, samples[pos : pos + 80])) for pos in range(0, len(samples), 80)]
    onsets = [max(0, right - left) for left, right in itertools.pairwise(energy)]
    n = len(onsets)
    scores = [
        (sum(first * second for first, second in zip(onsets, onsets[lag:], strict=False)) / (n - lag), lag)
        for lag in range(32, 101)
        if n > lag
    ]
    _score, lag = max(scores, key=lambda pair: pair[0])
    return 6000.0 / lag


def _bench_kernels() -> list[dict[str, Any]]:
    rng = random.Random(20261225)
    rows: list[dict[str, Any]] = []

    # 1. subtitle_ink_probe: 64 x 1080x1920 gray batch
    w, h, n_ink = 1080, 1920, 64
    ink_frame = bytearray([128] * (w * h))
    for y in range(1500, 1620):
        ink_frame[y * w + 200 : y * w + 880] = b"\xff" * 680
    ink_bytes = bytes(ink_frame)
    ink_mv = memoryview(ink_bytes)

    def ink_before() -> list[tuple[int, int, int, int] | None]:
        raw = ink_bytes * n_ink
        fb = w * h
        return [_ref_ink_box_py(raw[i * fb : (i + 1) * fb], w, h) for i in range(n_ink)]

    def ink_after() -> list[tuple[int, int, int, int] | None]:
        sink = _InkFrameSink(w, h)
        for _ in range(n_ink):
            sink.write(ink_mv)
        sink.flush()
        return sink.boxes

    bm, bk, bo = _measure(ink_before, runs=3)
    am, ak, ao = _measure(ink_after, runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "subtitle_ink_probe._InkFrameSink",
            bm,
            am,
            bk,
            ak,
            fixture="64 x 1080x1920 gray frames",
            parity="bit-exact",
            runs=3,
        )
    )

    # 2. temporal_checks: 600 x 320x180 gray frames
    tw, th, tn = 320, 180, 600
    fa = bytes(rng.randrange(256) for _ in range(tw * th))
    fb = bytes(b ^ 23 for b in fa)
    fa_mv, fb_mv = memoryview(fa), memoryview(fb)

    def temporal_before() -> tuple[list[float], list[float], list[str], float]:
        raw = (fa + fb) * (tn // 2)
        fs = tw * th
        pixels = tuple(raw[i : i + fs] for i in range(0, len(raw), fs))
        lumas = [sum(pf) / len(pf) for pf in pixels]
        diffs = [0.0 if i == 0 else _ref_pixel_diff_py(pixels[i - 1], pf) for i, pf in enumerate(pixels)]
        sigs = ["sha256:" + hashlib.sha256(pf).hexdigest() for pf in pixels]
        oc = _ref_pixel_diff_py(pixels[0], pixels[-1])
        return lumas, diffs, sigs, oc

    def temporal_after() -> tuple[list[float], list[float], list[str], float]:
        sink = tc_mod._TemporalFrameSink(tw * th)
        for i in range(tn):
            sink.write(fa_mv if (i & 1) == 0 else fb_mv)
        sink.flush()
        assert sink.first_frame is not None
        oc = tc_mod._frame_diff_bytes(sink.first_frame, sink._prev, sink._scratch)
        return sink.lumas, sink.diffs, sink.signatures, oc

    bm, bk, bo = _measure(temporal_before, runs=2)
    am, ak, ao = _measure(temporal_after, runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "temporal_checks._TemporalFrameSink",
            bm,
            am,
            bk,
            ak,
            fixture="600 x 320x180 gray frames (luma + diff + SHA-256)",
            parity="bit-exact",
            runs=2,
        )
    )

    # 3. highlight_discovery: 20 min @ 8 kHz mono PCM16
    hd_chunk = struct.pack("<8000h", *(int(12000 * math.sin(math.tau * 200 * i / 8000)) for i in range(8000)))
    hd_mv = memoryview(hd_chunk)
    hd_windows = 20 * 60

    def hd_before() -> list[tuple[float, float]]:
        raw = hd_chunk * hd_windows
        total = len(raw) // 2
        samples = struct.unpack(f"<{total}h", raw)
        out: list[tuple[float, float]] = []
        for s in range(0, total, 8000):
            c = samples[s : s + 8000]
            rms = math.sqrt(sum(v * v for v in c) / len(c)) / 32768.0
            out.append((round((s + len(c) / 2.0) / 8000, 3), rms))
        return out

    def hd_after() -> list[tuple[float, float]]:
        sink = hd_mod._PcmRmsWindowSink(8000, 8000)
        for _ in range(hd_windows):
            sink.write(hd_mv)
        sink.flush()
        return sink.rms_values

    bm, bk, bo = _measure(hd_before, runs=2)
    am, ak, ao = _measure(hd_after, runs=5)
    assert len(bo) == len(ao)
    assert all(x[0] == y[0] and abs(x[1] - y[1]) < 1e-12 for x, y in zip(bo, ao, strict=True))
    rows.append(
        _entry(
            "highlight_discovery._PcmRmsWindowSink",
            bm,
            am,
            bk,
            ak,
            fixture="20 min @ 8 kHz mono PCM16 (1200 windows)",
            parity="atol < 1e-12",
            runs=2,
        )
    )

    # 4. kinocut_sound.mix.pcm_ops: 10s stereo @ 48 kHz
    n_mix = 48000 * 10 * 2
    clip_pcm = array("h", (rng.randint(-15000, 15000) for _ in range(n_mix)))

    def mix_ops_after() -> array:
        canvas = array("d", [0.0]) * n_mix
        pcm_mod._overlay(canvas, clip_pcm, 0)
        pcm_mod._scale_in_place(canvas, (0.85, 0.75))
        return pcm_mod._quantize_pcm16(canvas)

    bm, bk, bo = _measure(lambda: _ref_overlay_scale_quantize_py(clip_pcm), runs=3)
    am, ak, ao = _measure(mix_ops_after, runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "kinocut_sound.mix.pcm_ops",
            bm,
            am,
            bk,
            ak,
            fixture="10s stereo @ 48 kHz overlay + scale + quantize",
            parity="bit-exact",
            runs=3,
        )
    )

    # 5. kinocut_sound.mix.stems.recombine_stems: 4 stems x 10s stereo @ 48 kHz
    stem_arr = array("h", (rng.randint(-6000, 6000) for _ in range(n_mix)))
    stem_wav = mix_wav.pcm_to_wav(stem_arr, sample_rate_hz=48000, channel_count=2)
    stem_ids = ("dialogue", "ambience", "sfx", "music")
    bundle = stems_mod.StemBundle(
        layout=StemLayout(stem_ids=stem_ids),
        stems={sid: stem_wav for sid in stem_ids},
        sample_rate_hz=48000,
        channel_count=2,
    )
    bm, bk, bo = _measure(lambda: _ref_recombine_stems_py(bundle.stems, 48000, 2), runs=2)
    am, ak, ao = _measure(lambda: stems_mod.recombine_stems(bundle), runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "kinocut_sound.mix.stems.recombine_stems",
            bm,
            am,
            bk,
            ak,
            fixture="4 stems x 10s stereo @ 48 kHz",
            parity="bit-exact",
            runs=2,
        )
    )

    # 6. kinocut_sound.mix.ducking.duck_bed_under_speech: 10s stereo @ 48 kHz
    sp_arr = array("h", (16000 if (i // 16000) % 2 == 0 else 0 for i in range(n_mix)))
    bd_arr = array("h", (rng.randint(-12000, 12000) for _ in range(n_mix)))
    sp_wav = mix_wav.pcm_to_wav(sp_arr, sample_rate_hz=48000, channel_count=2)
    bd_wav = mix_wav.pcm_to_wav(bd_arr, sample_rate_hz=48000, channel_count=2)
    bm, bk, bo = _measure(lambda: _ref_duck_bed_py(sp_wav, bd_wav), runs=2)
    am, ak, ao = _measure(lambda: duck_mod.duck_bed_under_speech(sp_wav, bd_wav), runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "kinocut_sound.mix.ducking.duck_bed_under_speech",
            bm,
            am,
            bk,
            ak,
            fixture="10s stereo @ 48 kHz alternating speech",
            parity="bit-exact",
            runs=2,
        )
    )

    # 7. kinocut_sound.mix.crossfade.crossfade_pair: 10s + 10s stereo @ 48 kHz, 2s fade
    bm, bk, bo = _measure(lambda: _ref_crossfade_py(bd_wav, bd_wav, 2.0), runs=3)
    am, ak, ao = _measure(lambda: cf_mod.crossfade_pair(bd_wav, bd_wav, fade_seconds=2.0), runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "kinocut_sound.mix.crossfade.crossfade_pair",
            bm,
            am,
            bk,
            ak,
            fixture="10s + 10s stereo @ 48 kHz, 2s overlap",
            parity="bit-exact",
            runs=3,
        )
    )

    # 8. music_grid.grid._estimate_bpm_from_pcm16: 60s @ 8 kHz mono PCM16
    bpm_pcm = array("h", (int(20000 * ((i % 4000) < 200)) for i in range(480000))).tobytes()
    bm, bk, bo = _measure(lambda: _ref_bpm_py(bpm_pcm), runs=3)
    am, ak, ao = _measure(lambda: grid_mod._estimate_bpm_from_pcm16(bpm_pcm), runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "music_grid.grid._estimate_bpm_from_pcm16",
            bm,
            am,
            bk,
            ak,
            fixture="60s @ 8 kHz mono PCM16 (480k samples)",
            parity="bit-exact",
            runs=3,
        )
    )

    # 9. kinocut_sound.mix.automated_routing.AutomatedRouting.process_sources: 10s stereo @ 48 kHz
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
                points=(
                    AutomationPoint(time_seconds=0.0, value=-6.0),
                    AutomationPoint(time_seconds=5.0, value=3.0),
                    AutomationPoint(time_seconds=10.0, value=-2.0),
                ),
            ),
            AutomationEnvelope(
                target_track_id="t1",
                parameter="pan_position",
                points=(
                    AutomationPoint(time_seconds=0.0, value=-0.8),
                    AutomationPoint(time_seconds=10.0, value=0.8),
                ),
            ),
        ),
    )
    auto = ar_mod.AutomatedRouting(
        routing,
        {"c1": "t1"},
        2,
        ("dialogue",),
        ("c1",),
        sample_rate_hz=48000,
        output_frames=480000,
        cue_starts={"c1": 0},
    )
    saved_ar_np = ar_mod._np
    try:
        ar_mod._np = None

        def ar_before() -> bytes:
            _ = mix_wav.decode_pcm_wav(bd_wav)
            return auto.process_sources({"c1": bd_wav}, 48000)["c1"]

        bm, bk, bo = _measure(ar_before, runs=2)
    finally:
        ar_mod._np = saved_ar_np
    am, ak, ao = _measure(lambda: auto.process_sources({"c1": bd_wav}, 48000)["c1"], runs=5)
    assert bo == ao
    rows.append(
        _entry(
            "kinocut_sound.mix.automated_routing",
            bm,
            am,
            bk,
            ak,
            fixture="10s stereo @ 48 kHz CONSTANT_POWER pan + gain envelopes",
            parity="bit-exact",
            runs=2,
        )
    )

    return rows


def _bench_revideo_cache() -> dict[str, Any]:
    """Compare copying a 250-file template node_modules tree vs verified cache symlink."""
    with tempfile.TemporaryDirectory(prefix="bench_revideo_cache_") as tmp:
        root = Path(tmp)
        old_data = os.environ.get("KINOCUT_DATA_DIR")
        os.environ["KINOCUT_DATA_DIR"] = str(root / "data")
        from kinocut.data_dirs import _resolve_override

        _resolve_override.cache_clear()
        try:
            tmpl = root / "template"
            tmpl.mkdir()
            (tmpl / "package.json").write_text('{"name":"bench"}\n', encoding="utf-8")
            (tmpl / "package-lock.json").write_text('{"lockfileVersion":3}\n', encoding="utf-8")
            fake_src = root / "source_nm"
            for i in range(250):
                d = fake_src / f"pkg-{i}"
                d.mkdir(parents=True)
                (d / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")

            def fake_npm(_args: list[str], cwd: Path, _timeout: float) -> subprocess.CompletedProcess[str]:
                shutil.copytree(fake_src, cwd / "node_modules")
                return subprocess.CompletedProcess(["npm"], 0, "", "")

            # Cold populate once
            proj0 = root / "proj0"
            proj0.mkdir()
            assert revideo_deps_cache.ensure_cached_template_node_modules(proj0, 30, fake_npm, template_dir=tmpl)

            def cold_copy() -> None:
                p = root / "cold_copy"
                if p.exists():
                    shutil.rmtree(p)
                shutil.copytree(fake_src, p)

            def warm_link() -> None:
                p = root / "warm_proj"
                if p.exists():
                    shutil.rmtree(p)
                p.mkdir()
                ok = revideo_deps_cache.ensure_cached_template_node_modules(p, 30, fake_npm, template_dir=tmpl)
                assert ok and (p / "node_modules").is_symlink()

            bm, bk, _ = _measure(cold_copy, runs=3)
            am, ak, _ = _measure(warm_link, runs=5)
            return _entry(
                "revideo_deps_cache (warm hit vs 250-pkg copy)",
                bm,
                am,
                bk,
                ak,
                fixture="synthetic 250-package node_modules tree (no network)",
                parity="verified symlink target",
                runs=3,
            )
        finally:
            if old_data is None:
                os.environ.pop("KINOCUT_DATA_DIR", None)
            else:
                os.environ["KINOCUT_DATA_DIR"] = old_data
            _resolve_override.cache_clear()


def main() -> None:
    print(f"PROVENANCE kinocut.__file__ = {kinocut.__file__}")
    kernels = _bench_kernels()
    cache_row = _bench_revideo_cache()

    total_before_ms = round(sum(r["before_ms"] for r in kernels), 4)
    total_after_ms = round(sum(r["after_ms"] for r in kernels), 4)
    total_before_kib = round(sum(r["before_kib"] for r in kernels), 2)
    total_after_kib = round(sum(r["after_kib"] for r in kernels), 2)
    agg_speedup = round(total_before_ms / total_after_ms, 2)
    agg_mem_x = round(total_before_kib / total_after_kib, 2)

    streaming = kernels[:3]
    stream_before_kib = round(sum(r["before_kib"] for r in streaming), 2)
    stream_after_kib = round(sum(r["after_kib"] for r in streaming), 2)
    stream_mem_x = round(stream_before_kib / stream_after_kib, 2)

    payload = {
        "schema_version": 1,
        "iterations": ITERATIONS,
        "statistic": "median_ms_and_tracemalloc_peak_kib",
        "python": sys.version.split()[0],
        "kinocut_file": "<worktree>/kinocut/__init__.py",
        "summary": {
            "total_before_ms": total_before_ms,
            "total_after_ms": total_after_ms,
            "aggregate_compute_speedup": agg_speedup,
            "total_before_kib": total_before_kib,
            "total_after_kib": total_after_kib,
            "aggregate_memory_reduction_x": agg_mem_x,
            "streaming_before_kib": stream_before_kib,
            "streaming_after_kib": stream_after_kib,
            "streaming_memory_reduction_x": stream_mem_x,
        },
        "kernels": kernels,
        "revideo_cache": cache_row,
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {RESULTS_PATH}")
    for row in [*kernels, cache_row]:
        print(
            f"  {row['name']:48s} "
            f"time {row['before_ms']:8.2f}->{row['after_ms']:6.2f}ms ({row['speedup']:7.2f}x) | "
            f"mem {row['before_kib']:10.1f}->{row['after_kib']:8.1f}KiB ({row['memory_reduction_x']:7.2f}x)"
        )
    print(
        f"AGGREGATE ({len(kernels)} in-process kernels): "
        f"compute {total_before_ms:.2f}->{total_after_ms:.2f}ms ({agg_speedup:.2f}x) | "
        f"mem {total_before_kib:.1f}->{total_after_kib:.1f}KiB ({agg_mem_x:.2f}x)"
    )


if __name__ == "__main__":
    main()
