"""Pure V1 subject and camera-evidence planner."""

from __future__ import annotations

import importlib
import importlib.util
import math
import os
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any, Literal

from kinocut.engine_probe import probe
from kinocut.errors import MCPVideoError, ValidationError
from kinocut.ffmpeg_helpers import _run_ffmpeg_bytes, _run_ffmpeg_sink, _validate_input_path
from kinocut.source_identity import stream_source_identity

from .models import (
    CameraMotion,
    CropLossEstimate,
    FrameEvidence,
    FrameSafeRegions,
    Landmark,
    LandmarkCapabilities,
    LandmarkKind,
    LocalSubjectTrackingResult,
    MultiSubjectAmbiguity,
    NormalizedBox,
    SourceVideo,
    SubjectObservation,
    SubjectTrack,
    TimedCameraMotion,
    TrackSample,
    TrackingBackend,
    TrackingLoss,
    VisualAnalysisPlan,
    canonical_sha256,
)


def _intersection_area(first, second) -> float:  # type: ignore[no-untyped-def]
    left = max(first.x, second.x)
    top = max(first.y, second.y)
    right = min(first.x + first.width, second.x + second.width)
    bottom = min(first.y + first.height, second.y + second.height)
    return max(0.0, right - left) * max(0.0, bottom - top)


def _canonical_frames(frames: tuple[FrameEvidence, ...], source: SourceVideo) -> tuple[FrameEvidence, ...]:
    ordered = tuple(sorted(frames, key=lambda frame: frame.timestamp_seconds))
    timestamps = [frame.timestamp_seconds for frame in ordered]
    if not ordered:
        raise ValidationError("frames", "at least one evidence frame is required")
    if len(timestamps) != len(set(timestamps)):
        raise ValidationError("frames", "timestamps must be unique")
    if timestamps[-1] > source.duration_seconds + 1e-9:
        raise ValidationError("frames", "timestamps must not exceed source duration")
    return tuple(
        frame.model_copy(
            update={
                "subjects": tuple(sorted(frame.subjects, key=lambda subject: subject.subject_id)),
                "safe_regions": tuple(sorted(frame.safe_regions, key=lambda region: region.region_id)),
            }
        )
        for frame in ordered
    )


def _subject_tracks(frames: tuple[FrameEvidence, ...]) -> tuple[tuple[SubjectTrack, ...], tuple[TrackingLoss, ...]]:
    samples_by_subject: dict[str, list[TrackSample]] = defaultdict(list)
    observations_by_frame = [{subject.subject_id: subject for subject in frame.subjects} for frame in frames]
    subject_ids = sorted({subject_id for observed in observations_by_frame for subject_id in observed})
    losses: list[TrackingLoss] = []
    tracks: list[SubjectTrack] = []
    for subject_id in subject_ids:
        for frame, observed in zip(frames, observations_by_frame, strict=True):
            subject = observed.get(subject_id)
            if subject is None:
                losses.append(TrackingLoss(subject_id=subject_id, timestamp_seconds=frame.timestamp_seconds))
                continue
            samples_by_subject[subject_id].append(
                TrackSample(
                    timestamp_seconds=frame.timestamp_seconds,
                    box=subject.box,
                    confidence=subject.confidence,
                    face_landmarks=subject.face_landmarks,
                    pose_landmarks=subject.pose_landmarks,
                )
            )
        samples = tuple(samples_by_subject[subject_id])
        tracks.append(
            SubjectTrack(
                subject_id=subject_id,
                confidence=sum(sample.confidence for sample in samples) / len(frames),
                coverage_ratio=len(samples) / len(frames),
                samples=samples,
            )
        )
    return tuple(tracks), tuple(losses)


def _ambiguities(frames: tuple[FrameEvidence, ...], confidence_delta: float) -> tuple[MultiSubjectAmbiguity, ...]:
    ambiguities = []
    for frame in frames:
        ranked = sorted(frame.subjects, key=lambda subject: (-subject.confidence, subject.subject_id))
        if len(ranked) < 2:
            continue
        delta = ranked[0].confidence - ranked[1].confidence
        if delta <= confidence_delta + 1e-12:
            ambiguities.append(
                MultiSubjectAmbiguity(
                    timestamp_seconds=frame.timestamp_seconds,
                    subject_ids=tuple(sorted((ranked[0].subject_id, ranked[1].subject_id))),
                    confidence_delta=delta,
                )
            )
    return tuple(ambiguities)


def _crop_losses(frames: tuple[FrameEvidence, ...], primary_subject_id: str) -> tuple[CropLossEstimate, ...]:
    estimates = []
    for frame in frames:
        subject = next((item for item in frame.subjects if item.subject_id == primary_subject_id), None)
        if subject is None:
            estimates.append(
                CropLossEstimate(
                    timestamp_seconds=frame.timestamp_seconds,
                    subject_id=primary_subject_id,
                    crop_box=frame.candidate_crop,
                    available=False,
                    reason="primary_subject_not_observed",
                )
            )
        elif frame.candidate_crop is None:
            estimates.append(
                CropLossEstimate(
                    timestamp_seconds=frame.timestamp_seconds,
                    subject_id=primary_subject_id,
                    crop_box=None,
                    available=False,
                    reason="candidate_crop_not_provided",
                )
            )
        else:
            retained = _intersection_area(subject.box, frame.candidate_crop) / subject.box.area
            estimates.append(
                CropLossEstimate(
                    timestamp_seconds=frame.timestamp_seconds,
                    subject_id=primary_subject_id,
                    crop_box=frame.candidate_crop,
                    available=True,
                    subject_loss=max(0.0, min(1.0, 1.0 - retained)),
                    source_crop_fraction=1.0 - frame.candidate_crop.area,
                )
            )
    return tuple(estimates)


def plan_visual_analysis(
    *,
    source: SourceVideo | Mapping[str, Any],
    frames: Iterable[FrameEvidence | Mapping[str, Any]],
    primary_subject_id: str,
    ambiguity_confidence_delta: float = 0.05,
) -> VisualAnalysisPlan:
    """Build a canonical V1 plan from already-computed local evidence."""

    if not 0.0 <= ambiguity_confidence_delta <= 1.0:
        raise ValidationError("ambiguity_confidence_delta", "must be between 0 and 1")
    source_model = SourceVideo.model_validate(source)
    frame_models = tuple(FrameEvidence.model_validate(frame) for frame in frames)
    ordered = _canonical_frames(frame_models, source_model)
    tracks, losses = _subject_tracks(ordered)
    if primary_subject_id not in {track.subject_id for track in tracks}:
        raise ValidationError("primary_subject_id", "must reference an observed opaque subject id")
    camera_motion = tuple(
        TimedCameraMotion(timestamp_seconds=frame.timestamp_seconds, **frame.camera_motion.model_dump())
        for frame in ordered
    )
    safe_regions = tuple(
        FrameSafeRegions(timestamp_seconds=frame.timestamp_seconds, regions=frame.safe_regions) for frame in ordered
    )
    capabilities = LandmarkCapabilities(
        face=any(subject.face_landmarks for frame in ordered for subject in frame.subjects),
        pose=any(subject.pose_landmarks for frame in ordered for subject in frame.subjects),
    )
    payload = {
        "source": source_model,
        "primary_subject_id": primary_subject_id,
        "frames": ordered,
        "subject_tracks": tracks,
        "tracking_losses": losses,
        "ambiguities": _ambiguities(ordered, ambiguity_confidence_delta),
        "camera_motion": camera_motion,
        "safe_regions": safe_regions,
        "crop_loss_estimates": _crop_losses(ordered, primary_subject_id),
        "landmark_capabilities": capabilities,
    }
    prototype = VisualAnalysisPlan.model_construct(
        **payload,
        plan_sha256="sha256:" + "0" * 64,
    )
    return VisualAnalysisPlan(
        **payload,
        plan_sha256=canonical_sha256(prototype, exclude={"plan_sha256"}),
    )


_SHOT_CUT_MAD_THRESHOLD = 32.0
_GRID_COLS = 16
_GRID_ROWS = 9


def _frame_border_median(frame: bytes, width: int, height: int) -> int:
    if height <= 0 or width <= 0:
        return 0
    total = width * height
    if len(frame) >= total:
        try:
            import numpy as np  # type: ignore[import-not-found]
        except ImportError:
            np = None
        if np is not None:
            grid = np.frombuffer(frame, dtype=np.uint8, count=total).reshape((height, width))
            parts = [grid[0]]
            if height > 1:
                parts.append(grid[height - 1])
            if height > 2:
                parts.append(grid[1 : height - 1, 0])
                if width > 1:
                    parts.append(grid[1 : height - 1, width - 1])
            border_arr = np.sort(np.concatenate(parts))
            return int(border_arr[border_arr.size // 2])
    border: list[int] = []
    border.extend(frame[:width])
    border.extend(frame[(height - 1) * width : height * width])
    for y in range(1, height - 1):
        border.append(frame[y * width])
        border.append(frame[y * width + width - 1])
    if not border:
        return 0
    border.sort()
    return border[len(border) // 2]


def _frame_mad_and_shift(prev: bytes, curr: bytes, width: int, height: int) -> tuple[float, float, float]:
    total = width * height
    if total <= 0 or len(prev) < total or len(curr) < total:
        return 0.0, 0.0, 0.0
    half_x = width // 2
    half_y = height // 2
    try:
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        np = None
    if np is not None:
        p = np.frombuffer(prev, dtype=np.uint8, count=total).reshape((height, width)).astype(np.int32)
        c = np.frombuffer(curr, dtype=np.uint8, count=total).reshape((height, width)).astype(np.int32)
        diff = np.abs(c - p)
        mad_sum = int(diff.sum())
        left_diff = int(diff[:, :half_x].sum())
        right_diff = mad_sum - left_diff
        top_diff = int(diff[:half_y, :].sum())
        bottom_diff = mad_sum - top_diff
    else:
        mad_sum = 0
        left_diff = 0
        right_diff = 0
        top_diff = 0
        bottom_diff = 0
        for y in range(height):
            row_off = y * width
            for x in range(width):
                diff_px = abs(curr[row_off + x] - prev[row_off + x])
                mad_sum += diff_px
                if x < half_x:
                    left_diff += diff_px
                else:
                    right_diff += diff_px
                if y < half_y:
                    top_diff += diff_px
                else:
                    bottom_diff += diff_px
    mad = mad_sum / total
    norm = max(1.0, float(mad_sum))
    dx = max(-1.0, min(1.0, (right_diff - left_diff) / norm))
    dy = max(-1.0, min(1.0, (bottom_diff - top_diff) / norm))
    return mad, dx, dy


def _grid_cell_avg_scores(
    curr: bytes,
    neighbor: bytes | None,
    width: int,
    height: int,
    bg_luma: int,
    use_motion: bool,
) -> list[float]:
    num_cells = _GRID_COLS * _GRID_ROWS
    if width <= 0 or height <= 0:
        return [0.0] * num_cells
    try:
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        np = None
    if np is not None:
        total = width * height
        c = np.frombuffer(curr, dtype=np.uint8, count=total).reshape((height, width)).astype(np.float64)
        left = np.concatenate((c[:, :1], c[:, :-1]), axis=1)
        up = np.concatenate((c[:1, :], c[:-1, :]), axis=0)
        edge = np.abs(c - left) + np.abs(c - up)
        fg = np.abs(c - float(bg_luma))
        if use_motion and neighbor is not None:
            n = np.frombuffer(neighbor, dtype=np.uint8, count=total).reshape((height, width)).astype(np.float64)
            score = 0.55 * np.abs(c - n) + 0.30 * edge + 0.15 * fg
        else:
            score = 0.60 * edge + 0.40 * fg
        gy_idx = np.minimum(_GRID_ROWS - 1, (np.arange(height) * _GRID_ROWS) // height)
        gx_idx = np.minimum(_GRID_COLS - 1, (np.arange(width) * _GRID_COLS) // width)
        cell_idx = (gy_idx[:, None] * _GRID_COLS + gx_idx[None, :]).ravel()
        sums = np.bincount(cell_idx, weights=score.ravel(), minlength=num_cells)
        counts = np.bincount(cell_idx, minlength=num_cells)
        return [float(sums[i] / counts[i]) if counts[i] > 0 else 0.0 for i in range(num_cells)]

    cell_scores = [0.0] * num_cells
    cell_counts = [0] * num_cells
    for y in range(height):
        gy = min(_GRID_ROWS - 1, (y * _GRID_ROWS) // height)
        row_off = y * width
        prev_row_off = max(0, y - 1) * width
        for x in range(width):
            gx = min(_GRID_COLS - 1, (x * _GRID_COLS) // width)
            idx = row_off + x
            val = curr[idx]
            edge_px = abs(val - curr[row_off + max(0, x - 1)]) + abs(val - curr[prev_row_off + x])
            fg_px = abs(val - bg_luma)
            if use_motion and neighbor is not None:
                px_score = 0.55 * abs(val - neighbor[idx]) + 0.30 * edge_px + 0.15 * fg_px
            else:
                px_score = 0.60 * edge_px + 0.40 * fg_px
            cell_idx_py = gy * _GRID_COLS + gx
            cell_scores[cell_idx_py] += px_score
            cell_counts[cell_idx_py] += 1
    return [cell_scores[i] / cell_counts[i] if cell_counts[i] > 0 else 0.0 for i in range(num_cells)]


def _detect_subject_box_ffmpeg(
    curr: bytes,
    neighbor: bytes | None,
    width: int,
    height: int,
    *,
    is_cut: bool,
) -> tuple[NormalizedBox, float]:
    """Detect the dominant moving/salient region from downscaled luma frames."""
    bg_luma = _frame_border_median(curr, width, height)
    use_motion = neighbor is not None and not is_cut and len(neighbor) == len(curr)
    avg_scores = _grid_cell_avg_scores(curr, neighbor, width, height, bg_luma, use_motion)
    peak = max(avg_scores, default=0.0)
    if peak < 3.0:
        return NormalizedBox(x=0.35, y=0.2, width=0.30, height=0.55), 0.35

    threshold = peak * 0.45
    active = [(i % _GRID_COLS, i // _GRID_COLS, s) for i, s in enumerate(avg_scores) if s >= threshold]
    min_gx = min(gx for gx, _, _ in active)
    max_gx = max(gx for gx, _, _ in active)
    min_gy = min(gy for _, gy, _ in active)
    max_gy = max(gy for _, gy, _ in active)

    x0 = max(0.0, min_gx / _GRID_COLS)
    y0 = max(0.0, min_gy / _GRID_ROWS)
    x1 = min(1.0, (max_gx + 1) / _GRID_COLS)
    y1 = min(1.0, (max_gy + 1) / _GRID_ROWS)

    box_w = max(0.14, x1 - x0)
    box_h = max(0.20, y1 - y0)
    cx = min(1.0 - box_w / 2.0, max(box_w / 2.0, (x0 + x1) / 2.0))
    cy = min(1.0 - box_h / 2.0, max(box_h / 2.0, (y0 + y1) / 2.0))
    confidence = round(min(0.92, max(0.55, 0.50 + peak / 110.0)), 4)
    return (
        NormalizedBox(
            x=round(cx - box_w / 2.0, 6),
            y=round(cy - box_h / 2.0, 6),
            width=round(min(1.0, box_w), 6),
            height=round(min(1.0, box_h), 6),
        ),
        confidence,
    )


def _load_opencv_face_detector() -> tuple[Any, Any] | None:
    """Return ``(cv2_module, cascade_classifier)`` when OpenCV face detection is usable."""
    try:
        cv2 = importlib.import_module("cv2")
    except ImportError:
        return None
    cascade_cls = getattr(cv2, "CascadeClassifier", None)
    data_mod = getattr(cv2, "data", None)
    if cascade_cls is None:
        return None
    cascades_dir = getattr(data_mod, "haarcascades", "") if data_mod is not None else ""
    cascade_path = os.path.join(cascades_dir, "haarcascade_frontalface_default.xml") if cascades_dir else ""
    detector = cascade_cls(cascade_path) if cascade_path and os.path.isfile(cascade_path) else cascade_cls()
    empty_fn = getattr(detector, "empty", None)
    if callable(empty_fn) and empty_fn():
        return None
    return cv2, detector


def _detect_faces_opencv(
    cv2_detector: tuple[Any, Any],
    frame: bytes,
    width: int,
    height: int,
) -> list[tuple[NormalizedBox, Landmark]]:
    _cv2, detector = cv2_detector
    try:
        import numpy as np  # type: ignore[import-not-found]

        arr: Any = np.frombuffer(frame, dtype=np.uint8).reshape((height, width))
    except ImportError:
        arr = [list(frame[y * width : (y + 1) * width]) for y in range(height)]
    try:
        rects = detector.detectMultiScale(arr, scaleFactor=1.1, minNeighbors=3, minSize=(16, 16))
    except TypeError:
        rects = detector.detectMultiScale(arr)
    results: list[tuple[NormalizedBox, Landmark]] = []
    for rect in rects or ():
        if len(rect) < 4:
            continue
        fx, fy, fw, fh = (float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]))
        if fw <= 0 or fh <= 0:
            continue
        nx = max(0.0, min(1.0 - 1e-4, fx / width))
        ny = max(0.0, min(1.0 - 1e-4, fy / height))
        nw = max(1e-4, min(1.0 - nx, fw / width))
        nh = max(1e-4, min(1.0 - ny, fh / height))
        box = NormalizedBox(x=round(nx, 6), y=round(ny, 6), width=round(nw, 6), height=round(nh, 6))
        landmark = Landmark(
            name="face_center",
            kind=LandmarkKind.FACE,
            x=round(box.center_x, 6),
            y=round(box.center_y, 6),
            confidence=0.92,
        )
        results.append((box, landmark))
    results.sort(key=lambda item: (-item[0].area, item[0].x))
    return results


def _validate_tracking_params(sample_fps: float, max_frames: int, backend: str) -> None:
    if isinstance(sample_fps, bool) or not math.isfinite(sample_fps) or sample_fps <= 0.0:
        raise ValidationError("sample_fps", "must be a positive finite number")
    if isinstance(max_frames, bool) or not isinstance(max_frames, int) or max_frames < 1:
        raise ValidationError("max_frames", "must be a positive integer")
    if backend not in {"auto", "ffmpeg", "opencv"}:
        raise ValidationError("backend", "must be auto, ffmpeg, or opencv")


def _decode_gray_frames(
    source_path: str,
    effective_fps: float,
    aw: int,
    ah: int,
    target_count: int,
) -> list[bytes]:
    raw = _run_ffmpeg_bytes(
        [
            "-v",
            "error",
            "-i",
            source_path,
            "-vf",
            f"fps={effective_fps:.6f},scale={aw}:{ah}",
            "-frames:v",
            str(target_count),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ]
    )
    frame_bytes = aw * ah
    frame_count = len(raw) // frame_bytes
    if frame_count == 0:
        raise MCPVideoError(
            "no video frames could be decoded for subject tracking",
            error_type="processing_error",
            code="no_video_frames",
        )
    return [raw[i * frame_bytes : (i + 1) * frame_bytes] for i in range(frame_count)]


def _build_single_frame_evidence(
    index: int,
    frame: bytes,
    prev: bytes | None,
    neighbor: bytes | None,
    aw: int,
    ah: int,
    ts: float,
    cv2_pair: Any,
) -> tuple[FrameEvidence, bool]:
    mad, dx, dy = _frame_mad_and_shift(prev, frame, aw, ah) if prev is not None else (0.0, 0.0, 0.0)
    is_cut = index > 0 and mad >= _SHOT_CUT_MAD_THRESHOLD

    subjects: list[SubjectObservation] = []
    if cv2_pair is not None:
        faces = _detect_faces_opencv(cv2_pair, frame, aw, ah)
        for face_idx, (box, landmark) in enumerate(faces):
            subjects.append(
                SubjectObservation(
                    subject_id=f"subject-{face_idx}",
                    box=box,
                    confidence=0.92 if face_idx == 0 else max(0.65, 0.90 - 0.06 * face_idx),
                    face_landmarks=(landmark,),
                )
            )
    if not subjects:
        box, conf = _detect_subject_box_ffmpeg(frame, neighbor, aw, ah, is_cut=is_cut)
        subjects.append(
            SubjectObservation(
                subject_id="subject-0",
                box=box,
                confidence=round(conf * 0.85, 4) if cv2_pair is not None else conf,
            )
        )
    evidence = FrameEvidence(
        timestamp_seconds=ts,
        subjects=tuple(subjects),
        camera_motion=CameraMotion(
            dx=round(dx, 5),
            dy=round(dy, 5),
            rotation_degrees=0.0,
            zoom_delta=0.0,
            confidence=0.85 if not is_cut else 0.4,
        ),
    )
    return evidence, is_cut


def _build_frame_evidence(
    index: int,
    frames_raw: list[bytes],
    aw: int,
    ah: int,
    ts: float,
    cv2_pair: Any,
) -> tuple[FrameEvidence, bool]:
    frame = frames_raw[index]
    prev = frames_raw[index - 1] if index > 0 else None
    neighbor = prev if prev is not None else (frames_raw[1] if len(frames_raw) > 1 else None)
    return _build_single_frame_evidence(index, frame, prev, neighbor, aw, ah, ts, cv2_pair)


class _GrayFrameEvidenceSink:
    """Two-frame sliding-window sink building FrameEvidence without buffering full video."""

    def __init__(self, aw: int, ah: int, effective_fps: float, duration: float, cv2_pair: Any) -> None:
        self._aw = aw
        self._ah = ah
        self._frame_bytes = aw * ah
        self._effective_fps = effective_fps
        self._duration = duration
        self._cv2_pair = cv2_pair
        self._buf = bytearray(self._frame_bytes)
        self._mv = memoryview(self._buf)
        self._filled = 0
        self._pending_first: bytes | None = None
        self._prev: bytes | None = None
        self._index = 0
        self.evidences: list[FrameEvidence] = []
        self.shot_cuts: list[float] = []

    def _emit(self, idx: int, frame: bytes, prev: bytes | None, neighbor: bytes | None) -> None:
        ts = min(self._duration, round(idx / self._effective_fps, 4))
        if idx > 0 and self.evidences and ts <= self.evidences[-1].timestamp_seconds:
            ts = min(self._duration, round(self.evidences[-1].timestamp_seconds + 1e-3, 4))
        evidence, is_cut = _build_single_frame_evidence(
            idx, frame, prev, neighbor, self._aw, self._ah, ts, self._cv2_pair
        )
        if is_cut:
            self.shot_cuts.append(ts)
        self.evidences.append(evidence)

    def _consume_frame(self, frame: bytes) -> None:
        if self._index == 0 and self._pending_first is None:
            self._pending_first = frame
        elif self._pending_first is not None:
            first = self._pending_first
            self._pending_first = None
            self._emit(0, first, None, frame)
            self._emit(1, frame, first, first)
            self._prev = frame
            self._index = 2
        else:
            prev = self._prev
            self._emit(self._index, frame, prev, prev)
            self._prev = frame
            self._index += 1

    def write(self, chunk: memoryview | bytes) -> int:
        view = memoryview(chunk)
        total = len(view)
        pos = 0
        fb = self._frame_bytes
        while pos < total:
            take = min(fb - self._filled, total - pos)
            self._mv[self._filled : self._filled + take] = view[pos : pos + take]
            self._filled += take
            pos += take
            if self._filled == fb:
                self._consume_frame(bytes(self._buf))
                self._filled = 0
        return total

    def flush(self) -> None:
        return None

    def finish(self) -> tuple[list[FrameEvidence], list[float]]:
        if self._pending_first is not None:
            first = self._pending_first
            self._pending_first = None
            self._emit(0, first, None, None)
            self._index = 1
        if not self.evidences:
            raise MCPVideoError(
                "no video frames could be decoded for subject tracking",
                error_type="processing_error",
                code="no_video_frames",
            )
        return self.evidences, self.shot_cuts


def _stream_frame_evidence(
    source_path: str,
    effective_fps: float,
    aw: int,
    ah: int,
    target_count: int,
    duration: float,
    cv2_pair: Any,
) -> tuple[list[FrameEvidence], list[float]]:
    sink = _GrayFrameEvidenceSink(aw, ah, effective_fps, duration, cv2_pair)
    _run_ffmpeg_sink(
        [
            "-v",
            "error",
            "-i",
            source_path,
            "-vf",
            f"fps={effective_fps:.6f},scale={aw}:{ah}",
            "-frames:v",
            str(target_count),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ],
        sink,
    )
    return sink.finish()


def extract_local_frame_evidence(
    input_path: str,
    *,
    sample_fps: float = 2.0,
    max_frames: int = 120,
    backend: Literal["auto", "ffmpeg", "opencv"] = "auto",
) -> LocalSubjectTrackingResult:
    """Extract local ``FrameEvidence`` and shot cuts via OpenCV (when available) or FFmpeg."""
    _validate_tracking_params(sample_fps, max_frames, backend)

    source_path = _validate_input_path(input_path)
    info = probe(source_path)
    identity = stream_source_identity(source_path)
    duration = max(0.01, float(info.duration))
    src_w = int(getattr(info, "display_width", None) or info.width)
    src_h = int(getattr(info, "display_height", None) or info.height)

    cv2_pair = None if backend == "ffmpeg" else _load_opencv_face_detector()
    if backend == "opencv" and cv2_pair is None:
        raise MCPVideoError(
            "OpenCV face detector is unavailable in this environment",
            error_type="dependency_error",
            code="missing_opencv",
        )
    chosen_backend: TrackingBackend = "opencv" if cv2_pair is not None else "ffmpeg"

    target_count = max(1, min(max_frames, math.ceil(duration * sample_fps)))
    effective_fps = min(sample_fps, target_count / duration)
    aw = 320 if chosen_backend == "opencv" else 160
    ah = max(2, round(aw * src_h / max(1, src_w)) // 2 * 2)

    evidences, shot_cuts = _stream_frame_evidence(source_path, effective_fps, aw, ah, target_count, duration, cv2_pair)

    source_model = SourceVideo(
        sha256=identity.asset_id,
        width=src_w,
        height=src_h,
        duration_seconds=max(duration, evidences[-1].timestamp_seconds),
    )
    return LocalSubjectTrackingResult(
        source=source_model,
        frames=tuple(evidences),
        primary_subject_id="subject-0",
        shot_cuts=tuple(shot_cuts),
        backend_used=chosen_backend,
    )


def analyze_local_subjects(
    input_path: str,
    *,
    sample_fps: float = 2.0,
    max_frames: int = 120,
    backend: Literal["auto", "ffmpeg", "opencv"] = "auto",
) -> tuple[VisualAnalysisPlan, LocalSubjectTrackingResult]:
    """Run local subject tracking and return a validated ``VisualAnalysisPlan``."""
    tracking = extract_local_frame_evidence(
        input_path,
        sample_fps=sample_fps,
        max_frames=max_frames,
        backend=backend,
    )
    plan = plan_visual_analysis(
        source=tracking.source,
        frames=tracking.frames,
        primary_subject_id=tracking.primary_subject_id,
    )
    return plan, tracking
