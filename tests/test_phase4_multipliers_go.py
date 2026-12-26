"""Phase 4 Multipliers formal GO suite."""

from __future__ import annotations

from pathlib import Path

from kinocut.multipliers import (
    export_otio_json,
    import_otio_json,
    plan_generative_last_mile,
)


def test_generative_local_default_and_paid_cap() -> None:
    local = plan_generative_last_mile("broll sky", provider="local", max_spend_usd=0.0, estimated_spend_usd=0.0)
    assert local.allowed is True or local.to_dict().get("allowed") is True
    assert local.executable is False
    paid = plan_generative_last_mile(
        "broll sky",
        provider="paid",
        max_spend_usd=0.0,
        estimated_spend_usd=1.5,
    )
    d = paid.to_dict() if hasattr(paid, "to_dict") else paid
    assert d.get("allowed") is False
    assert d.get("executable") is False


def test_otio_kinocut_ir_roundtrip_documented_scope(tmp_path: Path) -> None:
    timeline = {
        "ir_schema_version": 1,
        "name": "demo",
        "timebase": {"numerator": 1, "denominator": 30},
        "sources": {"s1": {"path": "media/in.mp4"}},
        "nodes": [
            {
                "id": "c1",
                "kind": "clip",
                "depends_on": [],
                "inputs": {"src": "@sources.s1"},
                "params": {
                    "start": {"numerator": 0, "denominator": 1},
                    "duration": {"numerator": 30, "denominator": 1},
                },
                "output": "@outputs.final",
            }
        ],
        "outputs": {"final": {"path": "out/final.mp4"}},
    }
    out = tmp_path / "demo.otio.json"
    exp = export_otio_json(timeline, str(out))
    assert exp["artifact_kind"] == "otio_export"
    assert out.is_file()
    imported = import_otio_json(str(out))
    assert imported["artifact_kind"] == "timeline_ir"
    assert imported["name"] == "demo"
    assert any(n["id"] == "c1" for n in imported["nodes"])
    # Interchange scope: kinocut_ir-embedded JSON, not foreign OTIO libraries
