"""A failed caption QA verdict refuses the repurpose package.

At kinocut ``be71423b`` a rendered ``tiktok`` package whose captions failed QA
(``captions.qa.status=failed``, six safe-area violations) still reported
``success=true`` and ``release_checkpoint.quality.gate_passed=true``: the gate
never read the caption verdict. These tests pin the fail-closed contract. The
package is refused before export, nothing it rendered is left behind, and the
failure record on disk names the caption gate and its reason.

Since the caption layout (``kinocut.subtitle_layout``) the gate also trusts the
right evidence: 9:16 captions are laid out for the safe area and the verdict is
read from the ink libass rendered, so a cue no layout fits and a renderer that
drifts from the layout are both refused as ``safe_area``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import engine_repurpose
from kinocut.engine_repurpose import repurpose
from kinocut.errors import MCPVideoError

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")

ROOT = Path(__file__).resolve().parents[1]

# The caption verdict Product measured on the refused package (card t_fe756044, run G).
FAILED_QA = {
    "status": "failed",
    "passed": False,
    "profile": "vertical",
    "cue_count": 7,
    "max_cps": 18.0,
    "overlap_count": 0,
    "safe_area_violations": 6,
    "findings": {"safe_area": 6},
}
PASSED_QA = {
    "status": "passed",
    "passed": True,
    "profile": "vertical",
    "cue_count": 7,
    "max_cps": 18.0,
    "overlap_count": 0,
    "safe_area_violations": 0,
    "findings": {},
}

# A cue no allowed layout fits: one 44-character word is wider than the vertical safe box at
# every font size the renderer may use, and 44 characters over 1.8 s stays under the 25
# characters/s reading-speed ceiling, so the safe-area check is the only finding and the
# refusal isolates it. Compliant captions for the control: one short line, well inside the box.
OVERFLOW_CAPTIONS = ROOT / "tests" / "fixtures" / "repurpose_caption_safe_area_overflow.srt"
COMPLIANT_CAPTIONS = "1\n00:00:00,100 --> 00:00:01,900\nHello vertical world\n"
SAFE_BOX = [86, 154, 994, 1766]  # the vertical profile's title-safe box, in display pixels


def _stub_render(monkeypatch, *, caption_qa: dict | None) -> list[str]:
    """Replace compilation and rendering with stubs; only the caption compile reports ``caption_qa``.

    Returns the list of paths handed to ``render_variant``, so a test can prove the
    package was refused before anything was encoded or packaged.
    """
    from kinocut.repurpose_compiled import AudioNormalizePlan, CompiledVariantPlan, SourceRange, SpatialTransform

    exported: list[str] = []

    def write(path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(b"rendered")
        return SimpleNamespace(output_path=path, encoder_metadata=None)

    monkeypatch.setattr(engine_repurpose, "_validate_input_path", lambda path: path)
    monkeypatch.setattr(
        engine_repurpose,
        "probe",
        lambda _path: SimpleNamespace(
            duration=2.0, display_resolution="640x360", aspect_ratio="16:9", audio_codec="aac"
        ),
    )

    def compile_stub(analysis, *, platform, preset, output_path, captions_srt=None, **_kwargs):
        cap_block = next((b for b in preset["hyperframes_blocks"] if b in engine_repurpose._CAPTION_BLOCKS), None)
        return CompiledVariantPlan(
            platform=platform,
            aspect_ratio=preset["aspect_ratio"],
            source_path=analysis.source_path,
            output_path=output_path,
            source_range=SourceRange(0.0, analysis.duration),
            fps=30.0,
            sample_rate=48000,
            has_audio=True,
            spatial=SpatialTransform("crop", preset["width"], preset["height"], "null"),
            audio=AudioNormalizePlan(enabled=True, target_lufs=float(preset["target_lufs"])),
            blocks=tuple(preset["hyperframes_blocks"]),
            omitted_blocks=(),
            caption_block=cap_block if captions_srt else None,
            caption_layout_name="safe-area" if (cap_block and captions_srt) else None,
            caption_profile="vertical" if (cap_block and captions_srt) else None,
            caption_ass_content="[Events]\n" if (cap_block and captions_srt) else None,
            caption_qa=caption_qa if (cap_block and captions_srt) else None,
            caption_srt_path=captions_srt,
        )

    monkeypatch.setattr(engine_repurpose, "compile_variant", compile_stub)

    def render_stub(plan, **_kwargs):
        exported.append(plan.output_path)
        return write(plan.output_path)

    monkeypatch.setattr(engine_repurpose, "render_variant", render_stub)
    monkeypatch.setattr(engine_repurpose, "thumbnail", lambda _source, *, output_path: write(output_path))
    monkeypatch.setattr(
        engine_repurpose, "storyboard", lambda *_args, **_kwargs: SimpleNamespace(model_dump=lambda: {"frames": []})
    )
    monkeypatch.setattr(
        engine_repurpose, "assert_quality", lambda *_args, **_kwargs: {"gate_passed": True, "checks": []}
    )
    return exported


def _package(tmp_path: Path) -> tuple[Path, Path, Path]:
    package = tmp_path / "package"
    package.mkdir()
    sentinel = package / "keep.txt"
    sentinel.write_text("caller-owned", encoding="utf-8")
    captions = tmp_path / "captions.srt"
    captions.write_text(COMPLIANT_CAPTIONS, encoding="utf-8")
    return package, sentinel, captions


def _record(package: Path) -> dict:
    return json.loads((package / "repurpose_manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("platform", ["tiktok", "youtube-shorts", "instagram-post"])
def test_failed_caption_qa_refuses_every_captioned_variant_and_names_the_gate(tmp_path, monkeypatch, platform):
    package, sentinel, captions = _package(tmp_path)
    exported = _stub_render(monkeypatch, caption_qa=FAILED_QA)
    requested: list[dict] = []
    compile_fn = engine_repurpose.compile_variant

    def spy(*args, **kwargs):
        requested.append(kwargs)
        return compile_fn(*args, **kwargs)

    monkeypatch.setattr(engine_repurpose, "compile_variant", spy)

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(
            str(tmp_path / "source.mp4"), output_dir=str(package), platforms=[platform], captions_srt=str(captions)
        )

    assert refusal.value.code == "caption_qa_failed"
    assert refusal.value.error_type == "quality_error"
    assert f"caption_qa ({platform})" in str(refusal.value)
    assert "safe_area=6" in str(refusal.value)
    assert requested and requested[0]["captions_enabled"] is True  # the gate asks for a verdict on every variant
    assert exported == []  # refused before export: a failed caption track is never packaged
    assert sentinel.read_text(encoding="utf-8") == "caller-owned"
    assert sorted(path.name for path in package.iterdir()) == ["keep.txt", "repurpose_manifest.json"]

    record = _record(package)
    assert record["success"] is False
    assert record["gate_passed"] is False
    assert record["error"]["code"] == "caption_qa_failed"
    assert record["failed_gates"] == [
        {
            "gate": "caption_qa",
            "platform": platform,
            "passed": False,
            "status": "failed",
            "reasons": ["safe_area"],
            "findings": {"safe_area": 6},
            "cue_count": 7,
            "message": "caption QA failed with safe_area=6 (7 cues)",
        }
    ]
    variant = record["variants"][0]
    assert variant["platform"] == platform
    assert variant["failed_gates"] == record["failed_gates"]
    assert variant["captions"]["rendered"] is True
    assert variant["captions"]["qa"] == FAILED_QA
    # Nothing this run rendered survived, so the record advertises no output.
    assert not {"output_path", "thumbnail", "storyboard", "release_checkpoint"} & variant.keys()


@pytest.mark.parametrize(
    "caption_qa, status, reason",
    [
        ({"status": "unavailable", "passed": None, "profile": "vertical"}, "unavailable", "unavailable"),
        (
            {"status": "failed", "passed": False, "profile": "vertical", "cue_count": 0, "findings": {}},
            "failed",
            "no_verified_cues",
        ),
        (None, "not_evaluated", "not_evaluated"),
    ],
)
def test_a_caption_verdict_that_is_not_a_pass_fails_closed(tmp_path, monkeypatch, caption_qa, status, reason):
    package, _sentinel, captions = _package(tmp_path)
    exported = _stub_render(monkeypatch, caption_qa=caption_qa)

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(
            str(tmp_path / "source.mp4"), output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions)
        )

    assert refusal.value.code == "caption_qa_failed"
    assert exported == []
    gate = _record(package)["failed_gates"][0]
    assert gate["gate"] == "caption_qa"
    assert gate["status"] == status
    assert gate["reasons"] == [reason]


def test_caption_gate_cannot_be_skipped_with_the_release_checkpoint_opt_out(tmp_path, monkeypatch):
    package, _sentinel, captions = _package(tmp_path)
    _stub_render(monkeypatch, caption_qa=FAILED_QA)

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(
            str(tmp_path / "source.mp4"),
            output_dir=str(package),
            platforms=["tiktok"],
            captions_srt=str(captions),
            include_release_checkpoint=False,
            min_score=0,
        )

    assert refusal.value.code == "caption_qa_failed"
    assert _record(package)["failed_gates"][0]["gate"] == "caption_qa"


def test_release_quality_refusal_is_recorded_as_its_own_gate(tmp_path, monkeypatch):
    package, sentinel, captions = _package(tmp_path)
    exported = _stub_render(monkeypatch, caption_qa=PASSED_QA)
    refusal = MCPVideoError(
        "Quality gate failed: score 12.0 < 80.0", error_type="quality_error", code="quality_gate_failed"
    )

    def reject(*_args, **_kwargs):
        raise refusal

    monkeypatch.setattr(engine_repurpose, "_release_checkpoint", reject)

    with pytest.raises(MCPVideoError) as raised:
        repurpose(
            str(tmp_path / "source.mp4"), output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions)
        )

    assert raised.value is refusal  # the caller still gets the gate's own error
    assert exported  # this gate runs after export, which is why the record names no output
    assert sentinel.read_text(encoding="utf-8") == "caller-owned"
    assert sorted(path.name for path in package.iterdir()) == ["keep.txt", "repurpose_manifest.json"]
    record = _record(package)
    assert record["success"] is False
    assert record["gate_passed"] is False
    assert record["failed_gates"] == [
        {
            "gate": "release_quality",
            "platform": "tiktok",
            "passed": False,
            "code": "quality_gate_failed",
            "message": record["error"]["message"],
        }
    ]
    assert record["error"]["code"] == "quality_gate_failed"
    assert not {"output_path", "thumbnail", "storyboard", "release_checkpoint"} & record["variants"][0].keys()


def test_a_failure_that_is_not_a_gate_verdict_leaves_no_record(tmp_path, monkeypatch):
    package, sentinel, captions = _package(tmp_path)
    _stub_render(monkeypatch, caption_qa=PASSED_QA)

    def crash(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(engine_repurpose, "_release_checkpoint", crash)

    with pytest.raises(RuntimeError, match="disk full"):
        repurpose(
            str(tmp_path / "source.mp4"), output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions)
        )

    assert [path.name for path in package.iterdir()] == ["keep.txt"]
    assert sentinel.read_text(encoding="utf-8") == "caller-owned"


def test_retry_after_a_caption_refusal_starts_clean_without_overwrite_consent(tmp_path, monkeypatch):
    package, _sentinel, captions = _package(tmp_path)
    _stub_render(monkeypatch, caption_qa=FAILED_QA)
    source = str(tmp_path / "source.mp4")

    with pytest.raises(MCPVideoError):
        repurpose(source, output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions))
    assert _record(package)["success"] is False

    _stub_render(monkeypatch, caption_qa=PASSED_QA)
    result = repurpose(source, output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions))

    assert result["success"] is True
    assert result["variants"][0]["captions"]["qa"]["status"] == "passed"
    record = _record(package)
    assert record["success"] is True
    assert "failed_gates" not in record
    assert Path(result["variants"][0]["output_path"]).is_file()


def test_a_record_kinocut_did_not_write_is_never_cleared_for_a_retry(tmp_path, monkeypatch):
    package, _sentinel, captions = _package(tmp_path)
    _stub_render(monkeypatch, caption_qa=PASSED_QA)
    # A caller's own file that merely looks like a failure record.
    foreign = package / "repurpose_manifest.json"
    foreign.write_text(json.dumps({"success": False, "gate_passed": False, "failed_gates": [{"gate": "caption_qa"}]}))

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(
            str(tmp_path / "source.mp4"), output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions)
        )

    assert refusal.value.code == "unsafe_path"
    assert json.loads(foreign.read_text(encoding="utf-8"))["failed_gates"] == [{"gate": "caption_qa"}]


def test_gate_vocabulary_names_every_caption_qa_verdict_and_detector() -> None:
    """The gate publishes only its own words, so the vocabularies must cover the advisory."""
    import re

    from kinocut.aivideo import subtitle_qa
    from kinocut.aivideo.subtitle_advisory import SubtitleAdvisoryStatus

    detectors = set(re.findall(r"_DETECTOR_PREFIX}:(\w+)", Path(subtitle_qa.__file__).read_text(encoding="utf-8")))
    assert detectors == set(engine_repurpose._CAPTION_QA_FINDINGS)
    assert {status.value for status in SubtitleAdvisoryStatus} == set(engine_repurpose._CAPTION_QA_STATUSES)


def test_the_refusal_publishes_only_the_gate_s_own_words_and_counts():
    hostile = "/home/alice/private clip.srt key=abc123"
    variant = {
        "platform": "tiktok",
        "captions": {
            "rendered": True,
            "srt_path": hostile,
            "qa": {"status": "failed", "passed": False, "findings": {hostile: 3, "safe_area": 1}, "cue_count": "7"},
        },
    }

    with pytest.raises(MCPVideoError) as refusal:
        engine_repurpose._assert_caption_qa(variant)

    published = json.dumps(refusal.value.to_dict())
    assert hostile not in published
    assert refusal.value.details == [
        {
            "gate": "caption_qa",
            "platform": "tiktok",
            "passed": False,
            "status": "failed",
            "reasons": ["safe_area", "unlisted"],
            "findings": {"safe_area": 1, "unlisted": 3},
            "cue_count": 7,
            "message": "caption QA failed with safe_area=1, unlisted=3 (7 cues)",
        }
    ]


def test_on_disk_failure_record_omits_paths_and_caller_values(tmp_path, monkeypatch):
    package, _sentinel, _captions = _package(tmp_path)
    source_path = tmp_path / "secret-client-footage" / "alice-private-clip.mp4"
    caller_srt = tmp_path / "caller-secret-dir" / "alice-subtitles.srt"
    caller_srt.parent.mkdir(parents=True, exist_ok=True)
    caller_srt.write_text("1\n00:00:00,100 --> 00:00:01,900\nPrivate caller cue text\n", encoding="utf-8")
    hostile_finding = "caller-controlled-finding-key/alice/secret"
    hostile_profile = "/etc/passwd/custom-profile"
    hostile_qa = {
        "status": "failed",
        "passed": False,
        "profile": hostile_profile,
        "cue_count": 3,
        "max_cps": 15.0,
        "overlap_count": 0,
        "safe_area_violations": 2,
        "findings": {hostile_finding: 1, "safe_area": 2},
        "caller_extra": "should-never-persist",
        "text": "Private caller cue text",
    }
    _stub_render(monkeypatch, caption_qa=hostile_qa)

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(str(source_path), output_dir=str(package), platforms=["tiktok"], captions_srt=str(caller_srt))

    assert refusal.value.code == "caption_qa_failed"
    raw_record = (package / "repurpose_manifest.json").read_text(encoding="utf-8")
    for leaked in (
        str(source_path),
        "secret-client-footage",
        "alice-private-clip.mp4",
        str(caller_srt),
        "caller-secret-dir",
        "alice-subtitles.srt",
        hostile_finding,
        hostile_profile,
        "should-never-persist",
        "Private caller cue text",
    ):
        assert leaked not in raw_record

    record = json.loads(raw_record)
    assert "path" not in record["source"]
    assert record["source"] == {"duration": 2.0, "resolution": "640x360", "aspect_ratio": "16:9"}
    assert record["failed_gates"][0]["gate"] == "caption_qa"
    assert record["failed_gates"][0]["reasons"] == ["safe_area", "unlisted"]
    assert record["failed_gates"][0]["findings"] == {"safe_area": 2, "unlisted": 1}
    assert record["failed_gates"][0]["cue_count"] == 3
    captions = record["variants"][0]["captions"]
    assert "srt_path" not in captions
    assert captions["qa"] == {
        "status": "failed",
        "passed": False,
        "cue_count": 3,
        "max_cps": 15.0,
        "overlap_count": 0,
        "safe_area_violations": 2,
        "findings": {"safe_area": 2, "unlisted": 1},
    }


def test_only_kinocut_s_own_failure_record_is_cleared(tmp_path):
    from kinocut.output_ledger import record_output

    failure = {"success": False, "gate_passed": False, "failed_gates": [{"gate": "caption_qa", "platform": "tiktok"}]}
    cases = {
        # path name: (payload, recorded in the output ledger, removed by the retry)
        "foreign_failure_record.json": (failure, False, False),  # looks like ours, but Kinocut never wrote it
        "own_success_manifest.json": ({"success": True, "source": {}, "variants": []}, True, False),
        "own_record_without_gates.json": ({"success": False, "gate_passed": False, "failed_gates": []}, True, False),
        "own_record_still_passing.json": (
            {"success": False, "gate_passed": True, "failed_gates": failure["failed_gates"]},
            True,
            False,
        ),
        "own_failure_record.json": (failure, True, True),
    }
    for name, (payload, recorded, removed) in cases.items():
        path = tmp_path / name
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        if recorded:
            record_output(str(path))

        engine_repurpose._clear_stale_failure_record(str(path))

        assert path.exists() is not removed, name


def test_a_symlink_to_kinocut_s_own_failure_record_is_left_alone(tmp_path):
    from kinocut.output_ledger import record_output

    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"success": False, "gate_passed": False, "failed_gates": [{"gate": "caption_qa"}]}))
    record_output(str(target))
    link = tmp_path / "repurpose_manifest.json"
    link.symlink_to(target)

    engine_repurpose._clear_stale_failure_record(str(link))

    assert link.is_symlink()
    assert target.is_file()


def test_a_successful_package_still_needs_overwrite_consent_to_rerender(tmp_path, monkeypatch):
    package, _sentinel, captions = _package(tmp_path)
    _stub_render(monkeypatch, caption_qa=PASSED_QA)
    source = str(tmp_path / "source.mp4")
    repurpose(source, output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions))
    before = (package / "repurpose_manifest.json").read_bytes()

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(source, output_dir=str(package), platforms=["tiktok"], captions_srt=str(captions))

    assert refusal.value.code == "output_exists"
    assert (package / "repurpose_manifest.json").read_bytes() == before


@pytest.fixture(scope="module")
def wide_clip(tmp_path_factory) -> str:
    """A 2 s 16:9 clip with tone audio: it passes the release gate at the default score."""
    path = tmp_path_factory.mktemp("caption-gate-source") / "wide.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=12:duration=2.0",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2.0",
            "-af",
            "volume=-14dB",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return str(path)


@needs_ffmpeg
def test_rendered_captions_outside_the_safe_area_refuse_the_package(tmp_path, monkeypatch, wide_clip):
    package = tmp_path / "package"
    discarded: list[str] = []
    discard = engine_repurpose._discard_failed_render

    def spy(produced, created_dirs, *, package_dir):
        discarded.extend(produced)
        return discard(produced, created_dirs, package_dir=package_dir)

    monkeypatch.setattr(engine_repurpose, "_discard_failed_render", spy)

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(
            wide_clip,
            output_dir=str(package),
            platforms=["tiktok"],
            captions_srt=str(OVERFLOW_CAPTIONS),
            include_release_checkpoint=True,
        )

    assert refusal.value.code == "caption_qa_failed"
    assert "safe_area" in str(refusal.value)
    assert not any(
        path.endswith(("01_resized.mp4", "02_normalized.mp4", "03_captioned.mp4", "04_overlaid.mp4"))
        for path in discarded
    )  # single-pass: no intermediate 01-04 video files, refused before encoding
    assert OVERFLOW_CAPTIONS.is_file()  # the caller's caption file is an input, never cleaned up
    assert [path.name for path in package.iterdir()] == ["repurpose_manifest.json"]
    record = _record(package)
    assert record["success"] is False
    assert record["gate_passed"] is False
    assert record["failed_gates"][0]["gate"] == "caption_qa"
    assert record["failed_gates"][0]["reasons"] == ["safe_area"]
    captions = record["variants"][0]["captions"]
    assert captions["rendered"] is True
    assert captions["qa"]["status"] == "failed"
    assert captions["qa"]["safe_area_violations"] == 1
    assert captions["qa"]["geometry"] == "rendered"  # the verdict was read from ink, not estimated
    assert captions["qa"]["safe_area_px"] == SAFE_BOX
    assert captions["qa"]["cue_ink_px"] == [None]  # the one cue has no layout that fits
    assert not {"output_path", "thumbnail", "storyboard", "release_checkpoint"} & record["variants"][0].keys()


@needs_ffmpeg
def test_ink_outside_the_safe_area_refuses_the_package_even_when_the_plan_fits(tmp_path, monkeypatch, wide_clip):
    """The gate trusts pixels, not the plan: a renderer that drifts from the layout is still caught.

    The plan for this short cue fits, but the style is forced to draw it as a strip 10 px above
    the bottom edge, which is how every caption rendered before the layout existed.
    """
    from kinocut import subtitle_layout

    package = tmp_path / "package"
    captions = tmp_path / "captions.srt"
    captions.write_text(COMPLIANT_CAPTIONS, encoding="utf-8")
    style = subtitle_layout.caption_style
    monkeypatch.setattr(
        subtitle_layout,
        "caption_style",
        lambda profile, font_size: subtitle_layout.CaptionStyle(
            font=style(profile, font_size).font,
            font_size=font_size,
            outline=2,
            shadow=1,
            margin_l=10,
            margin_r=10,
            margin_v=10,
        ),
    )

    with pytest.raises(MCPVideoError) as refusal:
        repurpose(
            wide_clip,
            output_dir=str(package),
            platforms=["tiktok"],
            captions_srt=str(captions),
            include_release_checkpoint=True,
        )

    assert refusal.value.code == "caption_qa_failed"
    assert "safe_area" in str(refusal.value)
    assert [path.name for path in package.iterdir()] == ["repurpose_manifest.json"]
    record = _record(package)
    assert record["failed_gates"][0]["reasons"] == ["safe_area"]
    ink = record["variants"][0]["captions"]["qa"]["cue_ink_px"][0]
    assert ink is not None and ink[1] + ink[3] > SAFE_BOX[3]  # measured ink ends below the safe edge


@needs_ffmpeg
def test_compliant_captions_pass_on_measured_ink_inside_the_safe_area(tmp_path, wide_clip):
    package = tmp_path / "package"
    captions = tmp_path / "captions.srt"
    captions.write_text(COMPLIANT_CAPTIONS, encoding="utf-8")

    result = repurpose(
        wide_clip,
        output_dir=str(package),
        platforms=["tiktok"],
        captions_srt=str(captions),
        include_release_checkpoint=True,
    )

    qa = result["variants"][0]["captions"]["qa"]
    assert qa["status"] == "passed" and qa["geometry"] == "rendered"
    assert len(qa["cue_ink_px"]) == qa["cue_count"] == 1
    x, y, width, height = qa["cue_ink_px"][0]
    assert SAFE_BOX[0] <= x and x + width <= SAFE_BOX[2] and SAFE_BOX[1] <= y and y + height <= SAFE_BOX[3]


@needs_ffmpeg
def test_compliant_captions_still_pass_the_gate(tmp_path, wide_clip):
    package = tmp_path / "package"
    captions = tmp_path / "captions.srt"
    captions.write_text(COMPLIANT_CAPTIONS, encoding="utf-8")

    result = repurpose(
        wide_clip,
        output_dir=str(package),
        platforms=["tiktok"],
        captions_srt=str(captions),
        include_release_checkpoint=True,
    )

    assert result["success"] is True
    tiktok = result["variants"][0]
    assert tiktok["captions"]["rendered"] is True
    assert tiktok["captions"]["qa"]["status"] == "passed"
    assert tiktok["release_checkpoint"]["quality"]["gate_passed"] is True
    assert Path(tiktok["output_path"]).is_file()
    record = _record(package)
    assert record["success"] is True
    assert "failed_gates" not in record


@needs_ffmpeg
def test_end_card_does_not_cover_last_caption_in_final_composite(tmp_path):
    """The final composite preserves the QA-measured ink of a last-frame multiline cue."""
    import numpy as np

    from kinocut.engine_subtitles import burn_subtitles

    source = tmp_path / "black_vertical.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=1080x1920:r=12:d=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    captions = tmp_path / "last_caption.srt"
    captions.write_text(
        "1\n00:00:00,100 --> 00:00:01,900\nFinal caption\nstill visible\n",
        encoding="utf-8",
    )
    captioned, qa = burn_subtitles(
        str(source),
        str(captions),
        output_path=str(tmp_path / "captioned.mp4"),
        check_captions=True,
        caption_profile="vertical",
    )
    assert qa["status"] == "passed", (qa.get("findings"), qa.get("cue_ink_px"), qa.get("geometry"))
    assert len(qa["cue_ink_px"]) == 1 and qa["cue_ink_px"][0] is not None
    x, y, width, height = qa["cue_ink_px"][0]

    variant = {
        "aspect_ratio": "9:16",
        "width": 1080,
        "height": 1920,
        "hyperframes_blocks": ["tiktok-follow"],
        "captions": {"qa": qa},
    }
    final_path = engine_repurpose._apply_variant_blocks(captioned.output_path, str(tmp_path), variant)
    assert variant["captions"]["qa"]["status"] == "passed"

    def frame(video: str) -> np.ndarray:
        raw = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                video,
                "-vf",
                "select=eq(n\\,18)",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-",
            ],
            check=True,
            capture_output=True,
            timeout=60,
        ).stdout
        assert len(raw) == 1080 * 1920
        return np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080)

    caption_stage = frame(captioned.output_path)
    final = frame(final_path)
    # Count final caption pixels in the QA box, excluding codec noise from the black background.
    crop = (slice(y, y + height), slice(x, x + width))
    stage_ink = caption_stage[crop] > 96
    final_ink = final[crop] > 96
    assert int(stage_ink.sum()) > 0
    assert int((stage_ink & final_ink).sum()) >= int(stage_ink.sum()) * 0.95
    assert variant["captions"]["qa"]["findings"].get("overlay_collision", 0) == 0


@needs_ffmpeg
def test_cli_repurpose_exits_nonzero_and_prints_the_failed_caption_gate(tmp_path, monkeypatch, capsys, wide_clip):
    from kinocut import ai_engine
    from kinocut.__main__ import main

    package = tmp_path / "package"

    def transcribe(_video, *, output_srt, model):
        Path(output_srt).write_text(OVERFLOW_CAPTIONS.read_text(encoding="utf-8"), encoding="utf-8")
        return {
            "transcript": "Welcome to the vertical video pipeline test.",
            "segments": [{"start": 0.1, "end": 1.9, "text": "Welcome to the vertical video pipeline test."}],
        }

    monkeypatch.setattr(ai_engine, "ai_transcribe", transcribe)
    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: True)
    monkeypatch.setattr(
        "sys.argv",
        ["kino", "--format", "json", "repurpose", wide_clip, "--platforms", "tiktok", "-o", str(package)],
    )
    code = 0
    try:
        main()
    except SystemExit as exit_signal:
        code = exit_signal.code

    assert code == 1
    stream = capsys.readouterr()
    assert stream.out.strip() == ""  # only the spinner's control output: nothing that looks like a package
    payload = json.loads(stream.err[stream.err.index("{") :])
    assert payload["success"] is False
    error = payload["error"]
    assert error["code"] == "caption_qa_failed"
    assert "caption_qa" in error["message"] and "safe_area" in error["message"]
    assert "corrected flags" not in error["message"]
    assert "released.; retry" not in error["message"]
    assert error["details"][0]["gate"] == "caption_qa"
    record = _record(package)
    assert record["failed_gates"][0]["reasons"] == ["safe_area"]
    # The transcribed captions were this run's own output: the record names no file that is gone.
    assert "srt_path" not in record["variants"][0]["captions"]
    assert not (package / "tiktok").exists()
