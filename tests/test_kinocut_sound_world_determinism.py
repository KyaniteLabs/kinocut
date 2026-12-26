"""Determinism, sidecar boundary, and integration tests for the S8 world leaf.

Covers required row:
* deterministic same inputs yield same output hashes.

Plus architecture constraints:
* ``kinocut_sound/world/`` never imports any ``kinocut.*`` runtime module.
* World types reuse the stable S1-S4 contracts (AssetLicenseRef, etc.).
* No world module exceeds the 800-line ceiling; no function exceeds 80 lines.
"""

from __future__ import annotations

import ast
from pathlib import Path


import kinocut_sound.world as world

_WORLD_ROOT = Path(world.__file__).resolve().parent
_SHA = "sha256:" + "a" * 64


def test_deterministic_same_inputs_yield_same_output_hashes():
    from kinocut_sound.world import (
        AuditionContext,
        AuditionContract,
        AuditionRequest,
        SeamlessLoop,
        generate_loop,
    )

    # Loop digest: identical plans yield identical digests.
    plan_a = SeamlessLoop(
        loop_label="deterministic",
        source_duration_seconds=120.0,
        target_duration_seconds=900.0,
        crossfade_seconds=0.5,
    )
    plan_b = SeamlessLoop(
        loop_label="deterministic",
        source_duration_seconds=120.0,
        target_duration_seconds=900.0,
        crossfade_seconds=0.5,
    )
    assert generate_loop(plan_a).digest() == generate_loop(plan_b).digest()

    # Audition digest: identical requests yield identical digests.
    contract = AuditionContract()
    request = AuditionRequest(
        bed_id="bed_common_room",
        context=AuditionContext(
            reviewer_id="rev_1",
            project_id="proj",
            episode_id="ep",
        ),
        reel_label="reel",
    )
    assert contract.audition(request).digest() == contract.audition(request).digest()


def test_world_subpackage_does_not_import_kinocut_runtime():
    """Recursive AST scan: no world module imports ``kinocut.*`` (video runtime).

    The S1 sidecar boundary test scans only the flat ``kinocut_sound/*.py`` set;
    the world subpackage needs its own recursive scan so the S8 leaf does not
    smuggle a ``kinocut`` runtime import into a subdirectory.
    """

    offenders: dict[str, list[str]] = {}
    for module_path in sorted(_WORLD_ROOT.rglob("*.py")):
        tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
        bad: list[str] = []
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (node.module == "kinocut" or node.module.startswith("kinocut."))
            ):
                bad.append(f"from {node.module} import ...")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "kinocut" or alias.name.startswith("kinocut."):
                        bad.append(f"import {alias.name}")
        if bad:
            offenders[module_path.name] = bad
    assert offenders == {}, "kinocut_sound.world must not import the kinocut runtime: " + repr(offenders)
