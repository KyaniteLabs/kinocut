"""The sequence-shortcut ``clips`` form reaches the engine through the CLI (V01 finding F-V01-3).

``kinocut edit`` used to validate the payload as a full ``Timeline`` before the engine could expand
the documented ``{"clips": [...]}`` shortcut, so the shortcut was CLI-unreachable. The CLI now hands a
dict payload to ``edit_timeline``, which expands and validates it.
"""

from __future__ import annotations

import json
import subprocess
import sys


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "kinocut", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def test_edit_accepts_the_documented_clips_sequence_shortcut(sample_video, tmp_path) -> None:
    shortcut = {"clips": [{"source": sample_video, "trim_start": 0, "trim_end": 1}], "width": 320, "height": 180}
    spec = tmp_path / "sequence.json"
    spec.write_text(json.dumps(shortcut))
    out = tmp_path / "out.mp4"
    result = _cli("edit", str(spec), "-o", str(out))
    assert result.returncode == 0, result.stderr
    assert out.is_file() and out.stat().st_size > 0
    # inline JSON takes the same path
    inline = tmp_path / "inline.mp4"
    result = _cli("edit", json.dumps(shortcut), "-o", str(inline))
    assert result.returncode == 0, result.stderr
    assert inline.is_file()


def test_edit_still_reports_an_invalid_sequence_shortcut_as_a_validation_error(tmp_path) -> None:
    result = _cli("edit", json.dumps({"clips": []}), "-o", str(tmp_path / "never.mp4"))
    assert result.returncode != 0
    assert "clips" in (result.stderr + result.stdout).lower()
    assert not (tmp_path / "never.mp4").exists()
