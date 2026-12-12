"""Deterministic, planning-only visual intelligence contracts."""

from .analysis import analyze_local_subjects, extract_local_frame_evidence, plan_visual_analysis
from .models import (
    CameraMotion,
    CropBudget,
    CropTarget,
    FrameEvidence,
    Landmark,
    LandmarkKind,
    LocalSubjectTrackingResult,
    NormalizedBox,
    SafeRegion,
    SafeRegionKind,
    SourceVideo,
    SpeakerTurn,
    SubjectObservation,
    TrackingBackend,
    VisualAnalysisPlan,
)
from .reframe import plan_subject_aware_reframe
from .reframe_render import ReframeRenderReceipt, render_reframe_plan
from .stabilization import plan_stabilization
from .verification import (
    verify_borders,
    verify_crop_continuity,
    verify_crop_resolution,
    verify_duration_and_sync,
    verify_motion_reduction,
    verify_safe_zone_coverage,
    verify_subject_coverage,
)

__all__ = [
    "CameraMotion",
    "CropBudget",
    "CropTarget",
    "FrameEvidence",
    "Landmark",
    "LandmarkKind",
    "LocalSubjectTrackingResult",
    "NormalizedBox",
    "ReframeRenderReceipt",
    "SafeRegion",
    "SafeRegionKind",
    "SourceVideo",
    "SpeakerTurn",
    "SubjectObservation",
    "TrackingBackend",
    "VisualAnalysisPlan",
    "analyze_local_subjects",
    "extract_local_frame_evidence",
    "plan_stabilization",
    "plan_subject_aware_reframe",
    "plan_visual_analysis",
    "render_reframe_plan",
    "verify_borders",
    "verify_crop_continuity",
    "verify_crop_resolution",
    "verify_duration_and_sync",
    "verify_motion_reduction",
    "verify_safe_zone_coverage",
    "verify_subject_coverage",
]
