"""Optional LFM3-Audio-2B ASR from a trusted, pre-staged model snapshot."""

import functools
import json
import os
import tempfile
from pathlib import Path

from .._install_hints import pip_install_hint
from ..errors import MCPVideoError
from ..offline import OfflineModelMissing
from ..type_names import exception_kind
from .transcribe import _extract_audio_segment

MODEL_NAME = "LFM3-Audio-2B"
ENV_MODEL_DIR = "KINOCUT_LFM3_AUDIO_DIR"
DEPENDENCIES = ("transformers", "torch", "accelerate", "librosa", "soundfile", "safetensors")
_REQUIRED_FILES = (
    "model.safetensors",
    "config.json",
    "processor_config.json",
    "tokenizer.json",
    "audio_tokenizer/model.safetensors",
    "audio_tokenizer/config.json",
)
_IDENTITY_RECORD = "model_identity.json"
_CHUNK_SECONDS = 30
_LANGUAGES = dict(
    zip(
        ["ar", "da", "de", "el", "en", "fi", "fr", "he", "it", "ja", "ko", "nl", "pl", "pt", "es", "sv", "tr", "zh"],
        [
            "Arabic",
            "Danish",
            "German",
            "Greek",
            "English",
            "Finnish",
            "French",
            "Hebrew",
            "Italian",
            "Japanese",
            "Korean",
            "Dutch",
            "Polish",
            "Portuguese",
            "Spanish",
            "Swedish",
            "Turkish",
            "Chinese",
        ],
        strict=True,
    )
)


def snapshot_files(directory: Path) -> tuple[Path, ...]:
    return tuple(directory / name for name in _REQUIRED_FILES)


@functools.lru_cache(maxsize=1)
def _pinned() -> tuple[str, dict[str, str]]:
    """Revision and sha256 by snapshot-relative file name of the pinned snapshot: weights and Python code."""
    record = json.loads(Path(__file__).with_name(_IDENTITY_RECORD).read_text(encoding="utf-8"))
    row = next(item for item in record["paths"] if item["path"] == "lfm3-audio")
    return row["package"]["revision"], {entry["file"]: entry["sha256"] for entry in (*row["weights"], *row["code"])}


def _sha256(path: Path) -> str:
    from ..host_probes import cached_sha256_file  # re-hashes only when the file's identity changed

    return cached_sha256_file(path)


def _refuse(code: str, message: str) -> MCPVideoError:
    revision, _ = _pinned()
    return MCPVideoError(
        message,
        error_type="configuration_error",
        code=code,
        suggested_action={
            "auto_fix": False,
            "description": (
                f"Stage the LiquidAI/{MODEL_NAME} snapshot at revision {revision} with no other files added, "
                f"point {ENV_MODEL_DIR} at it, and retry; see docs/OFFLINE_LFM3.md."
            ),
        },
    )


def _verify_snapshot(directory: Path) -> None:
    """Refuse any snapshot but the pinned revision before ``from_pretrained`` runs its Python code."""
    revision, pinned = _pinned()
    for name, expected in sorted(pinned.items()):
        path = directory / name
        try:
            actual = _sha256(path) if path.is_file() else None
        except OSError as exc:
            raise _refuse(
                "lfm3_audio_snapshot_unreadable",
                f"{MODEL_NAME} snapshot file {name} could not be read ({exception_kind(exc)}).",
            ) from exc
        if actual != expected:
            found = "is missing" if actual is None else f"sha256 {actual}"
            raise _refuse(
                "lfm3_audio_snapshot_mismatch",
                f"{MODEL_NAME} snapshot is not the pinned revision {revision}: {name} {found}, expected {expected}.",
            )
    unpinned = sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*.py")
        if not any(part.startswith(".") for part in path.relative_to(directory).parts)
        and path.relative_to(directory).as_posix() not in pinned
    )
    if unpinned:
        raise _refuse(
            "lfm3_audio_snapshot_mismatch",
            f"{MODEL_NAME} snapshot holds Python code outside the pinned revision {revision}: {', '.join(unpinned)}.",
        )


def _model_directory() -> Path:
    raw = os.environ.get(ENV_MODEL_DIR, "").strip()
    if not raw:
        raise MCPVideoError(
            f"Set {ENV_MODEL_DIR} to a local {MODEL_NAME} snapshot containing model.safetensors.",
            error_type="configuration_error",
            code="lfm3_audio_dir_missing",
        )
    directory = Path(raw).expanduser().absolute()
    for path in snapshot_files(directory):
        if not path.is_file():
            raise OfflineModelMissing(path, feature=MODEL_NAME, env_hint=f"Set {ENV_MODEL_DIR} to a complete snapshot.")
    _verify_snapshot(directory)
    return directory


def _load(directory: Path):
    try:
        import torch  # pyright: ignore[reportMissingImports]
        from transformers import AutoModelForMultimodalLM, AutoProcessor  # pyright: ignore[reportMissingImports]
    except ImportError:
        raise MCPVideoError(
            f"{MODEL_NAME} runtime is missing. Install with: {pip_install_hint('lfm3-audio')}",
            error_type="dependency_error",
            code="missing_lfm3_audio",
        ) from None
    device = "cuda" if torch.cuda.is_available() else "cpu"
    options = {"local_files_only": True, "trust_remote_code": True}
    processor = AutoProcessor.from_pretrained(str(directory), **options)
    model = AutoModelForMultimodalLM.from_pretrained(
        str(directory),
        **options,
        use_safetensors=True,
        device_map=device,
        dtype=torch.bfloat16 if device == "cuda" else torch.float32,
    ).eval()
    return torch, device, processor, model


def _recognize(runtime, audio: str, prompt: str) -> str:
    torch, device, processor, model = runtime
    inputs = processor.apply_chat_template(
        [{"role": "system", "content": prompt}, {"role": "user", "content": [{"type": "audio", "audio": audio}]}],
        add_generation_prompt=True,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
    ).to(device)
    with torch.inference_mode():
        outputs = model.generate(
            **inputs,
            max_new_tokens=1024,
            suppress_mixed=True,
            suppress_audio_out=True,
            return_dict_in_generate=True,
        )
    return processor.decode(outputs.sequences[0, inputs["input_ids"].shape[1] :], skip_special_tokens=True).strip()


def transcribe_video(video: Path, duration: float, language: str | None) -> dict:
    if language and language.lower() not in _LANGUAGES:
        raise MCPVideoError("Unsupported LFM3-Audio language code", code="invalid_parameter")
    prompt = f"Perform ASR in {_LANGUAGES[language.lower()]}." if language else "Perform ASR."
    runtime = _load(_model_directory())
    segments = []
    with tempfile.TemporaryDirectory(prefix="kc_lfm3_") as work_dir:
        start = 0.0
        while start < duration:
            end = min(start + _CHUNK_SECONDS, duration)
            wav = _extract_audio_segment(str(video), start, end - start, output_dir=work_dir)
            try:
                text = _recognize(runtime, wav, prompt)
            finally:
                Path(wav).unlink(missing_ok=True)
            if text:
                segments.append({"start": start, "end": end, "text": text})
            start = end
    return {
        "transcript": " ".join(segment["text"] for segment in segments),
        "segments": segments,
        "language": language or "unknown",
    }
