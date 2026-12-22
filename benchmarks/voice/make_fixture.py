#!/usr/bin/env python3
"""V01.4 development fixture generator (frame-ID oracle source), parameterised by size, rate and length.

Zero-based source frame ids are encoded as 9 high-contrast bit cells (bottom band) with two white
guard cells; a per-frame 4 kHz click gives an audiovisual sync marker (sample_rate/fps audio
samples per video frame). Deterministic, no network, no spend, no fonts.

Default arguments reproduce the V01 geometry (1920x1080, 24 fps, 16 s, fixed GOP 48). Any size works:
the band, cells and guards are placed proportionally, and the reader (frame_ids.py) reads the
geometry back from the manifest, so a 192x108 test fixture judges exactly like the 1080p one.
Writes <name>.mp4 + <name>_manifest.json (sha256, ffprobe profile, keyframe list, geometry, oracle cuts).

Usage: make_fixture.py --out-dir DIR [--name fixture] [--width 1920 --height 1080 --fps 24 --seconds 16]
                       [--crf 18] [--gop 48]
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys

import numpy as np


def geometry(width: int, height: int, cells: int = 9) -> dict:
    """Bit-cell band geometry for any frame size (same proportions as the V01 1080p fixture)."""
    band_y0, band_y1 = int(height * 880 / 1080) // 2 * 2, int(height * 1000 / 1080) // 2 * 2
    pitch, cell_w, cell_x0 = width // 16, width // 24, width // 12
    guards = ((width * 40 // 1920, width * 120 // 1920), (width * 1280 // 1920, width * 1360 // 1920))
    return {
        "band_y": [band_y0, band_y1],
        "cells_x": [[cell_x0 + k * pitch, cell_x0 + k * pitch + cell_w] for k in range(cells)],
        "guards_x": [list(g) for g in guards],
        "bit_order": "LSB at leftmost cell",
        "white_means": 1,
    }


def frame_gray(n: int, width: int, height: int, geo: dict) -> bytes:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    luma = 46 + 30 * (xx / width) + 18 * np.sin(2 * math.pi * n / 48 + yy / (height / 4))  # moving low-contrast texture
    frame = luma.astype(np.uint8)
    y0, y1 = geo["band_y"]
    frame[y0:y1, :] = 16
    inset = max(1, (y1 - y0) // 5)
    for gx0, gx1 in geo["guards_x"]:
        frame[y0 + inset : y1 - inset, gx0:gx1] = 235
    for k, (cx0, cx1) in enumerate(geo["cells_x"]):
        if (n >> k) & 1:
            frame[y0 + inset : y1 - inset, cx0:cx1] = 235
    return frame.tobytes()


def audio_stereo(frames: int, fps: int, sample_rate: int) -> np.ndarray:
    samples_per_frame = sample_rate // fps
    total = frames * samples_per_frame
    t = np.arange(total, dtype=np.float32) / sample_rate
    left, right = 0.08 * np.sin(2 * math.pi * 220 * t), 0.04 * np.sin(2 * math.pi * 330 * t)
    click_n = 144
    ramp = 0.5 - 0.5 * np.cos(2 * math.pi * np.arange(click_n) / click_n)  # raised cosine, limits pre-echo
    click = 0.5 * ramp * np.sin(2 * math.pi * 4000 * np.arange(click_n) / sample_rate)
    for n in range(frames):
        s = n * samples_per_frame
        left[s : s + click_n] += click
        right[s : s + click_n] += click
    return np.stack([left, right], axis=1)


def build(
    out_dir: str,
    *,
    name: str = "fixture",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
    seconds: int = 16,
    crf: int = 18,
    gop: int = 48,
    cuts: list | None = None,
) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    geo = geometry(width, height)
    frames, sample_rate = fps * seconds, 48000
    mp4 = os.path.join(out_dir, f"{name}.mp4")
    raw_audio = os.path.join(out_dir, f"{name}_audio_f32le.raw")
    audio_stereo(frames, fps, sample_rate).astype(np.float32).tofile(raw_audio)
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-f",
        "f32le",
        "-ar",
        str(sample_rate),
        "-ac",
        "2",
        "-i",
        raw_audio,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(gop),
        "-x264-params",
        f"keyint={gop}:min-keyint={gop}:scenecut=0",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        str(sample_rate),
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-t",
        str(seconds),
        mp4,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for n in range(frames):
        proc.stdin.write(frame_gray(n, width, height, geo))
    proc.stdin.close()
    if proc.wait() != 0:
        sys.exit("ffmpeg failed")
    os.remove(raw_audio)
    with open(mp4, "rb") as handle:
        sha = hashlib.sha256(handle.read()).hexdigest()
    probe = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", mp4],
            capture_output=True,
            text=True,
        ).stdout
    )
    decoded = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=key_frame", "-of", "csv=p=0", mp4],
        capture_output=True,
        text=True,
    ).stdout.split()
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    manifest = {
        "file": mp4,
        "sha256": sha,
        "bytes": os.path.getsize(mp4),
        "profile": {
            "width": video["width"],
            "height": video["height"],
            "codec": video["codec_name"],
            "pix_fmt": video["pix_fmt"],
            "r_frame_rate": video["r_frame_rate"],
            "duration_s": float(video["duration"]),
            "audio": {"codec": audio["codec_name"], "sample_rate": audio["sample_rate"], "channels": audio["channels"]},
        },
        "decoded_frames": len(decoded),
        "fps": fps,
        "seconds": seconds,
        "gop": gop,
        "frame_id_geometry": {
            **geo,
            "width": width,
            "height": height,
            "sample_rate": sample_rate,
            "samples_per_frame": sample_rate // fps,
        },
        "audio_markers": {"per_frame_click": {"hz": 4000, "samples": 144, "at_sample": "n*samples_per_frame"}},
        "oracle": cuts
        or [
            {"cut_half_open": [53, 77], "expect_frames": frames - 24},
            {"cut_half_open": [54, 78], "expect_frames": frames - 24},
        ],
        "generator": "benchmarks/voice/make_fixture.py",
    }
    with open(os.path.join(out_dir, f"{name}_manifest.json"), "w") as handle:
        json.dump(manifest, handle, indent=1)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--name", default="fixture")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--seconds", type=int, default=16)
    parser.add_argument("--crf", type=int, default=18)
    parser.add_argument("--gop", type=int, default=48)
    args = parser.parse_args()
    manifest = build(**vars(args))
    print(json.dumps({k: manifest[k] for k in ("sha256", "bytes", "decoded_frames")}, indent=1))


if __name__ == "__main__":
    main()
