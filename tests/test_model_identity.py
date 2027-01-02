"""The pinned-identity record of the optional model extras equals what kinocut installs and enforces."""

import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kinocut.ai_engine import lfm3_audio, transcribe
from kinocut.errors import MCPVideoError
from kinocut.host_probes import WHISPER_MODEL_SHA256

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
RECORD = json.loads((ROOT / "kinocut/ai_engine/model_identity.json").read_text(encoding="utf-8"))
ROWS = {row["path"]: row for row in RECORD["paths"]}
PINNED_PACKAGES = ("openai-whisper", "demucs", "torch", "transformers", "accelerate", "safetensors")
TEST_REVISION = "0" * 40


def _pinned_files(row: dict) -> dict[str, str]:
    return {entry["file"]: entry["sha256"] for entry in (*row["weights"], *row.get("code", []))}


def test_record_has_one_complete_row_per_path():
    assert [row["path"] for row in RECORD["paths"]] == ["transcribe", "stems", "lfm3-audio"]
    for row in ROWS.values():
        package = row["package"]
        assert package["source"].startswith("https://"), row["path"]
        assert package.get("version") or package.get("revision"), row["path"]
        assert row["weights"], row["path"]
        for entry in (*row["weights"], *row.get("code", [])):
            assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]), (row["path"], entry["file"])
            assert entry["bytes"] > 0, (row["path"], entry["file"])
        assert row["licence"]["id"] and row["licence"]["url"].startswith("https://"), row["path"]
        assert row["licence"].get("covers"), row["path"]


def test_lfm3_row_carries_the_revenue_threshold_and_stems_states_its_open_question():
    threshold = ROWS["lfm3-audio"]["licence"]["revenue_threshold"]
    assert threshold["annual_revenue"] == 10_000_000
    assert threshold["currency"] == "USD"
    assert threshold["commercial_use_below_threshold_only"] is True
    assert ROWS["stems"]["weights_licence"]["id"] is None


@pytest.mark.parametrize("extra", ["transcribe", "ai", "all-ai"])
def test_whisper_extra_is_pinned_to_the_record(extra):
    version = ROWS["transcribe"]["package"]["version"]
    assert f"openai-whisper=={version}" in PROJECT["optional-dependencies"][extra]


@pytest.mark.parametrize("extra", ["stems", "ai", "all-ai"])
def test_demucs_extra_is_pinned_to_the_record(extra):
    version = ROWS["stems"]["package"]["version"]
    assert f"demucs=={version}" in PROJECT["optional-dependencies"][extra]


def test_no_version_floor_remains_for_the_pinned_packages():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "openai-whisper>=" not in text
    assert "demucs>=" not in text


def test_default_install_stays_free_of_the_model_extras():
    for requirement in PROJECT["dependencies"]:
        assert not any(re.match(rf"{name}[>=<~!\[]", requirement) for name in PINNED_PACKAGES), requirement
    assert {"transcribe", "stems", "lfm3-audio"} <= set(PROJECT["optional-dependencies"])


def test_lfm3_loader_pins_equal_the_record():
    revision, files = lfm3_audio._pinned()
    row = ROWS["lfm3-audio"]
    assert revision == row["package"]["revision"]
    assert files == _pinned_files(row)
    assert "model.safetensors" in files
    assert all(name.endswith((".py", ".safetensors")) for name in files)


def test_whisper_digest_equals_the_doctor_probe_pin():
    assert ROWS["transcribe"]["weights"][0]["sha256"] == WHISPER_MODEL_SHA256["base"]


def _stage(tmp_path: Path, monkeypatch, names=lfm3_audio._REQUIRED_FILES) -> None:
    """Stage a snapshot whose files are exactly what the loader pins for this test."""
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"staged " + name.encode())
    monkeypatch.setenv("KINOCUT_LFM3_AUDIO_DIR", str(tmp_path))
    pinned = {name: lfm3_audio._sha256(tmp_path / name) for name in names}  # taken before a test alters a file
    monkeypatch.setattr(lfm3_audio, "_pinned", lambda: (TEST_REVISION, pinned))


def test_lfm3_snapshot_matching_the_pins_is_accepted(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    assert lfm3_audio._model_directory() == tmp_path.absolute()


def test_lfm3_snapshot_with_another_weight_file_is_refused(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    (tmp_path / "model.safetensors").write_bytes(b"another snapshot")
    with pytest.raises(MCPVideoError) as caught:
        lfm3_audio._model_directory()
    error = caught.value
    assert (error.code, error.error_type) == ("lfm3_audio_snapshot_mismatch", "configuration_error")
    assert "model.safetensors" in str(error)
    assert hashlib.sha256(b"another snapshot").hexdigest() in str(error)
    assert TEST_REVISION in str(error)
    assert str(tmp_path) not in str(error)
    assert error.suggested_action is not None and error.suggested_action["auto_fix"] is False


def test_lfm3_snapshot_missing_a_pinned_file_is_refused(tmp_path, monkeypatch):
    names = (*lfm3_audio._REQUIRED_FILES, "modeling_lfm3.py")
    _stage(tmp_path, monkeypatch, names)
    (tmp_path / "modeling_lfm3.py").unlink()
    with pytest.raises(MCPVideoError, match=re.escape("modeling_lfm3.py is missing")) as caught:
        lfm3_audio._model_directory()
    assert caught.value.code == "lfm3_audio_snapshot_mismatch"


def test_lfm3_snapshot_with_unpinned_python_is_refused(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    (tmp_path / "audio_tokenizer" / "helper.py").write_text("print('hi')\n", encoding="utf-8")
    with pytest.raises(MCPVideoError, match=re.escape("audio_tokenizer/helper.py")) as caught:
        lfm3_audio._model_directory()
    assert caught.value.code == "lfm3_audio_snapshot_mismatch"


def test_hidden_directories_are_not_snapshot_code(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    (tmp_path / ".git" / "hooks.py").parent.mkdir(parents=True)
    (tmp_path / ".git" / "hooks.py").write_text("print('hi')\n", encoding="utf-8")
    assert lfm3_audio._model_directory() == tmp_path.absolute()


def test_refusal_precedes_the_model_loaders(tmp_path, monkeypatch):
    _stage(tmp_path, monkeypatch)
    (tmp_path / "model.safetensors").write_bytes(b"another snapshot")
    media = tmp_path / "clip.mp4"
    media.touch()
    monkeypatch.setattr(transcribe, "_validate_transcribe_duration", lambda path: 1.0)
    processor_loader, model_loader = MagicMock(), MagicMock()
    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(AutoProcessor=processor_loader, AutoModelForMultimodalLM=model_loader),
    )
    with pytest.raises(MCPVideoError) as caught:
        transcribe.ai_transcribe(str(media), backend="lfm3-audio")
    assert caught.value.code == "lfm3_audio_snapshot_mismatch"
    processor_loader.from_pretrained.assert_not_called()
    model_loader.from_pretrained.assert_not_called()
