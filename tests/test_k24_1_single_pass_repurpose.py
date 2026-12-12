"""Seam 1 (K24-1) behavioral tests: single-pass repurpose, durable parity, shorts cache, encoder contract, guardian, and end cards."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut import ai_engine, engine_repurpose, engine_resize
from kinocut.contracts.adapter import validate_record
from kinocut.contracts.trusted_execution import MomentSelectionRecord
from kinocut.encoder_contract import (
    classify_ffmpeg_failure,
    clear_encoder_probe_cache,
    probe_encoder_available,
    resolve_encoder_with_fallback,
)
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _build_ffmpeg_cmd
from kinocut.product import shorts_render
from kinocut.product.models import CandidateMoment, canonical_dedup_key
from kinocut.product.shorts_plan import RenderRecord, ShortsPlan, save_shorts_plan
from kinocut.product.shorts_review import review_shorts_plan
from kinocut.projectstore import (
    append_record,
    append_revision,
    create_edit_project,
    open_project,
    persist_semantic_index,
    render_jobs,
    render_runner,
    resume_render_job,
)
from kinocut.projectstore.repurpose import durable_repurpose
from kinocut.publication import _staging as staged_writers
from kinocut.render_dag import DAGNode, DAGSource, RenderDAG
from kinocut.repurpose_end_card import _script as overlay_script
from kinocut.repurpose_end_card import measure_end_card_layout
from kinocut.semantic.index import build_semantic_index
from kinocut.semantic.models import AnalyzerProvenance, SemanticTimeline, SourceMedia, WordSpan
from kinocut.watching.metrics import run_metric_qc
from kinocut.workflow import render_workflow, validate_workflow_spec

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")


def _make_lavfi_clip(path: Path, *, duration: float = 3.0, width: int = 640, height: int = 360) -> str:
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
            f"testsrc2=size={width}x{height}:rate=12:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={duration}",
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


def _ffprobe_json(path: Path) -> dict:
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        timeout=30,
    )
    return json.loads(raw)


def _is_video_encode_cmd(cmd: list[str]) -> bool:
    if not cmd or not str(cmd[-1]).endswith(".mp4"):
        return False
    for index, token in enumerate(cmd[:-1]):
        if token in {"-c", "-c:v", "-vcodec"} and cmd[index + 1] == "copy":
            return False
    return "-vn" not in cmd


@needs_ffmpeg
def test_sync_repurpose_runs_single_encode_single_analysis_and_zero_intermediates(tmp_path, monkeypatch):
    source = Path(_make_lavfi_clip(tmp_path / "source.mp4", duration=2.5))
    out_dir = tmp_path / "package"

    transcribe_calls = 0

    def fake_transcribe(_video, *, output_srt, model, **_kwargs):
        nonlocal transcribe_calls
        transcribe_calls += 1
        Path(output_srt).write_text("1\n00:00:00,100 --> 00:00:02,000\nSingle pass test\n", encoding="utf-8")
        return {
            "transcript": "Single pass test",
            "segments": [{"start": 0.1, "end": 2.0, "text": "Single pass test"}],
        }

    probe_calls = 0
    real_probe = engine_repurpose.probe

    def count_probe(path):
        nonlocal probe_calls
        if Path(path) == source:
            probe_calls += 1
        return real_probe(path)

    thumb_calls = 0
    real_thumb = engine_repurpose.thumbnail

    def count_thumb(*args, **kwargs):
        nonlocal thumb_calls
        thumb_calls += 1
        return real_thumb(*args, **kwargs)

    board_calls = 0
    real_board = engine_repurpose.storyboard

    def count_board(*args, **kwargs):
        nonlocal board_calls
        board_calls += 1
        return real_board(*args, **kwargs)

    encodes: list[list[str]] = []
    real_stage = staged_writers.staged_ffmpeg_command

    def spy_stage(cmd, *args):
        if _is_video_encode_cmd(cmd):
            encodes.append(list(cmd))
        return real_stage(cmd, *args)

    monkeypatch.setattr(ai_engine, "ai_transcribe", fake_transcribe)
    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: True)
    monkeypatch.setattr(engine_repurpose, "probe", count_probe)
    monkeypatch.setattr(engine_repurpose, "thumbnail", count_thumb)
    monkeypatch.setattr(engine_repurpose, "storyboard", count_board)
    monkeypatch.setattr(staged_writers, "staged_ffmpeg_command", spy_stage)

    platforms = ["youtube", "tiktok", "instagram-post"]
    manifest = engine_repurpose.repurpose(
        str(source),
        output_dir=str(out_dir),
        platforms=platforms,
        include_release_checkpoint=True,
        min_score=0,
    )

    assert manifest["success"] is True
    assert transcribe_calls == 1
    assert probe_calls == 1
    assert len(encodes) == len(platforms)  # exact 1 video encode per variant
    assert thumb_calls == len(platforms)
    assert board_calls == len(platforms)

    for platform in platforms:
        pdir = out_dir / platform
        for intermediate in ("01_resized.mp4", "02_normalized.mp4", "03_captioned.mp4", "04_overlaid.mp4"):
            assert not (pdir / intermediate).exists()

    expected_dims = {"youtube": (1920, 1080), "tiktok": (1080, 1920), "instagram-post": (1080, 1080)}
    for variant in manifest["variants"]:
        assert variant["encoder_metadata"]["actual_encoder"] == "libx264"
        assert variant["encoder_metadata"]["fallback_reason"] is None
        info = _ffprobe_json(Path(variant["output_path"]))
        v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        a_stream = next(s for s in info["streams"] if s["codec_type"] == "audio")
        assert (v_stream["width"], v_stream["height"]) == expected_dims[variant["platform"]]
        assert a_stream["codec_name"] == "aac"


@needs_ffmpeg
def test_clip_mode_and_max_duration_enforced_in_repurpose(tmp_path, monkeypatch):
    source = Path(_make_lavfi_clip(tmp_path / "long_clip.mp4", duration=6.0))
    srt = tmp_path / "cues.srt"
    srt.write_text(
        "1\n00:00:00,200 --> 00:00:01,500\nIntro filler.\n\n"
        "2\n00:00:03,000 --> 00:00:05,200\nThis highlight explains it.\n",
        encoding="utf-8",
    )

    # Short clip <= effective_ceiling stays full verbatim
    pkg_auto_full = tmp_path / "pkg_full"
    res_full = engine_repurpose.repurpose(
        str(source),
        output_dir=str(pkg_auto_full),
        platforms=["tiktok"],
        include_release_checkpoint=False,
        clip_mode="auto",
        captions_srt=str(srt),
    )
    assert res_full["variants"][0]["source_range"] == {"start": 0.0, "end": 6.0}

    # target_duration < source_duration triggers highlight selection & max_duration clamp
    pkg_hl = tmp_path / "pkg_hl"
    monkeypatch.setitem(engine_repurpose.PLATFORM_PRESETS["tiktok"], "max_duration", 2.5)
    res_hl = engine_repurpose.repurpose(
        str(source),
        output_dir=str(pkg_hl),
        platforms=["tiktok"],
        include_release_checkpoint=False,
        clip_mode="auto",
        target_duration=4.0,  # preset max_duration=2.5 must still clamp ceiling!
        captions_srt=str(srt),
    )
    sr = res_hl["variants"][0]["source_range"]
    assert sr["end"] - sr["start"] <= 2.5 + 1e-6
    info = _ffprobe_json(Path(res_hl["variants"][0]["output_path"]))
    assert float(info["format"]["duration"]) <= 2.6


def test_untrusted_workflows_fail_closed_on_internal_repurpose_variant(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    src = ws / "clip.mp4"
    src.write_bytes(b"media")
    spec_path = ws / "spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "sources": {"src0": {"path": "clip.mp4"}},
                "steps": [
                    {
                        "id": "s1",
                        "op": "repurpose_variant",
                        "inputs": {"src": "@sources.src0"},
                        "params": {"platform": "tiktok"},
                        "output": "@outputs.out0",
                    }
                ],
                "outputs": {"out0": {"path": "out.mp4"}},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(MCPVideoError) as exc:
        validate_workflow_spec(str(spec_path))
    assert exc.value.code == "unsupported_workflow_op"

    with pytest.raises(MCPVideoError) as exec_exc:
        render_workflow(str(spec_path))
    assert exec_exc.value.code == "unsupported_workflow_op"

    with pytest.raises(MCPVideoError) as dag_exc:
        RenderDAG(
            sources={"src0": DAGSource(path="clip.mp4")},
            nodes=(
                DAGNode(
                    id="s1",
                    kind="repurpose_variant",
                    inputs={"src": "@sources.src0"},
                    output="@outputs.out0",
                ),
            ),
            outputs={"out0": {"path": "out.mp4"}},
        )
    assert dag_exc.value.code == "unsupported_workflow_op"


@needs_ffmpeg
def test_durable_repurpose_lazy_enqueue_lazy_selection_and_resume_cache(tmp_path, monkeypatch):
    source = Path(_make_lavfi_clip(tmp_path / "source.mp4", duration=4.0))
    project_dir = tmp_path / "project"
    project = open_project(project_dir)

    # Persist a reviewed MomentSelectionRecord selecting [1.5, 3.0]
    sel_proj = create_edit_project(project)
    sel_rev = append_revision(project, sel_proj.edit_project_id, operation_ids=())
    prov = AnalyzerProvenance(
        analyzer_id="whisper",
        analyzer_version="1.0",
        model_id="base",
        model_sha256="sha256:" + "0" * 64,
        determinism_scope="local_cpu",
    )
    src_hash = "sha256:" + hashlib.sha256(source.read_bytes()).hexdigest()
    src_media = SourceMedia.create(content_sha256=src_hash, duration_seconds=4.0)
    span_intro = WordSpan.create(
        source=src_media, start_seconds=0.0, end_seconds=1.0, text="intro", confidence=0.9, provenance=prov
    )
    span_picked = WordSpan.create(
        source=src_media, start_seconds=1.5, end_seconds=3.0, text="selected moment", confidence=0.95, provenance=prov
    )
    timeline = SemanticTimeline.create(source=src_media, words=(span_intro, span_picked))
    index = build_semantic_index(timeline)
    idx_rec = persist_semantic_index(project, sel_proj.edit_project_id, sel_rev.record_id, index)
    selection = append_record(
        project,
        validate_record(
            MomentSelectionRecord,
            {
                "project_id": project.project_id,
                "created_by": "human:review",
                "edit_project_id": sel_proj.edit_project_id,
                "revision_id": sel_rev.record_id,
                "index_digest": idx_rec.index_digest,
                "selected_span_ids": (span_picked.span_id,),
                "query_text": "selected moment",
            },
        ),
    )

    # Enqueue with start=False MUST NOT run FFmpeg, Whisper, or CAS index loads
    from kinocut.projectstore import semantic_indexes

    monkeypatch.setattr("kinocut.ffmpeg_helpers._run_ffmpeg", lambda *_a, **_k: pytest.fail("FFmpeg ran at enqueue"))
    monkeypatch.setattr(
        semantic_indexes, "load_semantic_index", lambda *_a, **_k: pytest.fail("CAS index read at enqueue")
    )
    monkeypatch.setattr(ai_engine, "ai_transcribe", lambda *_a, **_k: pytest.fail("Whisper ran at enqueue"))

    ack = durable_repurpose(
        str(source),
        str(project_dir),
        platforms=["youtube", "tiktok"],
        start=False,
        moment_selection_record_id=selection.record_id,
        include_release_checkpoint=False,
    )
    assert ack["project_dir"] == str(project_dir.resolve())
    assert len(ack["clips"]) == 2
    for clip in ack["clips"]:
        assert Path(clip["output_path"]).is_absolute()
        assert Path(clip["receipt_path"]).is_absolute()

    # Restore real functions for runner execution, spying on transcribe & simulating failure on variant 2
    monkeypatch.undo()
    transcribe_count = 0

    def spy_transcribe(_video, *, output_srt, model, **_kwargs):
        nonlocal transcribe_count
        transcribe_count += 1
        Path(output_srt).write_text("1\n00:00:01,600 --> 00:00:02,800\nSelected caption\n", encoding="utf-8")
        return {
            "transcript": "Selected caption",
            "segments": [{"start": 1.6, "end": 2.8, "text": "Selected caption"}],
        }

    monkeypatch.setattr(ai_engine, "ai_transcribe", spy_transcribe)
    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: True)

    real_render_variant = engine_repurpose.render_variant
    calls = {"n": 0}

    def fail_on_second(plan, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise MCPVideoError("transient runner interrupt", error_type="processing_error", code="runner_interrupted")
        return real_render_variant(plan, **kwargs)

    monkeypatch.setattr("kinocut.repurpose_compiled.render_variant", fail_on_second)
    render_jobs.mark_running(open_project(project_dir), ack["job_id"], 424242)
    assert render_runner.run_job(open_project(project_dir), ack["job_id"]) == "failed"

    # Resume and verify variant 0 is skipped and analysis_cache prevents a 2nd transcribe
    monkeypatch.setattr("kinocut.repurpose_compiled.render_variant", real_render_variant)
    reopened = open_project(project_dir)
    resume_render_job(reopened, ack["job_id"])
    render_jobs.mark_running(reopened, ack["job_id"], 424243)
    assert render_runner.run_job(reopened, ack["job_id"]) == "succeeded"

    assert transcribe_count == 1
    receipt = json.loads(render_jobs.job_receipt_path(reopened, ack["job_id"]).read_text(encoding="utf-8"))
    assert receipt["feature_flags"]["resume_used"] is True
    assert receipt["steps"][0].get("skipped") is True
    assert receipt["steps"][1]["status"] == "completed"

    # Both outputs were trimmed strictly to the lazily-resolved [1.5, 3.0] span (~1.5s)
    for clip in ack["clips"]:
        info = _ffprobe_json(Path(clip["output_path"]))
        assert float(info["format"]["duration"]) == pytest.approx(1.5, abs=0.2)


@needs_ffmpeg
def test_shorts_render_single_pass_burns_captions_and_bumps_cache_digest(tmp_path, monkeypatch, overwrite_consent):
    source = Path(_make_lavfi_clip(tmp_path / "source.mp4", duration=2.5))
    excerpt = "Burned caption test."
    candidate = CandidateMoment(
        candidate_id="cand_01",
        start=0.2,
        end=2.2,
        transcript_excerpt=excerpt,
        suggested_title="Burned caption test.",
        suggested_hook="Burned caption test.",
        rationale="Complete thought.",
        confidence=0.9,
        dedup_key=canonical_dedup_key(start=0.2, end=2.2, excerpt=excerpt, sensitivity="none"),
    )
    plan_dir = tmp_path / "plans"
    src_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    plan = ShortsPlan.model_validate(
        {
            "job_id": "shorts_0123456789abcdef",
            "project_dir": str(tmp_path),
            "output_dir": str(plan_dir),
            "intake": {
                "source_path": str(source),
                "source_sha256": src_sha,
                "duration": 2.5,
                "width": 640,
                "height": 360,
                "audio_available": True,
            },
            "platforms": ("youtube-shorts",),
            "config": {"render": {"audio": {"lufs": -14.0, "fade_seconds": 0.05}}},
            "transcript": ({"segment_id": "seg_01", "start": 0.2, "end": 2.2, "text": excerpt},),
            "proposals": (candidate.model_dump(mode="json"),),
        }
    )
    # Seed a stale render-v6 record to ensure render-v7 rejects it
    v6_material = (
        f"render-v6:{src_sha}:{shorts_render._candidate_digest(candidate)}:youtube-shorts:0.2:2.2:"
        f"-1.5:{json.dumps(plan.config, sort_keys=True, separators=(',', ':'), default=str)}"
    )
    stale_out = plan_dir / "cand_01" / "youtube-shorts" / "vertical.mp4"
    stale_out.parent.mkdir(parents=True, exist_ok=True)
    stale_out.write_bytes(b"stale-v6")
    stale_rec = RenderRecord(
        candidate_id="cand_01",
        platform="youtube-shorts",
        output_path=str(stale_out),
        render_digest=hashlib.sha256(v6_material.encode()).hexdigest()[:16],
        output_sha256=hashlib.sha256(b"stale-v6").hexdigest(),
        editable_subtitles=str(stale_out.with_name("captions.srt")),
        thumbnail_path=str(stale_out.with_name("thumbnail.jpg")),
    )
    save_shorts_plan(plan.model_copy(update={"renders": (stale_rec,)}))
    review_shorts_plan(str(plan_dir), candidate_id="cand_01", decision="approve")

    encodes: list[list[str]] = []
    real_stage = staged_writers.staged_ffmpeg_command

    def spy_stage(cmd, *args):
        if _is_video_encode_cmd(cmd):
            encodes.append(list(cmd))
        return real_stage(cmd, *args)

    monkeypatch.setattr(staged_writers, "staged_ffmpeg_command", spy_stage)
    result = shorts_render.render_approved_candidate(str(plan_dir), candidate_id="cand_01")

    assert result["status"] == "rendered"
    assert len(encodes) == 1
    assert "subtitles=" in encodes[0][encodes[0].index("-vf") + 1]
    assert result["renders"][0]["cache_hit"] is False
    assert result["renders"][0]["render_digest"] != stale_rec.render_digest
    pdir = stale_out.parent
    for intermediate in ("trimmed.mp4", "vertical-raw.mp4", "vertical-faded.mp4"):
        assert not (pdir / intermediate).exists()

    # Second run is a clean cache hit
    again = shorts_render.render_approved_candidate(str(plan_dir), candidate_id="cand_01")
    assert again["renders"][0]["cache_hit"] is True
    assert len(encodes) == 1


@needs_ffmpeg
def test_encoder_contract_smoke_probe_cache_safety_precedence_and_cmd_wiring(monkeypatch):
    clear_encoder_probe_cache()
    assert probe_encoder_available("libx264") is True
    # h264_nvenc is advertised on many builds without CUDA runtime; smoke probe rejects it honestly
    assert probe_encoder_available("h264_nvenc") is False

    # Transient probe errors must NOT poison cache
    clear_encoder_probe_cache()
    calls = {"n": 0}
    from kinocut import encoder_contract

    real_run_bounded = encoder_contract.run_bounded

    def flaky_run_bounded(cmd, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("transient EAGAIN")
        return real_run_bounded(cmd, **kwargs)

    monkeypatch.setattr(encoder_contract, "run_bounded", flaky_run_bounded)
    assert probe_encoder_available("libx264") is False  # transient miss
    assert probe_encoder_available("libx264") is True  # recovers cleanly without poisoned cache!

    # Regex precedence: invalid_media & specific filtergraph win over generic invalid argument / encoder init
    assert classify_ffmpeg_failure("moov atom not found\nInvalid argument") == "invalid_media"
    assert classify_ffmpeg_failure("Error initializing complex filters: Invalid argument") == "invalid_filtergraph"
    assert classify_ffmpeg_failure("Cannot load libcuda.so.1\nInvalid argument") == "encoder_unavailable"

    # Verify fallback encoder is checked on error_stderr fallback path
    with pytest.raises(MCPVideoError) as no_fb:
        resolve_encoder_with_fallback(
            "h264_nvenc",
            fallback_encoder="libx264",
            probe_fn=lambda _name: False,
            error_stderr="Cannot load libcuda.so.1",
        )
    assert no_fb.value.code == "encoder_unavailable"

    # _build_ffmpeg_cmd wires encoder_contract and populates requested/actual/fallback telemetry
    enc_meta: dict[str, str | None] = {}
    cmd = _build_ffmpeg_cmd("in.mp4", output_path="out.mp4", video_codec="h264_nvenc", encoder_out=enc_meta)
    assert cmd[cmd.index("-c:v") + 1] == "libx264"
    assert enc_meta == {
        "requested_encoder": "h264_nvenc",
        "actual_encoder": "libx264",
        "fallback_reason": "requested_encoder_unavailable",
    }


@needs_ffmpeg
def test_process_guardian_used_in_resize_and_watching_metrics(tmp_path):
    resize_src = Path(engine_resize.__file__).read_text(encoding="utf-8")
    from kinocut.watching import metrics as watching_metrics

    metrics_src = Path(watching_metrics.__file__).read_text(encoding="utf-8")
    assert "subprocess.run" not in resize_src
    assert "subprocess.run" not in metrics_src

    source = _make_lavfi_clip(tmp_path / "source.mp4", duration=3.5)
    out = tmp_path / "reframed.mp4"
    res = engine_resize.resize(source, aspect_ratio="9:16", fit_mode="reframe", output_path=str(out))
    assert Path(res.output_path).is_file()
    assert res.encoder_metadata is not None and res.encoder_metadata["actual_encoder"] == "libx264"

    findings = run_metric_qc(source)
    lufs = next(f for f in findings if f.check_id == "audio.lufs")
    assert lufs.evidence is not None and isinstance(lufs.evidence.get("integrated_lufs"), float)


@needs_ffmpeg
def test_end_card_temporal_filtering_and_youtube_non_stacking():
    # YouTube preset has two overlays: verify disjoint non-overlapping Dialogue intervals
    script = overlay_script(
        ["yt-lower-third", "logo-outro"],
        {"yt-lower-third": "Subscribe for more", "logo-outro": "Thanks for watching"},
        width=1920,
        height=1080,
        duration=10.0,
        margin_v=151,
    )
    dialogues = [line for line in script.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) == 2
    times = [(d.split(",")[1], d.split(",")[2]) for d in dialogues]
    assert times[0][1] == times[1][0] and times[0][0] != times[1][0]

    # Mid-video caption at [0.5, 2.0] on a 10s video (end card at [7.5, 10.0]) must NOT collide!
    bottom_box = [[200, 1600, 680, 120]]
    _margin, covered_mid = measure_end_card_layout(
        ["tiktok-follow"],
        {"tiktok-follow": "Follow for more"},
        width=1080,
        height=1920,
        duration=10.0,
        caption_ink=bottom_box,
        profile="vertical",
        caption_times=[(0.5, 2.0)],
    )
    assert covered_mid == 0

    # Overlapping caption at [8.0, 9.5] IS evaluated and lifted/checked
    margin_overlap, _ = measure_end_card_layout(
        ["tiktok-follow"],
        {"tiktok-follow": "Follow for more"},
        width=1080,
        height=1920,
        duration=10.0,
        caption_ink=bottom_box,
        profile="vertical",
        caption_times=[(8.0, 9.5)],
    )
    assert margin_overlap > 1080 * 0.14  # lifted above bottom_box in 1920-tall frame


@needs_ffmpeg
def test_repurpose_compiled_variants_emit_distinct_animated_ass_and_word_alignment(tmp_path, monkeypatch):
    from kinocut.repurpose_compiled import analyze_source, compile_variant

    source = Path(_make_lavfi_clip(tmp_path / "talk.mp4", duration=3.0))

    def fake_transcribe(_video, *, output_srt, model, **_kwargs):
        Path(output_srt).write_text("1\n00:00:00,200 --> 00:00:02,200\nHello world\n", encoding="utf-8")
        return {
            "transcript": "Hello world",
            "segments": [
                {
                    "start": 0.2,
                    "end": 2.2,
                    "text": "Hello world",
                    "words": [
                        {"word": "Hello", "start": 0.2, "end": 1.1, "probability": 0.99},
                        {"word": "world", "start": 1.1, "end": 2.2, "probability": 0.98},
                    ],
                }
            ],
        }

    monkeypatch.setattr(ai_engine, "ai_transcribe", fake_transcribe)
    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: True)

    manifest = engine_repurpose.repurpose(
        str(source),
        output_dir=str(tmp_path / "pkg_words"),
        platforms=["tiktok", "instagram-reel"],
        include_release_checkpoint=False,
    )
    assert manifest["success"] is True
    by_plat = {v["platform"]: v for v in manifest["variants"]}
    assert by_plat["tiktok"]["captions"]["style_requested"] == "captions-bounce"
    assert by_plat["tiktok"]["captions"]["style_applied"] == "captions-bounce"
    assert by_plat["tiktok"]["captions"]["word_alignment"] == "measured"
    assert "degraded_from" not in by_plat["tiktok"]["captions"]

    assert by_plat["instagram-reel"]["captions"]["style_requested"] == "captions-karaoke"
    assert by_plat["instagram-reel"]["captions"]["style_applied"] == "captions-karaoke"
    assert by_plat["instagram-reel"]["captions"]["word_alignment"] == "measured"

    analysis = analyze_source(str(source), need_transcript=True, probe_fn=engine_repurpose.probe)
    bounce_plan = compile_variant(
        analysis,
        platform="tiktok",
        preset=engine_repurpose.PLATFORM_PRESETS["tiktok"],
        output_path=str(tmp_path / "b.mp4"),
        captions_enabled=True,
    )
    karaoke_plan = compile_variant(
        analysis,
        platform="instagram-reel",
        preset=engine_repurpose.PLATFORM_PRESETS["instagram-reel"],
        output_path=str(tmp_path / "k.mp4"),
        captions_enabled=True,
    )
    assert bounce_plan.caption_ass_content is not None and "\\fscx122\\fscy122" in bounce_plan.caption_ass_content
    assert karaoke_plan.caption_ass_content is not None and "\\kf" in karaoke_plan.caption_ass_content
    assert bounce_plan.caption_ass_content != karaoke_plan.caption_ass_content

    # Without word timings, word-timed styles degrade cleanly and _refused_variant preserves closed-vocab metadata.
    srt = tmp_path / "no_words.srt"
    srt.write_text("1\n00:00:00,200 --> 00:00:02,000\nHello world\n", encoding="utf-8")
    no_words_analysis = analyze_source(str(source), need_transcript=False, probe_fn=engine_repurpose.probe)
    degraded_plan = compile_variant(
        no_words_analysis,
        platform="tiktok",
        preset=engine_repurpose.PLATFORM_PRESETS["tiktok"],
        output_path=str(tmp_path / "d.mp4"),
        captions_srt=str(srt),
        captions_enabled=True,
    )
    assert degraded_plan.caption_style_requested == "captions-bounce"
    assert degraded_plan.caption_style_applied == "captions-minimal"
    assert degraded_plan.caption_word_alignment == "unavailable"
    assert degraded_plan.caption_degraded_from == "captions-bounce"

    refused_entry = engine_repurpose._refused_variant(
        {
            "platform": "tiktok",
            "captions": {
                "block": "captions-bounce",
                "rendered": True,
                "layout": "safe-area",
                "style_requested": "captions-bounce",
                "style_applied": "captions-minimal",
                "word_alignment": "unavailable",
                "degraded_from": "captions-bounce",
                "srt_path": "/secret/path/captions.srt",
            },
        },
        [],
    )
    assert refused_entry["captions"]["style_requested"] == "captions-bounce"
    assert refused_entry["captions"]["style_applied"] == "captions-minimal"
    assert refused_entry["captions"]["word_alignment"] == "unavailable"
    assert refused_entry["captions"]["degraded_from"] == "captions-bounce"
    assert "srt_path" not in refused_entry["captions"]


@needs_ffmpeg
def test_repurpose_fit_mode_reframe_tracks_moving_subject_and_reraises_guardian(tmp_path, monkeypatch):
    from kinocut.repurpose_compiled import analyze_source, compile_variant

    src = tmp_path / "moving_subject.mp4"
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
            "color=c=black:s=640x360:r=10:d=3",
            "-f",
            "lavfi",
            "-i",
            "color=c=white:s=80x220:r=10:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=3",
            "-filter_complex",
            "[0:v][1:v]overlay=x='40+460*(t/3)':y=70:shortest=1[v]",
            "-map",
            "[v]",
            "-map",
            "2:a",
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
            str(src),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )

    analysis = analyze_source(str(src), need_reframe_focus=True, probe_fn=engine_repurpose.probe)
    assert analysis.reframe_analysis is not None
    compiled = compile_variant(
        analysis,
        platform="tiktok",
        preset=engine_repurpose.PLATFORM_PRESETS["tiktok"],
        output_path=str(tmp_path / "reframed.mp4"),
        fit_mode="reframe",
        captions_enabled=False,
    )
    assert "if(lt(t," in compiled.spatial.video_filter

    pkg = engine_repurpose.repurpose(
        str(src),
        output_dir=str(tmp_path / "pkg_reframe"),
        platforms=["tiktok"],
        fit_mode="reframe",
        include_release_checkpoint=False,
    )
    out_video = pkg["variants"][0]["output_path"]
    assert Path(out_video).is_file()

    def _mean_bright_x(ts: float) -> float:
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                f"{ts:.2f}",
                "-i",
                out_video,
                "-frames:v",
                "1",
                "-vf",
                "scale=180:320",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "pipe:1",
            ],
            timeout=30,
        )
        xs = [x for y in range(320) for x in range(180) if raw[y * 180 + x] > 180]
        assert len(xs) > 50, f"expected moving subject inside reframed crop at t={ts}"
        return sum(xs) / len(xs)

    assert 10 <= _mean_bright_x(0.4) <= 170
    assert 10 <= _mean_bright_x(2.5) <= 170

    # Non-guardian tracking failure falls back cleanly to static center; guardian errors re-raise.
    from kinocut.visual_intelligence import analysis as vi_analysis

    def fail_non_guardian(*_args, **_kwargs):
        raise MCPVideoError("no frames", error_type="processing_error", code="no_video_frames")

    monkeypatch.setattr(vi_analysis, "analyze_local_subjects", fail_non_guardian)
    fallback_vf = engine_resize.reframe_framing_filter(
        str(src),
        engine_repurpose.probe(str(src)),
        1080,
        1920,
    )
    assert "crop=" in fallback_vf and "if(lt(t," not in fallback_vf

    def fail_guardian(*_args, **_kwargs):
        raise MCPVideoError("guardian lost", error_type="processing_error", code="process_ownership_unavailable")

    monkeypatch.setattr(vi_analysis, "analyze_local_subjects", fail_guardian)
    with pytest.raises(MCPVideoError) as exc:
        engine_resize.reframe_framing_filter(str(src), engine_repurpose.probe(str(src)), 1080, 1920)
    assert exc.value.code == "process_ownership_unavailable"


@needs_ffmpeg
def test_resolve_clip_window_delegates_to_select_clip_window_with_audio_signals(tmp_path):
    from kinocut.repurpose_compiled import resolve_clip_window

    clip = tmp_path / "peak_audio.mp4"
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
            "color=c=black:s=320x180:r=10:d=8",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=8",
            "-af",
            "volume='if(lt(t,4.5),0.01,0.7)':eval=frame",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(clip),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    sr = resolve_clip_window(
        8.0,
        clip_mode="highlight",
        target_duration=2.5,
        transcript_segments=(),
        source_path=str(clip),
        has_audio=True,
    )
    assert sr.start > 2.0
    assert sr.duration <= 2.5 + 1e-6


def test_repurpose_forwards_clip_mode_target_duration_fit_mode_and_legacy_captions(tmp_path, monkeypatch):
    from kinocut.cli.parser import build_parser
    from kinocut.client import Client
    from kinocut.server_tools_repurpose import video_repurpose

    src = tmp_path / "in.mp4"
    src.write_bytes(b"media")

    # 1. MCP video_repurpose -> durable_repurpose
    res = video_repurpose(
        str(src),
        output_dir=str(tmp_path / "proj"),
        platforms=["tiktok"],
        start_job=False,
        fit_mode="reframe",
        clip_mode="highlight",
        target_duration=22.5,
        legacy_captions=True,
    )
    assert res["success"] is True
    spec = json.loads((tmp_path / "proj" / "repurpose_spec.json").read_text(encoding="utf-8"))
    step_params = spec["steps"][0]["params"]
    assert step_params["fit_mode"] == "reframe"
    assert step_params["clip_mode"] == "highlight"
    assert step_params["target_duration"] == 22.5
    assert step_params["legacy_captions"] is True

    # 2. Client.repurpose -> engine_repurpose.repurpose
    captured: dict = {}

    def fake_repurpose(*args, **kwargs):
        captured.update(kwargs)
        return {"success": True}

    monkeypatch.setattr(engine_repurpose, "repurpose", fake_repurpose)
    Client().repurpose(
        str(src),
        platforms=["tiktok"],
        fit_mode="reframe",
        clip_mode="highlight",
        target_duration=18.0,
        legacy_captions=True,
    )
    assert captured["fit_mode"] == "reframe"
    assert captured["clip_mode"] == "highlight"
    assert captured["target_duration"] == 18.0
    assert captured["legacy_captions"] is True

    # 3. CLI parser accepts --clip-mode and --target-duration
    ns = build_parser().parse_args(
        [
            "repurpose",
            str(src),
            "--fit-mode",
            "reframe",
            "--clip-mode",
            "highlight",
            "--target-duration",
            "15",
            "--legacy-captions",
        ]
    )
    assert ns.fit_mode == "reframe"
    assert ns.clip_mode == "highlight"
    assert ns.target_duration == 15.0
    assert ns.legacy_captions is True
