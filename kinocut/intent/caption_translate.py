"""Caption translation ES-first with honest coverage (P2.9)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import (
    _atomic_artifact,
    _open_staged_writer,
    _validate_artifact_path,
    _validate_input_path,
)
from kinocut.intent.language_coverage import language_coverage_report
from kinocut_sound.captions import _parse_srt as _parse_srt

_SAFE_LANG_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")

# Small deterministic EN→ES map for offline honesty tests (not a full MT system).
_EN_ES: Mapping[str, str] = {
    "hello": "hola",
    "world": "mundo",
    "thanks": "gracias",
    "thank you": "gracias",
    "yes": "sí",
    "no": "no",
    "music": "música",
    "video": "vídeo",
    "welcome": "bienvenidos",
    "subscribe": "suscríbete",
    "like": "me gusta",
    "today": "hoy",
    "tomorrow": "mañana",
}

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'-]*")

# Longest keys first so phrases win over their component words.
# Lookaround instead of \b: \b would also match inside "don't" style tokens.
_EN_ES_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(r"(?<!\w)" + re.escape(en) + r"(?!\w)", re.IGNORECASE), es)
    for en, es in sorted(_EN_ES.items(), key=lambda kv: -len(kv[0]))
)


@dataclass(frozen=True)
class TranslateResult:
    source_path: str
    output_path: str
    source_lang: str
    target_lang: str
    cue_count: int
    backend: str
    coverage: dict[str, Any]
    # Offline-map bookkeeping: how much of the source the word list actually
    # covered. ``translated_words`` stays None for external translators, whose
    # coverage this module cannot observe.
    translated_words: int | None = None
    total_words: int = 0
    untranslated_cues: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _translate_cues(
    cues: list[tuple[str, str, str]],
    src_l: str,
    tgt_l: str,
    backend: str,
    translator: Callable[[str, str, str], str] | None,
) -> tuple[list[tuple[str, str, str]], str, int | None, int, int]:
    fn = translator or _default_translate
    out_cues: list[tuple[str, str, str]] = []
    translated_words: int | None = None
    total_words = 0
    untranslated_cues = 0
    used = "identity" if src_l == tgt_l else backend
    for start, end, body in cues:
        if src_l == tgt_l:
            translated = body
        else:
            words_in_cue = len(_WORD.findall(body))
            if translator is None:
                translated, matched = _offline_map_translate(body, src_l, tgt_l)
                translated_words = (translated_words or 0) + matched
                total_words += words_in_cue
                if words_in_cue and matched == 0:
                    untranslated_cues += 1
            else:
                translated = fn(body, src_l, tgt_l)
        out_cues.append((start, end, translated))
    return out_cues, used, translated_words, total_words, untranslated_cues


def _resolve_caption_output_path(src: Path, output_path: str | None, tgt_l: str) -> str:
    if output_path:
        return _validate_artifact_path(output_path, allow_recorded=True)
    if not _SAFE_LANG_TAG_RE.fullmatch(tgt_l):
        raise MCPVideoError(
            "target_lang must be a safe language tag (letters, digits, '_', '-')",
            error_type="validation_error",
            code="invalid_parameter",
        )
    return _validate_artifact_path(str(src.with_name(f"{src.stem}.{tgt_l}.srt")), allow_recorded=True)


def translate_caption_file(
    input_path: str,
    output_path: str | None = None,
    *,
    source_lang: str = "en",
    target_lang: str = "es",
    backend: str = "offline_map",
    translator: Callable[[str, str, str], str] | None = None,
) -> TranslateResult:
    """Translate an SRT file. Never claims unsupported pairs as done."""
    if not isinstance(source_lang, str) or not source_lang.strip():
        raise MCPVideoError(
            "source_lang must be a non-empty string", error_type="validation_error", code="invalid_parameter"
        )
    if not isinstance(target_lang, str) or not target_lang.strip():
        raise MCPVideoError(
            "target_lang must be a non-empty string", error_type="validation_error", code="invalid_parameter"
        )
    src = Path(_validate_input_path(input_path))
    src_l = source_lang.lower().strip()
    tgt_l = target_lang.lower().strip()
    coverage = language_coverage_report()
    pair = f"{src_l}->{tgt_l}"
    supported = coverage["surfaces"]["translate"]["supported_languages_or_pairs"]
    if pair not in supported and src_l != tgt_l and translator is None:
        raise MCPVideoError(
            f"translate pair is not in honest coverage {supported}",
            error_type="validation_error",
            code="unsupported_translate_pair",
        )
    try:
        raw_srt = src.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        raise MCPVideoError(
            "caption file must be readable UTF-8 SRT text",
            error_type="validation_error",
            code="invalid_srt",
        ) from exc
    cues = _parse_srt(raw_srt)
    if not cues:
        raise MCPVideoError(
            "no SRT cues found",
            error_type="validation_error",
            code="empty_srt",
        )
    out_cues, used, translated_words, total_words, untranslated_cues = _translate_cues(
        cues, src_l, tgt_l, backend, translator
    )
    out_str = _resolve_caption_output_path(src, output_path, tgt_l)
    out = Path(out_str)
    with _atomic_artifact(out_str, allow_recorded=True) as staged, _open_staged_writer(staged) as stream:
        stream.write(_render_srt(out_cues).encode("utf-8"))
    warnings: list[str] = []
    if translated_words is not None and total_words and translated_words < total_words:
        percent = round(100 * translated_words / total_words)
        warnings.append(
            f"{backend} replaced {translated_words} of {total_words} words ({percent}%); "
            f"{untranslated_cues} of {len(out_cues)} cues have no translation at all. "
            "Treat this as a partial translation and review it before publishing."
        )
    return TranslateResult(
        source_path=str(src),
        output_path=str(out.resolve()),
        source_lang=src_l,
        target_lang=tgt_l,
        cue_count=len(out_cues),
        backend=used,
        coverage=coverage,
        translated_words=translated_words,
        total_words=total_words,
        untranslated_cues=untranslated_cues,
        warnings=warnings,
    )


def _offline_map_translate(text: str, source_lang: str, target_lang: str) -> tuple[str, int]:
    """Replace whole words only; return the text and the number of source words replaced."""
    if source_lang != "en" or target_lang != "es":
        raise MCPVideoError(
            "offline_map only supports en→es",
            error_type="validation_error",
            code="offline_map_pair",
        )
    replaced_words = 0
    for pattern, es in _EN_ES_PATTERNS:

        def _swap(match: re.Match[str], replacement: str = es) -> str:
            nonlocal replaced_words
            replaced_words += len(_WORD.findall(match.group(0)))
            if match.group(0)[0].isupper():
                return replacement[0].upper() + replacement[1:]
            return replacement

        text = pattern.sub(_swap, text)
    return text, replaced_words


def _default_translate(text: str, source_lang: str, target_lang: str) -> str:
    if source_lang == target_lang:
        return text
    return _offline_map_translate(text, source_lang, target_lang)[0]


def _render_srt(cues: list[tuple[str, str, str]]) -> str:
    parts: list[str] = []
    for i, (start, end, body) in enumerate(cues, start=1):
        parts.append(f"{i}\n{start} --> {end}\n{body}\n")
    return "\n".join(parts)
