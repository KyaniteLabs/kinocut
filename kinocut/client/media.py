"""Kinocut Python client media operations."""

from __future__ import annotations

from typing import Any

from ..defaults import (
    DEFAULT_AUDIO_BED_DUCK_ATTACK_MS,
    DEFAULT_AUDIO_BED_DUCK_RATIO,
    DEFAULT_AUDIO_BED_DUCK_RELEASE_MS,
    DEFAULT_AUDIO_BED_DUCK_THRESHOLD,
    DEFAULT_AUDIO_BED_FADE_IN,
    DEFAULT_AUDIO_BED_FADE_OUT,
    DEFAULT_AUDIO_BED_LOOP_CROSSFADE,
    DEFAULT_AUDIO_BED_MUSIC_VOLUME,
    DEFAULT_AUDIO_BED_TARGET_LUFS,
    DEFAULT_LRA_TARGET,
    DEFAULT_QUALITY_GATE_SCORE,
)
from ..errors import MCPVideoError
from ..models import (
    EditResult,
    ImageSequenceResult,
    MetadataResult,
    QualityMetricsResult,
    SceneDetectionResult,
    StoryboardResult,
    SubtitleResult,
    ThumbnailResult,
)

from .masks import ClientMasksMixin


def _validation_error(message: str, code: str = "invalid_parameter") -> MCPVideoError:
    return MCPVideoError(message, error_type="validation_error", code=code)


def _require_positive(name: str, value: float | int | None, message: str | None = None) -> None:
    if value is not None and value <= 0:
        raise _validation_error(message or f"{name} must be > 0")


class ClientMediaMixin(ClientMasksMixin):
    """Media operations mixin."""

    def trim(
        self,
        input: str,
        start: str | float = 0,
        duration: str | float | None = None,
        end: str | float | None = None,
        output: str | None = None,
        accurate: bool = False,
    ) -> EditResult:
        """Trim a clip by start time and duration.

        Both values of ``accurate`` produce a frame-accurate re-encode.
        """
        from ..engine_edit import trim as _trim

        return _trim(input, start=start, duration=duration, end=end, output_path=output, accurate=accurate)

    def merge(
        self,
        clips: list[str],
        output: str | None = None,
        transitions: list[str] | None = None,
        transition_duration: float = 1.0,
    ) -> EditResult:
        """Merge multiple clips into one video.

        Args:
            clips: List of video file paths.
            output: Output file path.
            transitions: Transition types applied between each clip pair.
                One per boundary (len = len(clips)-1). If fewer provided,
                the last type is repeated. Example: ["fade", "dissolve", "fade"].
            transition_duration: Duration of each transition in seconds.
        """
        if not clips:
            raise _validation_error("clips cannot be empty", code="empty_clips")
        from ..engine_merge import merge as _merge

        return _merge(clips, output_path=output, transitions=transitions, transition_duration=transition_duration)

    def add_text(
        self,
        video: str,
        text: str,
        position: str = "top-center",
        font: str | None = None,
        size: int = 48,
        color: str = "white",
        shadow: bool = True,
        start_time: float | None = None,
        duration: float | None = None,
        output: str | None = None,
        crf: int | None = None,
        preset: str | None = None,
    ) -> EditResult:
        """Overlay text on a video."""
        if not text or not text.strip():
            raise _validation_error("Text cannot be empty")
        from ..engine_text import add_text as _add_text

        return _add_text(
            video,
            text=text,
            position=position,
            font=font,
            size=size,
            color=color,
            shadow=shadow,
            start_time=start_time,
            duration=duration,
            output_path=output,
            crf=crf,
            preset=preset,
        )

    def add_audio(
        self,
        video: str,
        audio: str,
        volume: float = 1.0,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
        mix: bool = False,
        start_time: float | None = None,
        output: str | None = None,
        duration_policy: str = "keep_video",
    ) -> EditResult:
        """Add or replace audio track.

        ``duration_policy`` (default ``keep_video``) preserves the full video
        duration so a shorter audio clip cannot eat the outro; see
        :func:`kinocut.engine_audio_ops.add_audio` for the full policy set.
        """
        from ..engine_audio_ops import add_audio as _add_audio

        return _add_audio(
            video,
            audio_path=audio,
            volume=volume,
            fade_in=fade_in,
            fade_out=fade_out,
            mix=mix,
            start_time=start_time,
            output_path=output,
            duration_policy=duration_policy,
        )

    def audio_bed(
        self,
        voice_source: str,
        music_path: str,
        output_path: str,
        *,
        loop: bool = True,
        loop_crossfade: float = DEFAULT_AUDIO_BED_LOOP_CROSSFADE,
        fade_in: float = DEFAULT_AUDIO_BED_FADE_IN,
        fade_out: float = DEFAULT_AUDIO_BED_FADE_OUT,
        target_lufs: float = DEFAULT_AUDIO_BED_TARGET_LUFS,
        duck_threshold: float = DEFAULT_AUDIO_BED_DUCK_THRESHOLD,
        duck_ratio: float = DEFAULT_AUDIO_BED_DUCK_RATIO,
        duck_attack: float = DEFAULT_AUDIO_BED_DUCK_ATTACK_MS,
        duck_release: float = DEFAULT_AUDIO_BED_DUCK_RELEASE_MS,
        music_volume: float = DEFAULT_AUDIO_BED_MUSIC_VOLUME,
        save_receipt: str | None = None,
    ) -> dict[str, Any]:
        """Governed one-shot audio-bed: duck music under voice, normalize, receipt.

        Requires immutable verified source snapshots from a project store. For
        standalone plain files, use duck_audio instead; it has no governed receipt.

        Composes a music bed under a voice source with sidechain ducking and
        loudness normalization, then emits a deterministic edit receipt under
        the ``receipt`` key (an ``AudioBedReceipt`` as JSON). The bed is looped
        to the voice duration under the fixed ``keep_video`` policy; the
        internal ``duration_tolerance`` is not part of the public surface. See
        :func:`kinocut.engine_audio_bed.audio_bed` for the full policy.
        """
        from ..engine_audio_bed import audio_bed as _audio_bed

        return _audio_bed(
            voice_source,
            music_path,
            output_path,
            loop=loop,
            loop_crossfade=loop_crossfade,
            fade_in=fade_in,
            fade_out=fade_out,
            target_lufs=target_lufs,
            duck_threshold=duck_threshold,
            duck_ratio=duck_ratio,
            duck_attack=duck_attack,
            duck_release=duck_release,
            music_volume=music_volume,
            save_receipt=save_receipt,
        )

    def resize(
        self,
        video: str,
        width: int | None = None,
        height: int | None = None,
        aspect_ratio: str | None = None,
        quality: str = "high",
        output: str | None = None,
        fit_mode: str = "crop",
    ) -> EditResult:
        """Resize a video or change aspect ratio."""
        _require_positive("width", width)
        _require_positive("height", height)
        from ..engine_resize import resize as _resize

        return _resize(
            video,
            width=width,
            height=height,
            aspect_ratio=aspect_ratio,
            quality=quality,
            output_path=output,
            fit_mode=fit_mode,
        )

    def convert(
        self,
        video: str,
        format: str = "mp4",
        quality: str = "high",
        output: str | None = None,
        two_pass: bool = False,
        target_bitrate: int | None = None,
    ) -> EditResult:
        """Convert video to a different format.

        Args:
            video: Input video path
            format: Output format (mp4, webm, gif, mov, hevc, av1, prores). CLI: -f/--format
            quality: Quality preset (low, medium, high, ultra). CLI: -q/--quality
            output: Output file path
            two_pass: Enable two-pass encoding
            target_bitrate: Target bitrate in kbps

        Raises:
            ValueError: If format or quality is invalid
        """
        from ..models import VALID_QUALITIES
        from ..validation import VALID_FORMATS

        self._validate_choice("format", format, VALID_FORMATS)
        self._validate_choice("quality", quality, VALID_QUALITIES)
        from ..engine_convert import convert as _convert

        return _convert(
            video, format=format, quality=quality, output_path=output, two_pass=two_pass, target_bitrate=target_bitrate
        )

    def speed(self, video: str, factor: float = 1.0, output: str | None = None) -> EditResult:
        """Change playback speed."""
        _require_positive("factor", factor)
        from ..engine_speed import speed as _speed

        return _speed(video, factor=factor, output_path=output)

    def thumbnail(self, video: str, timestamp: float | None = None, output: str | None = None) -> ThumbnailResult:
        """Extract a frame from a video."""
        from ..engine_thumbnail import thumbnail as _thumbnail

        return _thumbnail(video, timestamp=timestamp, output_path=output)

    def extract_frame(self, video: str, timestamp: float | None = None, output: str | None = None) -> ThumbnailResult:
        """Extract a frame from a video. Alias for thumbnail()."""
        from ..engine_thumbnail import thumbnail as _thumbnail

        return _thumbnail(video, timestamp=timestamp, output_path=output)

    def preview(self, video: str, output: str | None = None, scale_factor: int = 4) -> EditResult:
        """Generate a fast low-res preview."""
        from ..engine_preview import preview as _preview

        return _preview(video, output_path=output, scale_factor=scale_factor)

    def storyboard(self, video: str, output_dir: str | None = None, frame_count: int = 8) -> StoryboardResult:
        """Extract key frames as storyboard for human review."""
        from ..engine_storyboard import storyboard as _storyboard

        return _storyboard(video, output_dir=output_dir, frame_count=frame_count)

    def subtitles(
        self, video: str, subtitle_file: str, output: str | None = None, style: str | None = None
    ) -> EditResult:
        """Burn subtitles into a video.

        ``style`` is an optional force_style override applied to any subtitle
        format including authored ASS; omit it to preserve an authored ASS
        file's own styling/positioning.
        """
        from ..engine_subtitles import subtitles as _subtitles

        return _subtitles(video, subtitle_path=subtitle_file, output_path=output, style=style)

    def watermark(
        self,
        video: str,
        image: str,
        position: str = "bottom-right",
        opacity: float = 0.7,
        margin: int = 20,
        output: str | None = None,
        crf: int | None = None,
        preset: str | None = None,
    ) -> EditResult:
        """Add image watermark."""
        from ..models import _validate_position
        from ..engine_watermark import watermark as _watermark

        _validate_position(position)
        return _watermark(
            video,
            image_path=image,
            position=position,
            opacity=opacity,
            margin=margin,
            output_path=output,
            crf=crf,
            preset=preset,
        )

    def crop(
        self,
        video: str,
        width: int | None = None,
        height: int | None = None,
        x: int | None = None,
        y: int | None = None,
        output: str | None = None,
        crop_percent: float | None = None,
    ) -> EditResult:
        """Crop a video to a rectangular region.

        Provide either ``width`` + ``height`` or ``crop_percent`` (e.g. 50
        for a center 50% crop).  ``x`` and ``y`` default to center.
        """
        from ..engine_crop import crop as _crop

        return _crop(video, width=width, height=height, x=x, y=y, output_path=output, crop_percent=crop_percent)

    def rotate(
        self,
        video: str,
        angle: int = 0,
        flip_horizontal: bool = False,
        flip_vertical: bool = False,
        output: str | None = None,
    ) -> EditResult:
        """Rotate and/or flip a video."""
        from ..engine_rotate import rotate as _rotate

        return _rotate(
            video, angle=angle, flip_horizontal=flip_horizontal, flip_vertical=flip_vertical, output_path=output
        )

    def fade(
        self,
        video: str,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
        output: str | None = None,
        crf: int | None = None,
        preset: str | None = None,
    ) -> EditResult:
        """Add fade in/out effect to a video."""
        from ..engine_fade import fade as _fade

        return _fade(video, fade_in=fade_in, fade_out=fade_out, output_path=output, crf=crf, preset=preset)

    def export(
        self,
        video: str,
        output: str | None = None,
        quality: str = "high",
        format: str = "mp4",
        c2pa_manifest_path: str | None = None,
        c2pa_tool_path: str | None = None,
        c2pa_signer_path: str | None = None,
    ) -> EditResult:
        """Render final video with quality settings.

        Args:
            video: Input video path
            output: Output file path
            quality: Quality preset (low, medium, high, ultra). CLI: -q/--quality
            format: Output format (mp4, webm, gif, mov)
            c2pa_manifest_path: Optional C2PA manifest definition JSON for final mp4 signing
            c2pa_tool_path: Optional c2patool executable path
            c2pa_signer_path: Optional c2patool subprocess signer command

        Raises:
            ValueError: If quality is invalid
        """
        from ..models import VALID_QUALITIES
        from ..validation import VALID_FORMATS

        self._validate_choice("quality", quality, VALID_QUALITIES)
        self._validate_choice("format", format, VALID_FORMATS)
        from ..engine_export import export_video as _export_video

        return _export_video(
            video,
            output_path=output,
            quality=quality,
            format=format,
            c2pa_manifest_path=c2pa_manifest_path,
            c2pa_tool_path=c2pa_tool_path,
            c2pa_signer_path=c2pa_signer_path,
        )

    def edit(self, timeline: dict[str, Any], output: str | None = None) -> EditResult:
        """Execute a full timeline-based edit from JSON.

        Full Timeline form uses ``tracks`` / ``export``. Sequence shortcut::

            client.edit({
                "clips": ["a.mp4", "b.mp4", "c.mp4"],
                "transitions": ["fade", "dissolve"],
                "transition_duration": 0.5,
            })
        """
        from ..engine_timeline import edit_timeline as _edit_timeline

        return _edit_timeline(timeline, output_path=output)

    def extract_audio(self, video: str, output: str | None = None, format: str = "mp3") -> EditResult:
        """Extract audio track from video."""
        from ..engine_extract_audio import extract_audio as _extract_audio

        return EditResult(
            output_path=_extract_audio(video, output_path=output, format=format),
            operation="extract_audio",
            format=format,
        )

    def filter(
        self,
        video: str,
        filter_type: str,
        params: dict | None = None,
        output: str | None = None,
        crf: int | None = None,
        preset: str | None = None,
    ) -> EditResult:
        """Apply a visual filter to a video."""
        from ..engine_filters import apply_filter as _apply_filter

        return _apply_filter(video, filter_type=filter_type, params=params, output_path=output, crf=crf, preset=preset)

    def blur(self, video: str, radius: int = 5, strength: int = 1, output: str | None = None) -> EditResult:
        """Apply blur effect to a video."""
        from ..engine_filters import apply_filter as _apply_filter

        return _apply_filter(
            video, filter_type="blur", params={"radius": radius, "strength": strength}, output_path=output
        )

    def reverse(self, video: str, output: str | None = None) -> EditResult:
        """Reverse video and audio playback."""
        from ..engine import reverse as _reverse

        return _reverse(input_path=video, output_path=output)

    def chroma_key(
        self,
        video: str,
        color: str = "0x00FF00",
        similarity: float = 0.01,
        blend: float = 0.0,
        output: str | None = None,
    ) -> EditResult:
        """Remove a solid color background (green screen / chroma key)."""
        from ..engine import chroma_key as _chroma_key

        return _chroma_key(input_path=video, color=color, similarity=similarity, blend=blend, output_path=output)

    def color_grade(self, video: str, preset: str = "warm", output: str | None = None) -> EditResult:
        """Apply a color grading preset to a video."""
        from ..engine_filters import apply_filter as _apply_filter

        return _apply_filter(video, filter_type="color_preset", params={"preset": preset}, output_path=output)

    def normalize_audio(
        self,
        video: str,
        target_lufs: float = -16.0,
        output: str | None = None,
        true_peak_dbtp: float | None = None,
        *,
        lra: float = DEFAULT_LRA_TARGET,
        fade_seconds: float | None = None,
    ) -> EditResult:
        """Normalize LUFS, loudness range, true peak and optional boundary fades."""
        controls = {
            k: v for k, v in (("true_peak_dbtp", true_peak_dbtp), ("fade_seconds", fade_seconds)) if v is not None
        }
        from ..engine_audio_normalize import normalize_audio as _normalize_audio

        return _normalize_audio(video, target_lufs=target_lufs, lra=lra, output_path=output, **controls)

    def overlay_video(
        self,
        background: str,
        overlay: str,
        position: str = "top-right",
        width: int | None = None,
        height: int | None = None,
        opacity: float = 0.8,
        start_time: float | None = None,
        duration: float | None = None,
        output: str | None = None,
        crf: int | None = None,
        preset: str | None = None,
    ) -> EditResult:
        """Picture-in-picture: overlay a video on top of another."""
        from ..models import _validate_position
        from ..engine_overlay import overlay_video as _overlay_video

        _validate_position(position)
        return _overlay_video(
            background_path=background,
            overlay_path=overlay,
            position=position,
            width=width,
            height=height,
            opacity=opacity,
            start_time=start_time,
            duration=duration,
            output_path=output,
            crf=crf,
            preset=preset,
        )

    def split_screen(
        self, left: str, right: str, layout: str = "side-by-side", output: str | None = None
    ) -> EditResult:
        """Place two videos side by side or top/bottom."""
        from ..engine_split_screen import split_screen as _split_screen

        return _split_screen(left_path=left, right_path=right, layout=layout, output_path=output)

    def detect_scenes(
        self, video: str, threshold: float = 0.3, min_scene_duration: float = 1.0
    ) -> SceneDetectionResult:
        """Detect scene changes in a video."""
        from ..engine_detect_scenes import detect_scenes as _detect_scenes

        return _detect_scenes(video, threshold=threshold, min_scene_duration=min_scene_duration)

    def create_from_images(
        self,
        images: list[str] | None = None,
        output: str | None = None,
        fps: float | int | str = 30.0,
        *,
        output_path: str | None = None,
        list_file: str | None = None,
        **kwargs: Any,
    ) -> EditResult:
        """Create a frame-exact video from a sequence of images or a list file."""
        if "inputs" in kwargs:
            raise _validation_error(
                "Use 'images=' not 'inputs=' — see Client.create_from_images() signature.",
                code="wrong_parameter_name",
            )
        if kwargs:
            raise _validation_error(
                "create_from_images() got an unexpected parameter. Use images= or list_file= and output_path=.",
                code="unexpected_parameter",
            )
        output = self._resolve_alias("output_path", output_path, "output", output)
        if not images and not list_file:
            raise _validation_error("images cannot be empty", code="empty_images")
        from ..engine_images import create_from_images as _create_from_images

        return _create_from_images(images, output_path=output, fps=fps, list_file=list_file)

    def export_frames(
        self, video: str, output_dir: str | None = None, fps: float = 1.0, format: str = "jpg"
    ) -> ImageSequenceResult:
        """Export frames from a video as images."""
        from ..engine_frames import export_frames as _export_frames

        return _export_frames(video, output_dir=output_dir, fps=fps, format=format)

    def generate_subtitles(
        self, video: str, entries: list[dict], burn: bool = False, output: str | None = None
    ) -> SubtitleResult:
        """Generate SRT subtitles from text entries and optionally burn into video."""
        from ..engine_subtitle_generate import generate_subtitles as _generate_subtitles

        return _generate_subtitles(entries, video, burn=burn, output_path=output)

    def compare_quality(self, original: str, distorted: str, metrics: list[str] | None = None) -> QualityMetricsResult:
        """Compare video quality between original and processed versions."""
        from ..engine_compare_quality import compare_quality as _compare_quality

        return _compare_quality(original, distorted, metrics=metrics)

    def repurpose_plan(
        self, video: str, output_dir: str | None = None, platforms: list[str] | None = None
    ) -> dict[str, Any]:
        """Create a dry-run repurposing manifest."""
        from ..engine_repurpose import repurpose_plan

        return repurpose_plan(video, output_dir=output_dir, platforms=platforms)

    def repurpose(
        self,
        video: str,
        output_dir: str | None = None,
        platforms: list[str] | None = None,
        include_release_checkpoint: bool = True,
        min_score: float = DEFAULT_QUALITY_GATE_SCORE,
        *,
        fit_mode: str = "crop",
        clip_mode: str = "auto",
        target_duration: float | None = None,
        legacy_captions: bool = False,
    ) -> dict[str, Any]:
        """Render a local repurposing package."""
        from ..engine_repurpose import repurpose

        return repurpose(
            video,
            output_dir=output_dir,
            platforms=platforms,
            include_release_checkpoint=include_release_checkpoint,
            min_score=min_score,
            fit_mode=fit_mode,
            clip_mode=clip_mode,  # type: ignore[arg-type]
            target_duration=target_duration,
            legacy_captions=legacy_captions,
        )

    def read_metadata(self, video: str) -> MetadataResult:
        """Read metadata tags from a video/audio file."""
        from ..engine_metadata import read_metadata as _read_metadata

        return _read_metadata(video)

    def composite_layers(
        self,
        spec: str,
        output: str | None = None,
        save_layer_plan: str | None = None,
        dry_run: bool = False,
    ) -> EditResult:
        """Composite ordered image/video/solid layers from a JSON spec.

        Supports explicit straight/premultiplied input alpha, opacity,
        transforms, timing windows, masks/mattes, allowlisted blend modes,
        and effect-noise routes to named layer/mask/mask-edge streams.
        File sources and masks must resolve inside the spec's directory.
        """
        from ..engine_composite_layers import composite_layers as _composite_layers

        return _composite_layers(spec, output_path=output, save_layer_plan=save_layer_plan, dry_run=dry_run)

    def write_metadata(self, video: str, metadata: dict[str, str], output: str | None = None) -> EditResult:
        """Write metadata tags to a video/audio file."""
        from ..engine_metadata import write_metadata as _write_metadata

        return _write_metadata(video, metadata=metadata, output_path=output)

    def stabilize(self, video: str, smoothing: float = 15, zooming: float = 0, output: str | None = None) -> EditResult:
        """Stabilize a shaky video."""
        from ..engine_stabilize import stabilize as _stabilize

        return _stabilize(video, smoothing=smoothing, zooming=zooming, output_path=output)

    def hls_segment(
        self,
        video: str,
        output_dir: str | None = None,
        segment_duration: int = 4,
        playlist_name: str = "playlist.m3u8",
        qualities: list[str] | None = None,
    ) -> EditResult:
        """Segment a video into HLS (HTTP Live Streaming) format."""
        _require_positive(
            "segment_duration", segment_duration, f"segment_duration must be positive, got {segment_duration}"
        )
        from ..models import VALID_QUALITIES

        for quality in qualities or []:
            self._validate_choice("qualities", quality, VALID_QUALITIES)
        from ..engine_hls import hls_segment as _hls_segment

        return _hls_segment(
            video,
            output_dir=output_dir,
            segment_duration=segment_duration,
            playlist_name=playlist_name,
            qualities=qualities,
        )

    def batch(
        self,
        inputs: list[str],
        operation: str,
        params: dict | None = None,
        output_dir: str | None = None,
    ) -> dict:
        """Apply the same operation to multiple video files."""
        from ..engine import video_batch

        return video_batch(inputs, operation=operation, params=params, output_dir=output_dir)
