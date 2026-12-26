#!/usr/bin/env python3
"""Reproducible median-of-5 hot-path and cold-CLI benchmark suite for Kinocut v2.5.

Compares inline pure-Python reference baselines (copied from pre-vectorization
``master`` implementations) against the live worktree implementations, and
benchmarks cold CLI subprocesses against the ``master`` checkout.
"""

from __future__ import annotations

import io
import json
import math
import os
import random
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import wave
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _resolve_baseline_root() -> Path:
    override = os.environ.get("KINOCUT_BASELINE_ROOT")
    if override:
        return Path(override).resolve()
    try:
        out = subprocess.check_output(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(WORKTREE_ROOT),
            text=True,
        )
        for line in out.splitlines():
            if line.startswith("worktree "):
                return Path(line.split(" ", 1)[1].strip()).resolve()
    except (OSError, subprocess.CalledProcessError):
        pass
    return WORKTREE_ROOT


WORKTREE_ROOT = Path(__file__).resolve().parents[1]
MASTER_ROOT = _resolve_baseline_root()
RESULTS_PATH = Path(__file__).resolve().parent / "v25_hotpaths_results.json"
ITERATIONS = 5

# Ensure provenance resolves to this worktree before importing kinocut.
if str(WORKTREE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKTREE_ROOT))

import kinocut  # noqa: E402
from kinocut.audio_sync import onsets as onsets_mod  # noqa: E402
from kinocut.audio_sync import phase_stack as phase_stack_mod  # noqa: E402
from kinocut.engine_resize import _axis_energies  # noqa: E402
from kinocut.publication import _ledger as ledger_mod  # noqa: E402
from kinocut.request_log import _tail_records  # noqa: E402
from kinocut.visual_intelligence import analysis as va_mod  # noqa: E402
from kinocut_sound.defaults import DEFAULT_MIX_DUCK_THRESHOLD  # noqa: E402
from kinocut_sound.mix import layer_ducking as duck_mod  # noqa: E402
from kinocut_sound.mix import layers as layers_mod  # noqa: E402
from kinocut_sound.mix.pcm_ops import _scale_sample  # noqa: E402
from kinocut_sound.voice_consistency import distinctiveness as dist_mod  # noqa: E402
from kinocut_sound.world.layers import DuckingContract  # noqa: E402


def _median_ms(fn: Callable[[], Any], runs: int = ITERATIONS) -> float:
    samples: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return round(statistics.median(samples), 4)


def _entry(name: str, before_ms: float, after_ms: float, **meta: Any) -> dict[str, Any]:
    speedup = round(before_ms / after_ms, 2) if after_ms > 0 else None
    delta_pct = round(((after_ms - before_ms) / before_ms) * 100.0, 2) if before_ms > 0 else None
    row: dict[str, Any] = {
        "name": name,
        "before_ms": round(before_ms, 4),
        "after_ms": round(after_ms, 4),
        "speedup": speedup,
        "delta_pct": delta_pct,
    }
    row.update(meta)
    return row


# ---------------------------------------------------------------------------
# Verbatim reference baselines (pre-vectorization pure-Python / scipy)
# ---------------------------------------------------------------------------


def _ref_frame_mad_and_shift(prev: bytes, curr: bytes, width: int, height: int) -> tuple[float, float, float]:
    total = width * height
    if total <= 0 or len(prev) < total or len(curr) < total:
        return 0.0, 0.0, 0.0
    mad_sum = left_diff = right_diff = top_diff = bottom_diff = 0
    half_x, half_y = width // 2, height // 2
    for y in range(height):
        row_off = y * width
        for x in range(width):
            diff = abs(curr[row_off + x] - prev[row_off + x])
            mad_sum += diff
            if x < half_x:
                left_diff += diff
            else:
                right_diff += diff
            if y < half_y:
                top_diff += diff
            else:
                bottom_diff += diff
    mad = mad_sum / total
    norm = max(1.0, float(mad_sum))
    return (
        mad,
        max(-1.0, min(1.0, (right_diff - left_diff) / norm)),
        max(-1.0, min(1.0, (bottom_diff - top_diff) / norm)),
    )


def _ref_biquad_py(samples: array, rate: int, cutoff: float, *, highpass: bool = False) -> array:
    edge, middle, _, feedback1, feedback2 = onsets_mod._biquad_coeffs(rate, cutoff, highpass)
    state1 = state2 = 0.0
    result = array("f")
    for sample in samples:
        filtered = edge * sample + state1
        state1 = middle * sample - feedback1 * filtered + state2
        state2 = edge * sample - feedback2 * filtered
        result.append(filtered)
    return result


def _ref_envelope_py(pcm: array, low: int, high: int, rate: int, hop: int) -> list[float]:
    for _ in range(2):
        pcm = _ref_biquad_py(_ref_biquad_py(pcm, rate, low, highpass=True), rate, high)
    return [
        math.sqrt(sum(value * value for value in pcm[start : start + hop]) / hop) for start in range(0, len(pcm), hop)
    ]


def _ref_duck_pcm_py(
    samples: array, detector: array, channels: int, sample_rate_hz: int, contract: DuckingContract
) -> dict:
    envelope = duck_mod._Envelope(duck_mod.ducking_parameters(contract, sample_rate_hz))
    for index in range(0, len(detector), channels):
        level = max(abs(detector[index + ch]) for ch in range(channels)) / 32768.0
        gain = envelope.step(level > DEFAULT_MIX_DUCK_THRESHOLD)
        for ch in range(channels):
            samples[index + ch] = _scale_sample(samples[index + ch], gain)
    return envelope.summary()


def _ref_fill_layer_py(
    samples: array, channels: int, target_frames: int, mode: str, crossfade_frames: int | None
) -> array:
    source_frames = len(samples) // channels
    plan = layers_mod.fill_plan(source_frames, target_frames, mode, crossfade_frames)
    canvas = array("h", [0]) * (target_frames * channels)
    count = min(len(samples), len(canvas))
    canvas[:count] = samples[:count]
    for repeat in range(1, plan["copies"]):
        start = repeat * plan["step_frames"]
        for frame in range(min(source_frames, target_frames - start)):
            alpha = (frame + 1) / crossfade_frames if frame < crossfade_frames else 1
            for ch in range(channels):
                index = (start + frame) * channels + ch
                value = samples[frame * channels + ch]
                if alpha != 1:
                    value = round(canvas[index] * (1 - alpha) + value * alpha)
                canvas[index] = max(-32768, min(32767, value))
    return canvas


def _ref_distinctiveness_features_py(samples: tuple[int, ...], sample_rate: int) -> tuple[float, float, float, float]:
    n = len(samples)
    if n == 0:
        return (0.0, 0.0, 0.0, 0.0)
    rms = math.sqrt(sum(s * s for s in samples) / n) / 32768.0
    zcr = sum(1 for i in range(1, n) if (samples[i - 1] >= 0) != (samples[i] >= 0)) / n
    highband = sum(abs(samples[i] - samples[i - 1]) for i in range(1, n)) / ((n - 1) * 65536.0) if n > 1 else 0.0
    factor = max(1, sample_rate // 5512)
    ds = samples[: 1024 * factor : factor]
    ds_rate = sample_rate / factor
    min_lag = max(1, int(ds_rate / 400))
    max_lag = min(len(ds) - 1, max(min_lag + 1, int(ds_rate / 80)))
    w = len(ds)
    denom = sum(s * s for s in ds) or 1.0
    best = 0.0
    for lag in range(min_lag, max_lag + 1):
        corr = sum(ds[i] * ds[i + lag] for i in range(w - lag))
        best = max(best, corr / denom)
    return (rms, zcr, highband, max(0.0, min(1.0, best)))


def _ref_phase_stack_accumulate_and_write_py(path: Path, samples: array, add: array, rate: int) -> None:
    target = array("d", samples)
    overlap = min(len(add), len(target))
    for i in range(overlap):
        target[i] += add[i]
    target.extend(add[i] for i in range(overlap, len(add)))
    max_pos = min(32767, math.floor(32768 * 0.944))
    max_neg = math.floor(32768 * 0.944)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, rate, len(target), "NONE", "not compressed"))
        for start in range(0, len(target), 32768):
            pcm = array(
                "h", (max(-max_neg, min(max_pos, round(v * 0.85 * 32768))) for v in target[start : start + 32768])
            )
            if sys.byteorder == "big":
                pcm.byteswap()
            stream.writeframesraw(pcm.tobytes())


def _ref_axis_energies_py(frames: list[bytes], w: int, h: int) -> tuple[list[float], list[float]]:
    col_energy = [0.0] * w
    row_energy = [0.0] * h
    for idx, frame in enumerate(frames):
        prev = frames[idx - 1] if idx > 0 else None
        for y in range(h):
            row_off = y * w
            for x in range(w):
                px = frame[row_off + x]
                edge = abs(px - frame[row_off + x - 1]) if x > 0 else 0
                if y > 0:
                    edge += abs(px - frame[row_off - w + x])
                motion = abs(px - prev[row_off + x]) * 2 if prev is not None else 0
                val = float(edge + motion)
                col_energy[x] += val
                row_energy[y] += val
    return col_energy, row_energy


def _ref_ledger_entries_uncached(path: str) -> frozenset[tuple[str, tuple[int, ...]]]:
    rows = set()
    with open(path, "rb") as stream:
        raw = stream.read()
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        if not line:
            continue
        row = json.loads(line)
        rows.add((str(row["path"]), tuple(int(v) for v in row["id"])))
    return frozenset(rows)


def _ref_tail_full_scan(path: Path, limit: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))
    return records[-limit:]


# ---------------------------------------------------------------------------
# Subprocess benchmarks (cold onsets & cold CLI)
# ---------------------------------------------------------------------------


def _cold_onsets_ms(*, use_scipy: bool) -> float:
    if use_scipy:
        # Measure realistic cold import + first call of scipy inside _envelope.
        body = (
            "import math, time\nfrom array import array\n"
            "import numpy as np\n"
            "from kinocut.audio_sync.onsets import _biquad_coeffs\n"
            "pcm = array('f', (0.5*math.sin(math.tau*220*i/48000) for i in range(48000)))\n"
            "x = np.frombuffer(pcm, dtype=pcm.typecode).astype(np.float64)\n"
            "t0 = time.perf_counter()\n"
            "from scipy import signal\n"
            "b1,m1,e1,a11,a12 = _biquad_coeffs(48000, 180, highpass=True)\n"
            "b2,m2,e2,a21,a22 = _biquad_coeffs(48000, 2000, highpass=False)\n"
            "sos = np.array([[b1,m1,e1,1,a11,a12],[b2,m2,e2,1,a21,a22],[b1,m1,e1,1,a11,a12],[b2,m2,e2,1,a21,a22]])\n"
            "f = signal.sosfilt(sos, x)\n"
            "_ = np.sqrt((f[:(f.size//48)*48].reshape(-1,48)**2).mean(axis=1)).tolist()\n"
            "print((time.perf_counter()-t0)*1000.0)\n"
        )
    else:
        body = (
            "import math, time\nfrom array import array\n"
            "from kinocut.audio_sync.onsets import _envelope\n"
            "pcm = array('f', (0.5*math.sin(math.tau*220*i/48000) for i in range(48000)))\n"
            "t0 = time.perf_counter()\n"
            "_envelope(pcm, 180, 2000, 48000, 48)\n"
            "print((time.perf_counter()-t0)*1000.0)\n"
        )
    env = {**os.environ, "PYTHONPATH": str(WORKTREE_ROOT)}
    times = []
    for _ in range(ITERATIONS):
        proc = subprocess.run(
            [sys.executable, "-c", body],
            cwd=str(WORKTREE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        times.append(float(proc.stdout.strip()))
    return round(statistics.median(times), 4)


def _cold_import_server_ms(root: Path) -> float:
    body = "import time\nt0 = time.perf_counter()\nimport kinocut.server\nprint((time.perf_counter()-t0)*1000.0)\n"
    env = {**os.environ, "PYTHONPATH": str(root)}
    times = []
    for _ in range(ITERATIONS):
        proc = subprocess.run(
            [sys.executable, "-c", body],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        times.append(float(proc.stdout.strip()))
    return round(statistics.median(times), 4)


def _bench_cli_subprocess(root: Path, argv: list[str]) -> float:
    env = {**os.environ, "PYTHONPATH": str(root)}
    times = []
    for _ in range(ITERATIONS):
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "kinocut", *argv],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        times.append((time.perf_counter() - t0) * 1000.0)
        assert proc.returncode == 0
    return round(statistics.median(times), 4)


def _make_wav_bytes(samples: list[int], rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def main() -> None:
    print(f"PROVENANCE kinocut.__file__ = {kinocut.__file__}")
    rng = random.Random(20261225)
    results: list[dict[str, Any]] = []

    # 1. visual_intelligence.analysis._frame_mad_and_shift (160x90 gray)
    w, h = 160, 90
    prev = bytes(rng.randrange(256) for _ in range(w * h))
    curr = bytes(rng.randrange(256) for _ in range(w * h))
    results.append(
        _entry(
            "visual_intelligence.analysis._frame_mad_and_shift",
            _median_ms(lambda: _ref_frame_mad_and_shift(prev, curr, w, h)),
            _median_ms(lambda: va_mod._frame_mad_and_shift(prev, curr, w, h)),
            fixture="160x90 uint8 gray frame pair",
        )
    )

    # 2. audio_sync.onsets._envelope (cold first-call vs scipy & warm vs pure-Python)
    pcm_f = array("f", (0.5 * math.sin(math.tau * 220 * i / 48000) for i in range(48000)))
    results.append(
        _entry(
            "audio_sync.onsets._envelope (cold first-call)",
            _cold_onsets_ms(use_scipy=True),
            _cold_onsets_ms(use_scipy=False),
            fixture="1s @ 48kHz mono f32, subprocess cold first-call",
        )
    )
    onsets_mod._envelope(pcm_f, 180, 2000, 48000, 48)  # warm up lru_cache tables
    results.append(
        _entry(
            "audio_sync.onsets._envelope (warm)",
            _median_ms(lambda: _ref_envelope_py(pcm_f, 180, 2000, 48000, 48)),
            _median_ms(lambda: onsets_mod._envelope(pcm_f, 180, 2000, 48000, 48)),
            fixture="1s @ 48kHz mono f32, snare band 180-2000Hz",
        )
    )

    # 3. kinocut_sound.mix.layer_ducking.duck_pcm_in_place (1s stereo @ 48kHz)
    contract = DuckingContract(
        source_bus_id="dialogue",
        target_bus_id="ambience",
        attenuation_db=8.0,
        attack_ms=5,
        release_ms=20,
        recovery_ms=20,
    )
    n_duck = 48000 * 2
    detector = array("h", (16000 if (i // 8000) % 2 == 0 else 0 for i in range(n_duck)))
    base_duck = array("h", (rng.randint(-12000, 12000) for _ in range(n_duck)))
    results.append(
        _entry(
            "kinocut_sound.mix.layer_ducking.duck_pcm_in_place",
            _median_ms(lambda: _ref_duck_pcm_py(array("h", base_duck), detector, 2, 48000, contract)),
            _median_ms(lambda: duck_mod.duck_pcm_in_place(array("h", base_duck), detector, 2, 48000, contract)),
            fixture="1s stereo @ 48kHz PCM16, alternating active/quiet",
        )
    )

    # 4. kinocut_sound.mix.layers.fill_layer (4s target from 0.2s stereo loop @ 48kHz)
    src_fill = array("h", (rng.randint(-16000, 16000) for _ in range(9600 * 2)))
    results.append(
        _entry(
            "kinocut_sound.mix.layers.fill_layer",
            _median_ms(lambda: _ref_fill_layer_py(src_fill, 2, 192000, "loop", 480)),
            _median_ms(lambda: layers_mod.fill_layer(src_fill, 2, 192000, "loop", 480)),
            fixture="0.2s -> 4.0s stereo loop @ 48kHz, 480f crossfade",
        )
    )

    # 5. kinocut_sound.voice_consistency.distinctiveness (1s @ 22.05kHz pair)
    wav_a = _make_wav_bytes([int(18000 * math.sin(math.tau * 210 * i / 22050)) for i in range(22050)])
    wav_b = _make_wav_bytes([int(18000 * math.sin(math.tau * 140 * i / 22050)) for i in range(22050)])
    parsed_a, rate_a = dist_mod._parse_wav(wav_a)
    parsed_b, rate_b = dist_mod._parse_wav(wav_b)
    results.append(
        _entry(
            "kinocut_sound.voice_consistency.distinctiveness",
            _median_ms(
                lambda: (
                    _ref_distinctiveness_features_py(parsed_a, rate_a),
                    _ref_distinctiveness_features_py(parsed_b, rate_b),
                )
            ),
            _median_ms(lambda: dist_mod.spectral_distance(wav_a, wav_b)),
            fixture="two 1s @ 22.05kHz mono PCM16 WAVs",
        )
    )

    # 6. audio_sync.phase_stack (_accumulate + _write_wav, 1s @ 48kHz)
    ps_base = array("d", (rng.uniform(-0.5, 0.5) for _ in range(48000)))
    ps_add = array("f", (rng.uniform(-0.5, 0.5) for _ in range(48000)))
    with tempfile.TemporaryDirectory(prefix="bench_ps_") as tmp:
        ps_counter = 0

        def _ps_after() -> None:
            nonlocal ps_counter
            ps_counter += 1
            buf = array("d", ps_base)
            phase_stack_mod._accumulate(buf, ps_add, 1)
            phase_stack_mod._write_wav(Path(tmp) / f"np_{ps_counter}.wav", buf, 48000, 0.85, 0.944)

        out_py_idx = 0

        def _ps_before() -> None:
            nonlocal out_py_idx
            out_py_idx += 1
            _ref_phase_stack_accumulate_and_write_py(Path(tmp) / f"py_{out_py_idx}.wav", ps_base, ps_add, 48000)

        results.append(
            _entry(
                "audio_sync.phase_stack",
                _median_ms(_ps_before),
                _median_ms(_ps_after),
                fixture="1s @ 48kHz accumulate + PCM16 WAV emit",
            )
        )

    # 7. engine_resize._axis_energies (8 frames of 96x54 gray)
    rw, rh = 96, 54
    resize_frames = [bytes(rng.randrange(256) for _ in range(rw * rh)) for _ in range(8)]
    results.append(
        _entry(
            "engine_resize._axis_energies",
            _median_ms(lambda: _ref_axis_energies_py(resize_frames, rw, rh)),
            _median_ms(lambda: _axis_energies(resize_frames, rw, rh)),
            fixture="8 frames of 96x54 uint8 gray",
        )
    )

    # 8. publication._ledger (_entries / owns with 2000 rows)
    with tempfile.TemporaryDirectory(prefix="bench_ledger_") as tmp:
        old_state = os.environ.get("KINOCUT_STATE_DIR")
        os.environ["KINOCUT_STATE_DIR"] = tmp
        try:
            ledger_path = Path(tmp) / "outputs.jsonl"
            sample_file = Path(tmp) / "owned.mp4"
            sample_file.write_bytes(b"ok")
            st = os.stat(sample_file)
            lines = [
                json.dumps({"path": f"{tmp}/fake_{i}.mp4", "id": [1, i, 123, 456]}, separators=(",", ":"))
                for i in range(1999)
            ]
            lines.append(
                json.dumps(
                    {"path": os.path.realpath(sample_file), "id": [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]},
                    separators=(",", ":"),
                )
            )
            ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            ledger_mod._cached = None
            ledger_mod._entries()  # warm stat-cache after first read
            results.append(
                _entry(
                    "publication._ledger._entries/owns",
                    _median_ms(lambda: _ref_ledger_entries_uncached(str(ledger_path))),
                    _median_ms(lambda: ledger_mod.owns(str(sample_file))),
                    fixture="2000-entry outputs.jsonl (warm stat-cache)",
                )
            )
        finally:
            if old_state is None:
                os.environ.pop("KINOCUT_STATE_DIR", None)
            else:
                os.environ["KINOCUT_STATE_DIR"] = old_state

    # 9. request_log._tail_records (opt-in diagnostic log, 10000 rows, limit=25)
    with tempfile.TemporaryDirectory(prefix="bench_reqlog_") as tmp:
        log_path = Path(tmp) / "requests.jsonl"
        rows = [
            json.dumps({"seq": i, "tool": "info", "ok": True, "ms": 12.3, "note": "sample"}, separators=(",", ":"))
            for i in range(10000)
        ]
        log_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        results.append(
            _entry(
                "request_log._tail_records",
                _median_ms(lambda: _ref_tail_full_scan(log_path, 25)),
                _median_ms(lambda: _tail_records(log_path, 25)),
                fixture="10000-line JSONL, tail limit=25",
                scope="opt-in diagnostic log (KINOCUT_REQUEST_LOG)",
            )
        )

    # 10. Cold CLI subprocesses & cold MCP server import: master vs worktree
    cli_results: list[dict[str, Any]] = []
    for argv in (["--version"], ["--help"], ["info", "--help"], ["trim", "--help"]):
        label = f"cli {' '.join(argv)}"
        before_cli = _bench_cli_subprocess(MASTER_ROOT, argv)
        after_cli = _bench_cli_subprocess(WORKTREE_ROOT, argv)
        cli_results.append(
            _entry(
                label,
                before_cli,
                after_cli,
                baseline_root="<baseline>",
                worktree_root="<worktree>",
            )
        )
    cli_results.append(
        _entry(
            "import kinocut.server (cold)",
            _cold_import_server_ms(MASTER_ROOT),
            _cold_import_server_ms(WORKTREE_ROOT),
            baseline_root="<baseline>",
            worktree_root="<worktree>",
        )
    )

    payload = {
        "schema_version": 1,
        "iterations": ITERATIONS,
        "statistic": "median",
        "python": sys.version.split()[0],
        "kinocut_file": "<worktree>/kinocut/__init__.py",
        "worktree_root": "<worktree>",
        "master_root": "<baseline>",
        "hotpaths": results,
        "cold_cli": cli_results,
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {RESULTS_PATH}")
    for row in [*results, *cli_results]:
        print(f"  {row['name']:52s} {row['before_ms']:8.3f} -> {row['after_ms']:8.3f} ms  ({row['speedup']}x)")


if __name__ == "__main__":
    main()
