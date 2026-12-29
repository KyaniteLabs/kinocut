"""Run the required full test suite in two phases.

Phase 1 runs every test except `process_timing` ones across xdist workers; whole
files stay on one worker (`--dist loadfile`) so module fixtures behave as they do
serially. Phase 2 runs the `process_timing` tests serially, because their
sub-second deadlines are only meaningful on an uncontended host. The marker
partitions the suite, so together the phases select exactly what
`pytest tests/` selects.

    python3 scripts/run_full_suite.py            # both phases, stop on first failure
    python3 scripts/run_full_suite.py --workers 6
    python3 scripts/run_full_suite.py -m 'not slow' --cov=kinocut --junitxml=results.xml
    python3 scripts/run_full_suite.py --workers 4 --shard 1/2 -m 'not slow'
    python3 scripts/run_full_suite.py -- -k audio  # extra args go to both phases
"""

from __future__ import annotations

import argparse
import os
import re
import runpy
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

DEFAULT_WORKERS = "auto"
MIN_FREE_DISK_BYTES = 5 * 1024 * 1024 * 1024

_TIMING_FILE_ENTRY_RE = re.compile(r'"(test_[A-Za-z0-9_]+\.py)"')
_TIMING_MARKER_RE = re.compile(r"pytest\.mark\.process_timing\b")


def _parse_shard(raw: str) -> tuple[int, int]:
    parts = raw.split("/")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise argparse.ArgumentTypeError("expected K/N with positive integers")
    index, total = int(parts[0]), int(parts[1])
    if index < 1 or total < 1 or index > total:
        raise argparse.ArgumentTypeError("expected 1 <= K <= N")
    return index, total


# Empirical baseline weights (seconds) for files whose runtime is far higher than byte size suggests,
# so shard 1/2 and shard 2/2 finish together instead of one shard carrying the slow tail.
_KNOWN_FILE_WEIGHTS_S: dict[str, float] = {
    "tests/test_public_error_value_guard.py": 4.0,
    "tests/test_caption_burn_parity.py": 30.0,
    "tests/test_vertical_dogfood_fixes.py": 25.0,
    "tests/test_rescue_renderer.py": 20.0,
    "tests/test_k24_1_single_pass_repurpose.py": 28.0,
    "tests/test_sound_stereo_mastering.py": 22.0,
    "tests/test_real_media.py": 15.0,
    "tests/test_audit_wave2_media_fidelity.py": 20.0,
    "tests/test_audio_mix.py": 18.0,
    "tests/test_audio_temporal_streams.py": 16.0,
    "tests/test_subtitles_ass_and_dimension.py": 22.0,
    "tests/test_sphere_assembly.py": 14.0,
    "tests/test_workflow_variants.py": 18.0,
    "tests/test_hyperframes_ci.py": 20.0,
    "tests/test_quality_signalstats_bitdepth.py": 18.0,
    "tests/test_inspection_surfaces.py": 18.0,
    "tests/test_kinocut_distribution.py": 18.0,
    "tests/test_rescue_e2e.py": 16.0,
    "tests/test_shorts_single_pass.py": 12.0,
    "tests/conversation/test_engine_frame_cut.py": 16.0,
    "tests/test_cli.py": 15.0,
    "tests/test_server.py": 15.0,
    "tests/test_trim_accurate_seek.py": 10.0,
    "tests/test_ci_change_classification.py": 13.0,
    "tests/test_audit_wave1_security_publication.py": 12.0,
}


def _load_process_timing_files() -> set[str]:
    conftest = Path("tests/conftest.py")
    if not conftest.is_file():
        return set()
    text = conftest.read_text(encoding="utf-8", errors="replace")
    if "PROCESS_TIMING_FILES" not in text:
        return set()
    tail = text.split("PROCESS_TIMING_FILES", 1)[1].split(")", 1)[0]
    return set(_TIMING_FILE_ENTRY_RE.findall(tail))


def _file_shard_weight(path: Path) -> float:
    rel = path.as_posix()
    if rel in _KNOWN_FILE_WEIGHTS_S:
        return _KNOWN_FILE_WEIGHTS_S[rel]
    return max(0.5, path.stat().st_size / 4096.0)


def _select_shard_targets(shard: tuple[int, int] | None) -> list[str]:
    if shard is None:
        return ["tests/"]
    index, total = shard
    files = sorted(Path("tests").rglob("test_*.py"))
    pt_files = _load_process_timing_files()
    timing: list[tuple[float, str]] = []
    parallel: list[tuple[float, str]] = []
    for path in files:
        rel = path.as_posix()
        weight = _file_shard_weight(path)
        has_marker = path.name in pt_files or bool(
            _TIMING_MARKER_RE.search(path.read_text(encoding="utf-8", errors="replace"))
        )
        (timing if has_marker else parallel).append((weight, rel))
    timing.sort(key=lambda item: (-item[0], item[1]))
    parallel.sort(key=lambda item: (-item[0], item[1]))
    buckets: list[list[str]] = [[] for _ in range(total)]
    timing_loads = [0.0] * total
    for weight, rel_path in timing:
        target = min(range(total), key=lambda idx: (timing_loads[idx], len(buckets[idx]), idx))
        buckets[target].append(rel_path)
        timing_loads[target] += weight
    total_loads = list(timing_loads)
    for weight, rel_path in parallel:
        target = min(range(total), key=lambda idx: (total_loads[idx], idx))
        buckets[target].append(rel_path)
        total_loads[target] += weight
    return sorted(buckets[index - 1])


def _phases(
    workers: str,
    extra: list[str],
    marker: str = "",
    targets: list[str] | None = None,
) -> list[tuple[str, list[str]]]:
    paths = targets if targets is not None else ["tests/"]
    base = [sys.executable, "-m", "pytest", *paths, "-x", "-q", "--tb=short", *extra]
    prefix = f"({marker}) and " if marker else ""
    return [
        ("parallel", [*base, "-m", prefix + "not process_timing", "-n", workers, "--dist", "loadfile"]),
        ("process-timing (serial)", [*base, "-m", prefix + "process_timing"]),
    ]


def _run(args: argparse.Namespace, directory: Path) -> int:
    total = time.monotonic()
    collected = False
    serial_collected = False
    defer_cov = bool(args.shard and os.environ.get("KINOCUT_DEFER_COV_FAIL_UNDER") == "1")
    targets = _select_shard_targets(args.shard)
    if args.shard is not None:
        index, count = args.shard
        print(f"== shard {index}/{count}: {len(targets)} test files", flush=True)
        if not targets:
            print("== empty shard", flush=True)
            return 0
    suites = ET.Element("testsuites")
    for index, (name, cmd) in enumerate(_phases(args.workers, args.extra, args.marker, targets)):
        if args.cov:
            cmd.extend(f"--cov={source}" if source else "--cov" for source in args.cov)
            if index == 0:
                cmd.extend(["--cov-report=", "--cov-fail-under=0"])
            elif defer_cov:
                cmd.extend(["--cov-append", "--cov-report=", "--cov-fail-under=0"])
            else:
                cmd.extend(["--cov-append", *(f"--cov-report={report}" for report in args.cov_report)])
        report = directory / f"{index}.xml"
        if args.junitxml:
            cmd.append(f"--junitxml={report}")
        started = time.monotonic()
        print(f"== {name}: {' '.join(cmd[1:])}", flush=True)
        rc = subprocess.call(cmd)
        if args.junitxml and report.exists():
            suites.extend(ET.parse(report).getroot())  # noqa: S314 -- pytest wrote this private temp file
            args.junitxml.parent.mkdir(parents=True, exist_ok=True)
            ET.ElementTree(suites).write(args.junitxml, encoding="utf-8", xml_declaration=True)
        print(f"== {name}: exit {rc} in {time.monotonic() - started:.0f}s", flush=True)
        if rc not in (0, 5):  # 5 = nothing collected, e.g. an extra -k filter matched one phase only
            return rc
        collected = collected or rc == 0
        serial_collected = index > 0 and rc == 0
    if not collected:
        print("== no tests collected in any phase", flush=True)
        return 5
    if args.cov and not serial_collected and not defer_cov:
        # Only the serial phase carries --cov-report= (and so the config's
        # fail_under). When it collects nothing, the parallel phase's data was
        # never reported or enforced: do both here instead of skipping coverage.
        enforced = _enforce_coverage(args)
        if enforced != 0:
            return enforced
    print(f"== full suite passed in {time.monotonic() - total:.0f}s", flush=True)
    return 0


def _enforce_coverage(args: argparse.Namespace) -> int:
    """Print the combined coverage report and apply ``fail_under`` from the config.

    ``--cov=<source>`` names packages; ``coverage report --include`` matches file
    paths, so each source becomes a ``*/<source>/*`` glob. A bare ``--cov`` leaves
    the selection to the config, exactly as pytest-cov would.
    """
    sources = [source for source in args.cov if source]
    cmd = [sys.executable, "-m", "coverage", "report"]
    if sources:
        cmd.append("--include=" + ",".join(f"*/{source}/*" for source in sources))
    print(f"== coverage (serial phase collected nothing): {' '.join(cmd[1:])}", flush=True)
    return subprocess.call(cmd)


def _environment_check() -> int:
    """Whether this interpreter, this checkout and its tools agree with CI: ``check_dev_env.py`` answers, in this process.

    The suite costs six minutes, and one run of it in the wrong environment cost fourteen false failures and a
    second run. The checker judges the interpreter that runs the suite, so it is not started as another one.
    """
    try:
        runpy.run_path(str(Path(__file__).with_name("check_dev_env.py")), run_name="__main__")
    except SystemExit as stopped:
        code = stopped.code
        return code if isinstance(code, int) else (0 if code is None else 1)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", default=os.environ.get("KINOCUT_TEST_WORKERS", DEFAULT_WORKERS))
    parser.add_argument("--shard", type=_parse_shard, default=None, help="Run deterministic shard K/N (1-indexed)")
    parser.add_argument("-m", dest="marker", default="")
    parser.add_argument("--cov", action="append", nargs="?", const="")
    parser.add_argument("--cov-report", action="append", default=[])
    parser.add_argument("--junitxml", type=Path)
    parser.add_argument(
        "--skip-env-check",
        action="store_true",
        help="Skip the local-vs-CI environment parity preflight (CI sets GITHUB_ACTIONS=true)",
    )
    parser.add_argument("extra", nargs="*", help="additional pytest arguments (after --)")
    args = parser.parse_args(argv)
    if any(arg.startswith(("-m", "--cov", "--junitxml", "-n")) for arg in args.extra):
        parser.error("use the runner's marker, worker, coverage and JUnit options before --")
    if not args.skip_env_check and not os.environ.get("GITHUB_ACTIONS"):
        free_bytes = shutil.disk_usage(Path.cwd()).free
        if free_bytes < MIN_FREE_DISK_BYTES:
            print(
                f"FAIL: only {free_bytes / (1024**3):.1f} GiB free on {Path.cwd()} (need >= 5.0 GiB).",
                file=sys.stderr,
            )
            return 1
        checked = _environment_check()
        if checked != 0:
            return checked
    with TemporaryDirectory() as directory:
        dir_path = Path(directory)
        os.environ.setdefault("KINOCUT_STATE_DIR", str(dir_path / "kinocut-state"))
        os.environ.setdefault("KINOCUT_DATA_DIR", str(dir_path / "kinocut-data"))
        return _run(args, dir_path)


if __name__ == "__main__":
    raise SystemExit(main())
