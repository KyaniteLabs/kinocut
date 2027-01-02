#!/usr/bin/env python3
"""Measure each optional model path on the fixed fixture: what the package obtains, and one run.

    python scripts/check_model_paths.py --tree . --out evidence/model-paths --cpu
    python scripts/check_model_paths.py --tree ../v2.6.1 --out evidence/model-paths-v2.6.1 --cpu \
        --lfm3-dir /path/to/LFM3-Audio-2B [--paths transcribe,stems,lfm3-audio] [--cache-dir DIR]

For every path it writes ``<out>/<path>.json`` (package versions, each weight file's bytes and sha256 as the
package obtained it, the run's result) and ``<out>/SHA256SUMS`` over every file it wrote, then prints one
line per path. Exit 0 when every requested path ran and matches ``kinocut/ai_engine/model_identity.json``
when the tree has that record, 1 on a mismatch, 2 when a path could not run (for example no ``--lfm3-dir``).

The tree under test is imported, not the installed kinocut: ``--tree`` goes first on ``sys.path`` and the
script stops unless ``kinocut.__file__`` lies inside it, so the same command measures a release tag and a PR
head. Weight files come from each package's own loader into a fresh cache unless ``--cache-dir`` is given.
``--cpu`` hides CUDA so both runs use the same fp32 kernels; thread counts are pinned for the same reason.

Fixture ``tests/fixtures/model_paths/speech_bass_drums_44k1.wav`` (6.5 s, 44.1 kHz, mono PCM16) is an espeak
en-us read of "The quick brown fox jumps over the lazy dog while the quiet river keeps flowing." over a gated
82/110 Hz bass line and decaying noise clicks, peak 0.8. It feeds all three paths: words for the two ASR
backends, three source families for Demucs.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import sys
import time
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = REPO_ROOT / "tests/fixtures/model_paths/speech_bass_drums_44k1.wav"
RECORD = Path("kinocut/ai_engine/model_identity.json")
SENTENCE = "The quick brown fox jumps over the lazy dog while the quiet river keeps flowing."
PATHS = ("transcribe", "stems", "lfm3-audio")
PACKAGES = (
    "openai-whisper",
    "demucs",
    "torch",
    "torchaudio",
    "torchcodec",
    "transformers",
    "accelerate",
    "librosa",
    "soundfile",
    "safetensors",
    "numpy",
)
STEMS = ("vocals", "drums", "bass", "other")


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _file_row(path: Path, base: Path | None = None) -> dict:
    row = {"file": path.relative_to(base).as_posix() if base else path.name, "bytes": path.stat().st_size}
    row["sha256"] = _sha256(path)
    return row


def _versions() -> dict[str, str | None]:
    rows = {}
    for name in PACKAGES:
        try:
            rows[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            rows[name] = None
    return rows


def _word_recall(transcript: str) -> float:
    expected = re.findall(r"[a-z']+", SENTENCE.lower())
    heard = set(re.findall(r"[a-z']+", transcript.lower()))
    return round(sum(word in heard for word in expected) / len(expected), 4)


def _load_kinocut(tree: Path) -> None:
    sys.path.insert(0, str(tree))
    os.environ.setdefault("KINOCUT_STATE_DIR", str(Path(tempfile.mkdtemp(prefix="kc_state_")) / "state"))
    os.environ.setdefault("KINOCUT_DATA_DIR", str(Path(tempfile.mkdtemp(prefix="kc_data_")) / "data"))
    import kinocut

    source = Path(kinocut.__file__).resolve()
    if tree.resolve() not in source.parents:
        sys.exit(f"kinocut was imported from {source}, not from --tree {tree}; refusing to measure the wrong code")
    print(f"kinocut {getattr(kinocut, '__version__', '?')} from {source}")


def check_transcribe(fixture: Path, out: Path) -> dict:
    from kinocut.ai_engine import transcribe

    started = time.perf_counter()
    srt = out / "transcribe.srt"
    result = transcribe.ai_transcribe(str(fixture), output_srt=str(srt), backend="whisper")
    elapsed = round(time.perf_counter() - started, 2)

    import torch
    import whisper

    url = whisper._MODELS["base"]
    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    weight = Path(
        whisper._download(url, os.path.join(cache_home, "whisper"), False)
    )  # the package's own cache lookup; re-checks its digest
    return {
        "run": {
            "backend": "whisper",
            "model": "base",
            "device": "cpu" if not torch.cuda.is_available() else "cuda",
            "language": result["language"],
            "transcript": result["transcript"],
            "segments": len(result["segments"]),
            "word_recall_vs_fixture_sentence": _word_recall(result["transcript"]),
            "elapsed_s": elapsed,
            "srt": _file_row(srt),
        },
        "weights": [{**_file_row(weight), "url": url, "package_check": "sha256 against the digest in the URL path"}],
    }


def check_stems(fixture: Path, out: Path) -> dict:
    from kinocut.ai_engine import stem

    started = time.perf_counter()
    stems_dir = out / "stems"
    result = stem.ai_stem_separation(str(fixture), str(stems_dir))
    elapsed = round(time.perf_counter() - started, 2)

    import numpy as np
    import soundfile as sf
    import torch
    from demucs import pretrained

    remote = Path(pretrained.__file__).parent / "remote"
    found = re.search(r"'([0-9a-f]+)'", (remote / "htdemucs.yaml").read_text())
    if found is None:
        raise SystemExit(f"htdemucs.yaml names no model signature: {remote}")
    signature = found.group(1)
    root, filename = "", ""
    for line in (remote / "files.txt").read_text().splitlines():
        if line.startswith("root:"):
            root = line.split(":", 1)[1].strip()
        elif line.startswith(f"{signature}-"):
            filename = line.strip()
    if not (root and filename):
        raise SystemExit(f"demucs files.txt names no checkpoint for signature {signature}")
    weight = Path(torch.hub.get_dir()) / "checkpoints" / filename
    stems = []
    for name in STEMS:
        audio, rate = sf.read(result[name], dtype="float64", always_2d=True)
        stems.append(
            {
                "stem": name,
                "file": Path(result[name]).name,
                "bytes": Path(result[name]).stat().st_size,
                "sha256": _sha256(Path(result[name])),
                "sample_rate": rate,
                "rms": round(float(np.sqrt(np.mean(audio**2))), 6),
                "peak": round(float(np.max(np.abs(audio))), 6),
            }
        )
    return {
        "run": {
            "backend": "demucs.separate --name htdemucs",
            "device": "cpu" if not torch.cuda.is_available() else "cuda",
            "elapsed_s": elapsed,
            "stems": stems,
        },
        "weights": [
            {
                **_file_row(weight),
                "url": pretrained.ROOT_URL + root + filename,
                "package_check": "sha256 prefix after the dash in the file name (torch.hub check_hash=True)",
            }
        ],
    }


def check_lfm3(fixture: Path, out: Path, snapshot: Path) -> dict:
    from kinocut.ai_engine import transcribe

    started = time.perf_counter()
    result = transcribe.ai_transcribe(str(fixture), backend="lfm3-audio", language="en")
    elapsed = round(time.perf_counter() - started, 2)

    import torch

    files = [
        _file_row(path, snapshot)
        for path in sorted(snapshot.rglob("*"))
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(snapshot).parts)
    ]
    return {
        "run": {
            "backend": "lfm3-audio",
            "device": "cuda" if torch.cuda.is_available() else "cpu",
            "language": result["language"],
            "transcript": result["transcript"],
            "segments": len(result["segments"]),
            "word_recall_vs_fixture_sentence": _word_recall(result["transcript"]),
            "elapsed_s": elapsed,
        },
        "snapshot_files": files,
    }


def compare_with_record(measured: dict, row: dict) -> list[str]:
    """Names of every field where the measurement differs from the pinned-identity record."""
    problems = []
    pinned = row["package"]
    if "version" in pinned and measured["packages"].get(pinned["name"]) != pinned["version"]:
        problems.append(f"{pinned['name']} {measured['packages'].get(pinned['name'])} != pinned {pinned['version']}")
    if row["path"] != "lfm3-audio":
        want = row["weights"][0]
        got = measured["weights"][0]
        if (got["file"], got["bytes"], got["sha256"]) != (want["file"], want["bytes"], want["sha256"]):
            problems.append(
                f"weight {got['file']} {got['bytes']} B {got['sha256']} != pinned {want['file']} {want['bytes']} B {want['sha256']}"
            )
    else:
        if measured["snapshot_revision_checked_by_loader"] != pinned["revision"]:
            problems.append("loader did not check the pinned revision")
        pinned_files = {entry["file"]: entry["sha256"] for entry in (*row["weights"], *row["code"])}
        for entry in measured["snapshot_files"]:
            if entry["file"] in pinned_files and pinned_files[entry["file"]] != entry["sha256"]:
                problems.append(f"{entry['file']} {entry['sha256']} != pinned {pinned_files[entry['file']]}")
        missing = sorted(set(pinned_files) - {entry["file"] for entry in measured["snapshot_files"]})
        if missing:
            problems.append(f"pinned files missing from the snapshot: {', '.join(missing)}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tree", type=Path, default=REPO_ROOT, help="kinocut checkout to measure (default: this repo)")
    parser.add_argument("--out", type=Path, required=True, help="directory for the per-path JSON and SHA256SUMS")
    parser.add_argument(
        "--paths", default=",".join(PATHS), help="comma-separated subset of transcribe,stems,lfm3-audio"
    )
    parser.add_argument("--lfm3-dir", type=Path, help="staged LFM3-Audio-2B snapshot (sets KINOCUT_LFM3_AUDIO_DIR)")
    parser.add_argument("--cache-dir", type=Path, help="reuse this weight cache instead of a fresh temporary one")
    parser.add_argument("--cpu", action="store_true", help="hide CUDA so the run uses fp32 CPU kernels")
    parser.add_argument("--threads", type=int, default=8, help="OMP/MKL thread cap, so runs are comparable")
    args = parser.parse_args()

    requested = [name for name in args.paths.split(",") if name]
    unknown = sorted(set(requested) - set(PATHS))
    if unknown:
        sys.exit(f"unknown path(s): {', '.join(unknown)}")
    if not FIXTURE.is_file():
        sys.exit(f"fixture missing: {FIXTURE}")
    args.out.mkdir(parents=True, exist_ok=True)
    cache = args.cache_dir or Path(tempfile.mkdtemp(prefix="kc_weights_"))
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        {
            "XDG_CACHE_HOME": str(cache),
            "TORCH_HOME": str(cache / "torch"),
            "OMP_NUM_THREADS": str(args.threads),
            "MKL_NUM_THREADS": str(args.threads),
        }
    )
    if args.cpu:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
    if args.lfm3_dir:
        os.environ["KINOCUT_LFM3_AUDIO_DIR"] = str(args.lfm3_dir.resolve())
    _load_kinocut(args.tree.resolve())

    loader_pins = None
    record_path = args.tree.resolve() / RECORD
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.is_file() else None
    if record and "lfm3-audio" in requested:
        from kinocut.ai_engine import lfm3_audio

        loader_pins = lfm3_audio._pinned()[0] if hasattr(lfm3_audio, "_pinned") else None

    versions = _versions()
    status = 0
    for name in requested:
        if name == "lfm3-audio" and not args.lfm3_dir:
            print(f"{name}: SKIPPED (no --lfm3-dir)")
            status = max(status, 2)
            continue
        if name == "transcribe":
            measured = check_transcribe(FIXTURE, args.out)
        elif name == "stems":
            measured = check_stems(FIXTURE, args.out)
        else:
            measured = check_lfm3(FIXTURE, args.out, args.lfm3_dir.resolve())
            measured["snapshot_revision_checked_by_loader"] = loader_pins
        measured = {
            "path": name,
            "fixture": _file_row(FIXTURE),
            "packages": versions,
            "threads": args.threads,
            **measured,
        }
        row = next((item for item in (record or {}).get("paths", []) if item["path"] == name), None)
        measured["record"] = "absent in this tree" if record is None else ("row missing" if row is None else "present")
        problems = compare_with_record(measured, row) if row else []
        measured["matches_record"] = not problems if row else None
        measured["record_problems"] = problems
        target = args.out / f"{name}.json"
        target.write_text(json.dumps(measured, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        if problems:
            status = max(status, 1)
        print(f"{name}: {measured['record']}; matches_record={measured['matches_record']}; {_summary(measured)}")
    lines = []
    for path in sorted(args.out.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS":
            lines.append(f"{_sha256(path)}  {path.relative_to(args.out).as_posix()}")
    (args.out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return status


def _summary(measured: dict) -> str:
    run = measured["run"]
    if "transcript" in run:
        return (
            f"{run['transcript']!r} (word recall {run['word_recall_vs_fixture_sentence']}, {run['elapsed_s']} s); "
            + " ".join(f"{w['file']} {w['bytes']} B sha256 {w['sha256']}" for w in measured["weights"])
            if "weights" in measured
            else f"{run['transcript']!r} (word recall {run['word_recall_vs_fixture_sentence']}, {run['elapsed_s']} s)"
        )
    return f"stems {', '.join(s['file'] for s in run['stems'])} in {run['elapsed_s']} s; " + " ".join(
        f"{w['file']} {w['bytes']} B sha256 {w['sha256']}" for w in measured["weights"]
    )


if __name__ == "__main__":
    sys.exit(main())
