"""Product-level workflow contracts (additive).

Public surface for the long-form stream-to-shorts workflow: strict,
JSON-serialisable data contracts plus the deterministic package writer
and the persisted human-review contract.
"""

from .package import package_approved_clip
from .package_models import *  # noqa: F403
from .shorts_package import package_approved_candidate
from .selection_evidence import measure_golden_render_ssim
from .shorts_plan import (
    SHORTS_PLATFORMS,
    IntakeReport,
    RenderRecord,
    ReviewAction,
    ReviewDecision,
    ShortsPlan,
    ShortsPlanStatus,
    ShortsPlatform,
    create_shorts_plan,
    load_shorts_plan,
    propose_shorts_plan,
    save_shorts_plan,
)
from .shorts_review import resolve_approved_candidate, review_shorts_plan
from .shorts_render import render_approved_candidate

__all__ = [  # noqa: F405
    "SHORTS_PLATFORMS",
    "IntakeReport",
    "PackageAsset",
    "PackageConfig",
    "PackageLineage",
    "PackagedClipResult",
    "PerformanceIdentifier",
    "PerformanceStatus",
    "RenderRecord",
    "ReviewAction",
    "ReviewDecision",
    "ShortsPackageManifest",
    "ShortsPlan",
    "ShortsPlanStatus",
    "ShortsPlatform",
    "ThumbnailSpec",
    "canonical_manifest_bytes",
    "create_shorts_plan",
    "load_shorts_plan",
    "manifest_artifact_digest",
    "measure_golden_render_ssim",
    "package_approved_candidate",
    "package_approved_clip",
    "package_kind",
    "parse_package_manifest",
    "propose_shorts_plan",
    "render_approved_candidate",
    "resolve_approved_candidate",
    "review_shorts_plan",
    "save_shorts_plan",
]
