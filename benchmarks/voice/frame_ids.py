#!/usr/bin/env python3
"""Frame-ID oracle readers: decode every frame (gray), read the 9 bit cells + 2 guards, return the decoded
source frame id per output frame; plus audio-onset sync per frame (click at every frame start).

Geometry comes from the manifest written by make_fixture.py (any size), or from the V01 1080p default.
"""

import json
import os
import subprocess

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_GEOMETRY = {
    "width": 1920,
    "height": 1080,
    "sample_rate": 48000,
    "samples_per_frame": 2000,
    "band_y": [880, 1000],
    "cells_x": [[160 + k * 120, 160 + k * 120 + 80] for k in range(9)],
    "guards_x": [[40, 120], [1280, 1360]],
}


def load_geometry(manifest_path: str | None) -> dict:
    if not manifest_path or not os.path.exists(manifest_path):
        return dict(DEFAULT_GEOMETRY)
    with open(manifest_path) as handle:
        geo = json.load(handle)["frame_id_geometry"]
    return {**DEFAULT_GEOMETRY, **geo}


def _sample(row: np.ndarray, x0: int, x1: int) -> int:
    """Mean luma over the middle half of a cell (robust to a one-pixel edge after re-encoding)."""
    quarter = max(1, (x1 - x0) // 4)
    return int(row[x0 + quarter : x1 - quarter].mean())


def read_frame_ids(path: str, geometry: dict | None = None, *, cfr_fps: float | None = None) -> dict:
    geo = geometry or DEFAULT_GEOMETRY
    width, height = geo["width"], geo["height"]
    cy = (geo["band_y"][0] + geo["band_y"][1]) // 2
    vf = ["-vf", f"fps={cfr_fps},format=gray"] if cfr_fps else ["-vf", "format=gray"]
    p = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", path, "-an", *vf, "-f", "rawvideo", "pipe:1"], stdout=subprocess.PIPE
    )
    ids, bad_guards, margins = [], 0, []
    nbytes = width * height
    while True:
        buf = p.stdout.read(nbytes)
        if len(buf) < nbytes:
            break
        row = np.frombuffer(buf, dtype=np.uint8)[cy * width : (cy + 1) * width]
        guards = [_sample(row, x0, x1) for x0, x1 in geo["guards_x"]]
        if min(guards) < 200:
            bad_guards += 1
        cells = [_sample(row, x0, x1) for x0, x1 in geo["cells_x"]]
        margins.append(min(abs(v - 128) for v in cells))
        ids.append(sum((1 if v > 128 else 0) << k for k, v in enumerate(cells)))
    p.wait()
    return {
        "ids": ids,
        "count": len(ids),
        "bad_guard_frames": bad_guards,
        "min_cell_margin": int(min(margins)) if margins else None,
    }


def audio_onset_offsets(path: str, nframes: int, geometry: dict | None = None) -> list[float]:
    """Per frame, the click onset's offset in frames (+ = late); a frame without a click is ``nan``."""
    geo = geometry or DEFAULT_GEOMETRY
    sr, spf = geo["sample_rate"], geo["samples_per_frame"]
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "pipe:1"],
        capture_output=True,
    ).stdout
    x = np.frombuffer(raw, dtype=np.float32)
    k = 32
    env = np.convolve(np.abs(x), np.ones(k) / k, mode="same")
    thr, window = 0.2, int(spf * 0.9)
    frames_off: list[float] = []
    for i in range(nframes):
        c = i * spf
        lo, hi = max(0, c - window), min(len(env), c + window)
        seg = env[lo:hi]
        if not (seg > thr).any():
            frames_off.append(float("nan"))
            continue
        idx = int(np.argmax(seg > thr))
        j = idx
        while j > 0 and seg[j - 1] > thr * 0.25:
            j -= 1
        frames_off.append((int(lo + j) - c) / spf)
    return frames_off


def audio_sync(path: str, nframes: int, geometry: dict | None = None) -> dict:
    frames_off = audio_onset_offsets(path, nframes, geometry)
    offs = [f for f in frames_off if f == f]  # frames that carried a click
    return {
        "frames_checked": nframes,
        "frames_with_click": len(offs),
        "missing": nframes - len(offs),
        "max_abs_offset_samples": int(max(abs(o) for o in offs) * (geometry or DEFAULT_GEOMETRY)["samples_per_frame"])
        if offs
        else None,
        "max_abs_offset_frames": round(max(abs(f) for f in offs), 4) if offs else None,
        "within_one_frame": sum(1 for f in offs if abs(f) <= 1.0),
    }


def first_video_pts(path: str) -> float:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pts_time",
            "-of",
            "csv=p=0",
            path,
        ],
        capture_output=True,
        text=True,
    ).stdout
    return float(out.split()[0])


def sha256(path: str) -> str:
    import hashlib

    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def judge(output: str, cut: list[int], frame_count: int, geometry: dict | None, fps: float | None = None) -> dict:
    """Run the gate for one half-open cut: exact ids, frame count, guards, audio onset, first pts."""
    expect = list(range(0, cut[0])) + list(range(cut[1], frame_count))
    ids = read_frame_ids(output, geometry, cfr_fps=fps)
    syn = audio_sync(output, ids["count"], geometry)
    return {
        "cut": cut,
        "decoded_frames": ids["count"],
        "expect_frames": len(expect),
        "ids_exact": ids["ids"] == expect,
        "seam": ids["ids"][max(0, cut[0] - 2) : cut[0] + 2],
        "bad_guard_frames": ids["bad_guard_frames"],
        "min_cell_margin": ids["min_cell_margin"],
        "audio_max_offset_frames": syn["max_abs_offset_frames"],
        "audio_within_one_frame": f"{syn['within_one_frame']}/{ids['count']}",
        "first_video_pts": first_video_pts(output),
        "pass": ids["ids"] == expect and ids["bad_guard_frames"] == 0 and (syn["max_abs_offset_frames"] or 0) <= 1.0,
    }
