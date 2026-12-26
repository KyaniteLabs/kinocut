"""Hosted prerequisite contracts for the staged MCPB workflow."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import textwrap
from pathlib import Path
from typing import Any

import pytest


ROOT = Path(__file__).parents[1]


class _FakeFunction:
    def __init__(self) -> None:
        self.argtypes: list[Any] | None = None
        self.restype: Any = None

    def __call__(self, *_args: object) -> int:
        return 1


class _FakeKernel:
    def __init__(self) -> None:
        for name in (
            "CreateJobObjectW",
            "OpenJobObjectW",
            "SetInformationJobObject",
            "QueryInformationJobObject",
            "AssignProcessToJobObject",
            "TerminateJobObject",
            "CloseHandle",
            "OpenProcess",
            "GetCurrentProcess",
            "GetExitCodeProcess",
        ):
            setattr(self, name, _FakeFunction())


def _owner_helper():
    path = ROOT / ".github" / "scripts" / "mcpb_process_owner.py"
    spec = importlib.util.spec_from_file_location("mcpb_hosted_owner", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolver_sources() -> list[str]:
    workflow = (ROOT / ".github" / "workflows" / "mcpb.yml").read_text(encoding="utf-8")
    return [
        textwrap.dedent(part.split("\n          PY", 1)[0])
        for part in workflow.split("          python - <<'PY'\n")[1:]
    ]


def test_each_resolver_runs_bounded_probes_and_exports_canonical_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix = ".exe" if os.name == "nt" else ""
    ffmpeg = tmp_path / f"ffmpeg{suffix}"
    ffprobe = tmp_path / f"ffprobe{suffix}"
    ffmpeg.write_bytes(b"ffmpeg")
    ffprobe.write_bytes(b"ffprobe")
    calls: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "github-env"))
    monkeypatch.setattr(shutil, "which", lambda name: str(ffmpeg) if name == "ffmpeg" else None)
    monkeypatch.setattr(os, "access", lambda path, mode: Path(path) in {ffmpeg, ffprobe} and mode == os.X_OK)

    def run_probe(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout=" T.C drawtext V->V text renderer\n")

    monkeypatch.setattr(subprocess, "run", run_probe)

    sources = _resolver_sources()
    assert len(sources) == 2 and sources[0] == sources[1]
    for source in sources:
        exec(compile(source, "mcpb-native-ffmpeg", "exec"), {})  # noqa: S102 - repository-owned workflow code.

    assert [call[0] for call in calls] == [
        [str(ffmpeg), "-version"],
        [str(ffprobe), "-version"],
        [str(ffmpeg), "-hide_banner", "-filters"],
    ] * 2
    assert all(call[1]["timeout"] == 20 and call[1]["check"] is True for call in calls)
    assert (tmp_path / "github-env").read_text(encoding="utf-8") == f"MCPB_FFMPEG={ffmpeg}\n" * 2


@pytest.mark.parametrize(
    ("ffmpeg_present", "ffprobe_present", "executable", "message"),
    [
        (False, False, set(), "native ffmpeg was not found"),
        (True, True, {"ffmpeg"}, "native ffprobe is not an adjacent executable file"),
    ],
)
def test_resolver_fails_before_runtime_for_missing_or_non_executable_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ffmpeg_present: bool,
    ffprobe_present: bool,
    executable: set[str],
    message: str,
) -> None:
    suffix = ".exe" if os.name == "nt" else ""
    ffmpeg = tmp_path / f"ffmpeg{suffix}"
    ffprobe = tmp_path / f"ffprobe{suffix}"
    if ffmpeg_present:
        ffmpeg.write_bytes(b"ffmpeg")
    if ffprobe_present:
        ffprobe.write_bytes(b"ffprobe")
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "github-env"))
    monkeypatch.setattr(shutil, "which", lambda name: str(ffmpeg) if name == "ffmpeg" and ffmpeg_present else None)
    monkeypatch.setattr(
        os,
        "access",
        lambda path, mode: (
            mode == os.X_OK
            and (
                (Path(path) == ffmpeg and "ffmpeg" in executable) or (Path(path) == ffprobe and "ffprobe" in executable)
            )
        ),
    )
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: pytest.fail("version probe ran"))

    with pytest.raises(SystemExit, match=message):
        exec(  # noqa: S102 - repository-owned workflow code.
            compile(_resolver_sources()[0], "mcpb-native-ffmpeg", "exec"), {}
        )

    assert not (tmp_path / "github-env").exists()


@pytest.mark.parametrize("source_index", [0, 1])
def test_resolvers_reject_missing_drawtext_without_exporting_runtime_path(tmp_path, monkeypatch, source_index):
    suffix = ".exe" if os.name == "nt" else ""
    ffmpeg, ffprobe = (tmp_path / f"{name}{suffix}" for name in ("ffmpeg", "ffprobe"))
    ffmpeg.write_bytes(b"ffmpeg")
    ffprobe.write_bytes(b"ffprobe")
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "github-env"))
    monkeypatch.setattr(shutil, "which", lambda _: str(ffmpeg))
    monkeypatch.setattr(os, "access", lambda path, mode: Path(path) in {ffmpeg, ffprobe} and mode == os.X_OK)
    monkeypatch.setattr(
        subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0, stdout=" ... scale V->V scaler\n")
    )
    with pytest.raises(SystemExit, match="lacks the required drawtext"):
        exec(  # noqa: S102 - repository-owned workflow code.
            compile(_resolver_sources()[source_index], "mcpb-native-ffmpeg", "exec"), {}
        )
    assert not (tmp_path / "github-env").exists()
