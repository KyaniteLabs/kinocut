"""Seam 3 behavioral TDD tests for K24-3:
- Closed video_qc_ops + preserved profile:ai + tool_discovery executable routing
- video_convert fps + audio_disposition (preserve | mute | remove)
- 5-platform ShortsPlan + shorts_plan_create (MCP / CLI / Client)
- doctor --for <workload> capability & encoder smoke probing
- Drop 800-LOC gate in repo-readiness-audit.py
- Zero-shoot manifest schema + fail-closed offline fetch_benchmark_corpus.py
- Blinded A/B review_ui cryptographic concealment + paired vote export
"""

from __future__ import annotations

import asyncio
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from kinocut.errors import MCPVideoError

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Closed video_qc_ops, profile:ai, & tool_discovery
# ---------------------------------------------------------------------------


def test_qc_tools_live_in_closed_video_qc_ops_and_keep_profile_ai():
    from kinocut.server import mcp
    from kinocut.tool_families import FAMILY_OF_OPERATION, FAMILY_OPEN_WORLD, FAMILY_OPERATIONS
    from kinocut.tool_registry import TOOL_MODULE_BY_NAME, TOOL_REGISTRY, configure_tool_surface

    qc_tools = ("video_quality_check", "video_release_checkpoint", "video_design_quality_check")
    try:
        for name in qc_tools:
            assert TOOL_MODULE_BY_NAME[name] == "server_tools_qc"
            assert FAMILY_OF_OPERATION[name] == "video_qc_ops"
            assert name in FAMILY_OPERATIONS["video_qc_ops"]
            assert name not in FAMILY_OPERATIONS["video_ai_ops"]
            assert "ai" in TOOL_REGISTRY[name]

        assert FAMILY_OPEN_WORLD["video_qc_ops"] is False
        assert TOOL_MODULE_BY_NAME["video_fix_design_issues"] == "server_tools_ai"
        assert FAMILY_OF_OPERATION["video_fix_design_issues"] == "video_ai_ops"

        configure_tool_surface("profile:ai")
        ai_surface = {tool.name for tool in asyncio.run(mcp.list_tools())}
        for name in qc_tools:
            assert name in ai_surface
        assert "video_fix_design_issues" in ai_surface

        configure_tool_surface("")
        default_surface = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
        assert default_surface["video_qc_ops"].annotations is not None
        assert default_surface["video_qc_ops"].annotations.openWorldHint is False
    finally:
        configure_tool_surface("all")


def test_tool_discovery_avoids_planning_traps_for_file_edits():
    from kinocut.server import search_tools

    cases = [
        ("remove filler words", ("video_direct", "video_ai_remove_silence")),
        ("remove filler words from clip.mp4", ("video_direct", "video_ai_remove_silence")),
        ("keep face in frame", ("video_repurpose", "video_resize")),
        ("keep face in frame on clip.mp4", ("video_repurpose", "video_resize")),
        ("remove audio", ("video_convert",)),
        ("strip audio", ("video_convert",)),
        ("convert to 30 fps", ("video_convert",)),
        ("change frame rate", ("video_convert",)),
    ]
    for query, expected_top in cases:
        res = search_tools(query)
        assert res["success"] is True, query
        assert res["tools"], query
        assert res["tools"][0]["name"] in expected_top, (query, res["tools"][:3])


# ---------------------------------------------------------------------------
# 2. video_convert fps + audio_disposition
# ---------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
def test_video_convert_fps_and_audio_disposition_real_media(sample_video, tmp_path):
    from kinocut.engine_probe import probe
    from kinocut.server_tools_basic import video_convert

    # 1) Change frame rate to 15 fps and preserve audio
    out_fps = str(tmp_path / "fps15.mp4")
    res_fps = asyncio.run(video_convert(sample_video, format="mp4", fps=15.0, output_path=out_fps))
    assert res_fps["success"] is True, res_fps
    info_fps = probe(out_fps)
    assert info_fps.fps == pytest.approx(15.0, abs=0.5)
    assert info_fps.audio_stream_count > 0

    # 2) Remove audio stream completely
    out_removed = str(tmp_path / "no_audio.mp4")
    res_rm = asyncio.run(video_convert(sample_video, format="mp4", audio_disposition="remove", output_path=out_removed))
    assert res_rm["success"] is True, res_rm
    info_rm = probe(out_removed)
    assert info_rm.audio_stream_count == 0

    # 3) Mute audio while retaining the audio stream
    out_muted = str(tmp_path / "muted.mp4")
    res_mute = asyncio.run(video_convert(sample_video, format="mp4", audio_disposition="mute", output_path=out_muted))
    assert res_mute["success"] is True, res_mute
    info_mute = probe(out_muted)
    assert info_mute.audio_stream_count > 0

    vol = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", out_muted, "-af", "volumedetect", "-f", "null", os.devnull],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "max_volume: -inf dB" in vol.stderr or "max_volume: -91." in vol.stderr

    # 4) Mute on silent source synthesizes a silent audio stream
    out_mute_from_silent = str(tmp_path / "muted_from_silent.mp4")
    res_mute2 = asyncio.run(
        video_convert(out_removed, format="mp4", audio_disposition="mute", output_path=out_mute_from_silent)
    )
    assert res_mute2["success"] is True, res_mute2
    assert probe(out_mute_from_silent).audio_stream_count > 0


def test_video_convert_rejects_invalid_fps_and_audio_disposition(sample_video):
    from kinocut.server_tools_basic import video_convert

    for bad_fps in (0, -24, True, float("inf"), 500):
        res = asyncio.run(video_convert(sample_video, format="mp4", fps=bad_fps))  # type: ignore[arg-type]
        assert res["success"] is False, bad_fps
        assert res["error"]["type"] == "validation_error"

    res_disp = asyncio.run(
        video_convert(sample_video, format="mp4", audio_disposition="drop")  # type: ignore[arg-type]
    )
    assert res_disp["success"] is False
    assert res_disp["error"]["type"] == "validation_error"


# ---------------------------------------------------------------------------
# 3. 5-Platform ShortsPlan & public shorts_plan_create
# ---------------------------------------------------------------------------


def test_shorts_plan_supports_all_five_platforms(tmp_path):
    from kinocut.product.models import TranscriptSegment
    from kinocut.product.shorts_plan import (
        IntakeReport,
        RenderRecord,
        ShortsPlan,
        load_shorts_plan,
        propose_shorts_plan,
    )

    all_five = ("youtube", "youtube-shorts", "tiktok", "instagram-reel", "instagram-post")
    intake = IntakeReport(
        source_path=str(tmp_path / "source.mp4"),
        source_sha256="a" * 64,
        duration=45.0,
        width=1920,
        height=1080,
        audio_available=True,
    )
    segs = (
        TranscriptSegment(segment_id="s1", start=0.0, end=20.0, text="Opening hook with clear insight."),
        TranscriptSegment(segment_id="s2", start=20.0, end=42.0, text="Second complete thought for vertical."),
    )
    plan = propose_shorts_plan(
        job_id="shorts_0123456789abcdef",
        project_dir=str(tmp_path),
        output_dir=str(tmp_path / "plans"),
        intake=intake,
        platforms=all_five,
        transcript=segs,
    )
    assert plan.platforms == all_five
    loaded = load_shorts_plan(str(tmp_path / "plans"))
    assert loaded.platforms == all_five

    record = RenderRecord(
        candidate_id=plan.proposals[0].candidate_id,
        platform="tiktok",
        output_path=str(tmp_path / "tiktok.mp4"),
        render_digest="0" * 16,
        editable_subtitles=str(tmp_path / "captions.srt"),
        thumbnail_path=str(tmp_path / "thumb.jpg"),
    )
    updated = ShortsPlan.model_validate({**plan.model_dump(mode="json"), "renders": [record.model_dump(mode="json")]})
    assert updated.renders[0].platform == "tiktok"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
def test_shorts_plan_create_across_mcp_client_and_cli(sample_video, tmp_path):
    from kinocut.client import Client
    from kinocut.product.shorts_plan import load_shorts_plan
    from kinocut.server_tools_shorts import shorts_plan_create, shorts_plan_show

    # MCP tool
    mcp_dir = tmp_path / "mcp_plans"
    res = shorts_plan_create(
        sample_video,
        output_dir=str(mcp_dir),
        platforms=["tiktok", "youtube-shorts"],
    )
    assert res["success"] is True, res
    assert res["platforms"] == ["tiktok", "youtube-shorts"]
    assert Path(res["plan_path"]).is_file()
    shown = shorts_plan_show(res["plan_path"])
    assert shown["success"] is True
    assert shown["platforms"] == ["tiktok", "youtube-shorts"]

    # Python Client
    client_dir = tmp_path / "client_plans"
    client_res = Client().shorts_plan_create(
        sample_video,
        output_dir=str(client_dir),
        platforms=["youtube", "instagram-post"],
    )
    assert client_res["platforms"] == ["youtube", "instagram-post"]
    assert load_shorts_plan(str(client_dir)).platforms == ("youtube", "instagram-post")

    # CLI
    cli_dir = tmp_path / "cli_plans"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "kinocut",
            "--format",
            "json",
            "shorts-plan-create",
            sample_video,
            "--output-dir",
            str(cli_dir),
            "--platforms",
            "tiktok",
            "instagram-reel",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    cli_payload = json.loads(proc.stdout)
    assert cli_payload["platforms"] == ["tiktok", "instagram-reel"]


# ---------------------------------------------------------------------------
# 4. doctor --for <workload>
# ---------------------------------------------------------------------------


def test_doctor_for_workloads_and_plan(tmp_path):
    from kinocut.doctor import run_workload_diagnostics
    from kinocut.host_probes import HostProbes
    from kinocut.server_tools_doctor import video_doctor

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None

    def fake_version(cmd: list[str]) -> str | None:
        return f"{cmd[0]} version 7.1.1"

    probes = HostProbes(
        which=fake_which,
        version_runner=fake_version,
        find_spec=lambda name: object() if name in {"mcp", "pydantic", "rich", "kinocut"} else None,
        package_version=lambda name: "2.4.0",
        environ={"KINOCUT_OFFLINE": "1"},
        home=lambda: tmp_path,
        cwd=lambda: tmp_path,
    )

    hw_report = run_workload_diagnostics(
        "hardware-export",
        probes=probes,
        encoder_probe_fn=lambda enc: enc in {"libx264", "h264_nvenc"},
        advertised_encoders={"libx264", "h264_nvenc", "h264_vaapi"},
        filter_probe_fn=lambda: {"loudnorm", "subtitles", "ass"},
    )
    assert hw_report["success"] is True
    assert hw_report["workload"] == "hardware-export"
    assert hw_report["ready"] is True
    assert "h264_nvenc" in hw_report["encoders"]["hardware_usable"]
    assert "h264_vaapi" in hw_report["encoders"]["unavailable"]

    # offline-transcription fails required check when whisper & cached model are missing
    off_report = run_workload_diagnostics(
        "offline-transcription",
        probes=probes,
        filter_probe_fn=lambda: {"loudnorm", "subtitles"},
    )
    assert off_report["ready"] is False
    assert "openai-whisper" in off_report["missing_required"]

    # plan inspection
    plan_file = tmp_path / "edit_plan.json"
    plan_file.write_text(json.dumps({"steps": [{"op": "burn_captions"}, {"op": "repurpose"}]}), encoding="utf-8")
    plan_report = run_workload_diagnostics(
        "plan",
        plan_path=str(plan_file),
        probes=probes,
        encoder_probe_fn=lambda enc: enc == "libx264",
        advertised_encoders={"libx264"},
        filter_probe_fn=lambda: {"loudnorm", "subtitles"},
    )
    assert plan_report["workload"] == "plan"
    assert plan_report["ready"] is True

    # MCP video_doctor(workload=...) strips machine paths
    mcp_doc = video_doctor(workload="repurpose")
    assert mcp_doc["success"] is True
    assert mcp_doc["workload"] == "repurpose"
    assert "required" in mcp_doc and "optional_enhancements" in mcp_doc


def test_cli_doctor_for_hardware_export_json():
    proc = subprocess.run(
        [sys.executable, "-m", "kinocut", "doctor", "--for", "hardware-export", "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["workload"] == "hardware-export"
    assert "encoders" in payload


# ---------------------------------------------------------------------------
# 5. Drop 800-LOC gate in repo-readiness-audit.py
# ---------------------------------------------------------------------------


def test_repo_readiness_audit_drops_800_loc_gate():
    audit_text = (ROOT / "scripts" / "repo-readiness-audit.py").read_text(encoding="utf-8")
    assert "exceed 800 lines" not in audit_text
    assert "> 800" not in audit_text

    proc = subprocess.run(
        [sys.executable, "scripts/repo-readiness-audit.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Engine modules do not import compatibility facade" in proc.stdout


# ---------------------------------------------------------------------------
# 6. Zero-shoot manifest & fail-closed offline fetch_benchmark_corpus.py
# ---------------------------------------------------------------------------


def test_zero_shoot_manifest_schema_is_strict():
    manifest_path = ROOT / "benchmarks" / "zero_shoot_manifest.json"
    assert manifest_path.is_file()
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assets = data["assets"]
    assert len(assets) >= 4
    tiers = {a["tier"] for a in assets}
    splits = {a["split"] for a in assets}
    assert tiers == {1, 2}
    assert splits == {"dev", "heldout"}
    for asset in assets:
        assert asset["corpus_version"] == data["corpus_version"]
        assert asset["asset_id"]
        assert asset["license_id"] and asset["license_id"].lower() not in {"unknown", "proprietary"}
        assert asset["license_evidence_url"].startswith("https://")
        assert asset["attribution"]
        assert len(asset["sha256"]) == 64
        int(asset["sha256"], 16)
        assert isinstance(asset["stress_tags"], list) and asset["stress_tags"]
        if asset["tier"] == 2:
            assert isinstance(asset["generation_recipe"], dict) and asset["generation_recipe"]


def test_fetch_benchmark_corpus_aborts_under_kinocut_offline(tmp_path):
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/fetch_benchmark_corpus.py",
            "--verify-sha256",
            "--cache-dir",
            str(tmp_path / "cache"),
        ],
        cwd=ROOT,
        env={**os.environ, "KINOCUT_OFFLINE": "1"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "KINOCUT_OFFLINE" in (proc.stdout + proc.stderr)


def test_fetch_benchmark_corpus_verifies_sha256_fail_closed_on_local_http(tmp_path):
    payload_ok = b"synthetic benchmark payload bytes"
    sha_ok = hashlib.sha256(payload_ok).hexdigest()

    serve_dir = tmp_path / "serve"
    serve_dir.mkdir()
    (serve_dir / "good.bin").write_bytes(payload_ok)
    (serve_dir / "bad.bin").write_bytes(b"corrupted bytes")

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(serve_dir), **kwargs)

        def log_message(self, format, *args):
            return

    with socketserver.TCPServer(("127.0.0.1", 0), QuietHandler) as httpd:
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            manifest = {
                "schema_version": 1,
                "corpus_version": "2026.12.1",
                "assets": [
                    {
                        "corpus_version": "2026.12.1",
                        "asset_id": "good-asset",
                        "tier": 1,
                        "split": "dev",
                        "source_url": f"http://127.0.0.1:{port}/good.bin",
                        "license_id": "CC0-1.0",
                        "license_evidence_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                        "attribution": "Synthetic Fixture",
                        "sha256": sha_ok,
                        "source_range": None,
                        "stress_tags": ["synthetic"],
                        "generation_recipe": None,
                    }
                ],
            }
            good_manifest = tmp_path / "good_manifest.json"
            good_manifest.write_text(json.dumps(manifest), encoding="utf-8")

            env = {k: v for k, v in os.environ.items() if k != "KINOCUT_OFFLINE"}
            cache_ok = tmp_path / "cache_ok"
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    "scripts/fetch_benchmark_corpus.py",
                    "--manifest",
                    str(good_manifest),
                    "--cache-dir",
                    str(cache_ok),
                    "--verify-sha256",
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert proc_ok.returncode == 0, proc_ok.stdout + proc_ok.stderr
            assert (cache_ok / "good-asset").is_file()

            # Digest mismatch must fail closed without leaving materialized file
            manifest["assets"][0]["source_url"] = f"http://127.0.0.1:{port}/bad.bin"
            bad_manifest = tmp_path / "bad_manifest.json"
            bad_manifest.write_text(json.dumps(manifest), encoding="utf-8")
            cache_bad = tmp_path / "cache_bad"
            proc_bad = subprocess.run(
                [
                    sys.executable,
                    "scripts/fetch_benchmark_corpus.py",
                    "--manifest",
                    str(bad_manifest),
                    "--cache-dir",
                    str(cache_bad),
                    "--verify-sha256",
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert proc_bad.returncode != 0
            assert not (cache_bad / "good-asset").exists()
        finally:
            httpd.shutdown()


# ---------------------------------------------------------------------------
# 7. Blinded A/B review_ui & paired blinded_votes.json export
# ---------------------------------------------------------------------------


def test_blinded_review_ui_conceals_identities_and_exports_paired_stats(tmp_path):
    from kinocut.multipliers.review_ui import (
        ABPair,
        export_blinded_votes,
        write_blinded_review_surface,
    )

    pairs = [
        ABPair(
            pair_id=f"pair_{i}",
            baseline_path=f"baseline_{i}.mp4",
            candidate_path=f"candidate_{i}.mp4",
            baseline_label="v2.3.0",
            candidate_label="v2.4",
            fps=30.0,
        )
        for i in range(4)
    ]
    ui_dir = tmp_path / "ab_review"
    res = write_blinded_review_surface(str(ui_dir), pairs=pairs)
    html_text = Path(res["html_path"]).read_text(encoding="utf-8")
    session_data = json.loads(Path(res["session_path"]).read_text(encoding="utf-8"))
    key_data = json.loads(Path(res["key_path"]).read_text(encoding="utf-8"))

    # Self-contained zero-network HTML
    assert "https://" not in html_text and "http://" not in html_text
    assert "playerA" in html_text and "playerB" in html_text
    assert "frame" in html_text.lower()
    # Identities must be concealed in session manifest & HTML until commit
    session_raw = json.dumps(session_data)
    assert "v2.3.0" not in session_raw
    assert "v2.4" not in session_raw
    assert "candidate_0.mp4" in session_raw  # media paths exist, but role assignment is concealed
    assert len(key_data["salt"]) >= 32
    assert len(session_data["pairs"]) == 4

    # Simulate reviewer committing votes (preferring candidate in 3 pairs, tie in 1)
    votes = []
    for idx, p in enumerate(session_data["pairs"]):
        pid = p["pair_id"]
        assignment = key_data["assignments"][pid]
        cand_slot = "A" if assignment["A"] == "candidate" else "B"
        base_slot = "B" if cand_slot == "A" else "A"
        choice = "tie" if idx == 3 else cand_slot
        votes.append(
            {
                "pair_id": pid,
                "commitment_sha256": p["commitment_sha256"],
                "choice": choice,
                "defect_tags": {base_slot: ["caption_overflow"] if idx < 2 else [], cand_slot: []},
            }
        )

    out_votes = ui_dir / "blinded_votes.json"
    exported = export_blinded_votes(votes, res["key_path"], output_path=str(out_votes))
    assert out_votes.is_file()
    assert exported["summary"]["n_pairs"] == 4
    assert exported["summary"]["candidate_wins"] == 3
    assert exported["summary"]["baseline_wins"] == 0
    assert exported["summary"]["ties"] == 1
    ci_low, ci_high = exported["summary"]["candidate_win_rate_ci95"]
    assert 0.0 <= ci_low <= exported["summary"]["candidate_win_rate"] <= ci_high <= 1.0
    assert exported["summary"]["defect_counts"]["baseline"]["caption_overflow"] == 2

    # Tampered commitment must fail closed
    tampered = [{**votes[0], "commitment_sha256": "f" * 64}]
    with pytest.raises(MCPVideoError):
        export_blinded_votes(tampered, res["key_path"], output_path=str(ui_dir / "bad_votes.json"))


def test_blinded_review_ui_js_executes_sync_frame_step_audio_toggle_and_commit(tmp_path):
    from kinocut.multipliers.review_ui import ABPair, write_blinded_review_surface

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to exercise generated blinded review-page JavaScript")

    res = write_blinded_review_surface(
        str(tmp_path / "ui"),
        pairs=[ABPair(pair_id="p1", baseline_path="a.mp4", candidate_path="b.mp4", fps=25.0)],
    )
    script = Path(res["html_path"]).read_text(encoding="utf-8").split("<script>")[1].split("</script>")[0]
    session_json = Path(res["session_path"]).read_text(encoding="utf-8")

    harness = f"""
    const sessionPayload = {session_json};
    const elements = new Map();
    function makeEl(id) {{
      return {{
        id,
        listeners: {{}},
        children: [],
        dataset: {{}},
        style: {{}},
        classList: {{
          items: new Set(),
          add(c) {{ this.items.add(c); }},
          remove(c) {{ this.items.delete(c); }},
          toggle(c, f) {{ if (f) this.items.add(c); else this.items.delete(c); }},
        }},
        muted: false,
        paused: true,
        currentTime: 0,
        duration: 10,
        value: '0',
        textContent: '',
        innerHTML: '',
        play() {{ this.paused = false; }},
        pause() {{ this.paused = true; }},
        appendChild(ch) {{ this.children.push(ch); }},
        addEventListener(ev, fn) {{ (this.listeners[ev] = this.listeners[ev] || []).push(fn); }},
        trigger(ev, payload) {{ (this.listeners[ev] || []).forEach(fn => fn(payload || {{}})); }},
        querySelectorAll() {{ return this.children.flatMap(lbl => lbl.children || []).filter(el => el.checked); }},
      }};
    }}
    const docListeners = {{}};
    const document = {{
      getElementById(id) {{
        if (!elements.has(id)) elements.set(id, makeEl(id));
        return elements.get(id);
      }},
      createElement(tag) {{ return makeEl(tag); }},
      createTextNode(t) {{ return {{ text: t }}; }},
      addEventListener(ev, fn) {{ (docListeners[ev] = docListeners[ev] || []).push(fn); }},
    }};
    const window = {{}};
    const location = {{ search: '' }};
    const setInterval = () => {{}};
    const fetch = async (url) => {{
      if (url.startsWith('blinded_session.json')) return {{ json: async () => sessionPayload }};
      return {{ json: async () => ({{}}) }};
    }};
    """
    driver = """
    ;(async () => {
      await new Promise(r => setTimeout(r, 20));
      const pA = document.getElementById('playerA');
      const pB = document.getElementById('playerB');
      // Audio toggle defaults to A (pB muted) and switches to B on key '2'
      docListeners.keydown.forEach(fn => fn({ key: '2' }));
      const mutedAfterKey2 = [pA.muted, pB.muted];
      // Frame step +1f at 25fps => +0.04s synced on both players
      document.getElementById('stepFwdBtn').trigger('click');
      const timesAfterStep = [Number(pA.currentTime.toFixed(4)), Number(pB.currentTime.toFixed(4))];
      // Commit vote for A
      document.getElementById('voteABtn').trigger('click');
      const votes = JSON.parse(document.getElementById('abVotesOut').textContent);
      console.log(JSON.stringify({ mutedAfterKey2, timesAfterStep, votes }));
    })();
    """
    proc = subprocess.run([node, "-e", harness + script + driver], capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)
    assert out["mutedAfterKey2"] == [True, False]
    assert out["timesAfterStep"] == [0.04, 0.04]
    assert len(out["votes"]) == 1 and out["votes"][0]["choice"] == "A"


def test_review_card_and_plugin_prompts_name_video_qc_ops(tmp_path):
    from types import SimpleNamespace

    from kinocut.review_card import _build_review_card_payload
    from kinocut.tool_families import FAMILY_OF_OPERATION

    qc_family = FAMILY_OF_OPERATION["video_release_checkpoint"]
    assert qc_family == FAMILY_OF_OPERATION["video_quality_check"] == "video_qc_ops"

    info = SimpleNamespace(duration=10.0, resolution="1080x1920", fps=30.0, codec="h264", size_bytes=1024)
    payload = _build_review_card_payload(str(tmp_path / "cut.mp4"), info, "b" * 64, b"\x89PNG\r\n\x1a\n", "image/png")
    approve_prompt = dict(payload["actions"])["Approve & export"]
    assert qc_family in approve_prompt
    assert "video_ai_ops" not in approve_prompt

    plugin_js = (ROOT / "plugins" / "kinocut" / "desktop" / "plugin.js").read_text(encoding="utf-8")
    assert f'Run {qc_family} (operation="video_release_checkpoint")' in plugin_js
    assert f'Run {qc_family} (operation="video_quality_check")' in plugin_js
    assert 'video_ai_ops (operation="video_release_checkpoint")' not in plugin_js
    assert 'video_ai_ops (operation="video_quality_check")' not in plugin_js


def test_fetch_benchmark_corpus_blocks_unsafe_redirects_and_generates_tier2_offline(tmp_path):
    import importlib.util
    import urllib.error

    spec = importlib.util.spec_from_file_location(
        "fetch_benchmark_corpus", ROOT / "scripts" / "fetch_benchmark_corpus.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class RedirectHandler(http.server.BaseHTTPRequestHandler):
        target_location = "http://169.254.169.254/latest/meta-data"

        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", self.target_location)
            self.end_headers()

        def log_message(self, format, *args):
            return

    with socketserver.TCPServer(("127.0.0.1", 0), RedirectHandler) as httpd:
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            for target in (
                "http://169.254.169.254/latest/meta-data",
                "http://example.com/payload.bin",
                "file:///etc/passwd",
            ):
                RedirectHandler.target_location = target
                with pytest.raises(urllib.error.HTTPError) as exc:
                    mod._download_verified(f"http://127.0.0.1:{port}/asset", tmp_path / "out.bin", "0" * 64)
                assert "Blocked unsafe redirect" in str(exc.value) or "not allowed" in str(exc.value)
        finally:
            httpd.shutdown()

    if shutil.which("ffmpeg"):
        tier2_dir = tmp_path / "tier2_cache"
        proc = subprocess.run(
            [
                sys.executable,
                "scripts/fetch_benchmark_corpus.py",
                "--generate-tier2",
                "--tier2-duration",
                "1.2",
                "--asset-id",
                "librispeech_prosody_talk_dev",
                "--cache-dir",
                str(tier2_dir),
            ],
            cwd=ROOT,
            env={**os.environ, "KINOCUT_OFFLINE": "1"},
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (tier2_dir / "librispeech_prosody_talk_dev.mp4").is_file()
        receipt = json.loads((tier2_dir / "corpus_receipt.json").read_text(encoding="utf-8"))
        assert receipt["assets"][0]["status"] == "generated_local"


def test_blinded_review_ui_skips_timeline_poll_when_ab_session_active(tmp_path):
    from kinocut.multipliers.review_ui import ABPair, write_blinded_review_surface

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to exercise generated blinded review-page JavaScript")

    res = write_blinded_review_surface(
        str(tmp_path / "ui_poll"),
        pairs=[ABPair(pair_id="p1", baseline_path="a.mp4", candidate_path="b.mp4", fps=25.0)],
    )
    script = Path(res["html_path"]).read_text(encoding="utf-8").split("<script>")[1].split("</script>")[0]
    session_json = Path(res["session_path"]).read_text(encoding="utf-8")

    harness = f"""
    const sessionPayload = {session_json};
    const elements = new Map();
    function makeEl(id) {{
      return {{
        id,
        listeners: {{}},
        children: [],
        dataset: {{}},
        style: {{}},
        classList: {{ items: new Set(), add(c) {{ this.items.add(c); }}, remove(c) {{ this.items.delete(c); }}, toggle() {{}} }},
        textContent: '',
        innerHTML: '',
        appendChild() {{}},
        addEventListener(ev, fn) {{ (this.listeners[ev] = this.listeners[ev] || []).push(fn); }},
        querySelectorAll() {{ return []; }},
      }};
    }}
    const document = {{
      getElementById(id) {{ if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); }},
      createElement(tag) {{ return makeEl(tag); }},
      createTextNode(t) {{ return {{ text: t }}; }},
      addEventListener() {{}},
    }};
    const window = {{}};
    const location = {{ search: '' }};
    let intervalCalls = 0;
    const setInterval = () => {{ intervalCalls += 1; return 1; }};
    const fetched = [];
    const fetch = async (url) => {{
      fetched.push(url.split('?')[0]);
      if (url.startsWith('blinded_session.json')) return {{ json: async () => sessionPayload }};
      throw new Error('timeline missing');
    }};
    """
    driver = """
    ;(async () => {
      await new Promise(r => setTimeout(r, 30));
      console.log(JSON.stringify({
        intervalCalls,
        fetched,
        status: document.getElementById('status').textContent,
      }));
    })();
    """
    proc = subprocess.run([node, "-e", harness + script + driver], capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)
    assert out["intervalCalls"] == 0
    assert out["fetched"] == ["blinded_session.json"]
    assert "Failed to load timeline" not in out["status"]


def test_doctor_plan_rejects_flag_like_requested_encoder(tmp_path):
    from kinocut.doctor import run_workload_diagnostics
    from kinocut.host_probes import HostProbes

    plan_file = tmp_path / "bad_plan.json"
    plan_file.write_text(json.dumps({"encoder": "-loglevel"}), encoding="utf-8")
    probed: list[str] = []
    probes = HostProbes(
        which=lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None,
        version_runner=lambda cmd: f"{cmd[0]} version 7.1.1",
        find_spec=lambda _name: None,
        package_version=lambda _name: None,
        environ={"KINOCUT_OFFLINE": "1"},
        home=lambda: tmp_path,
        cwd=lambda: tmp_path,
    )
    with pytest.raises(MCPVideoError) as exc:
        run_workload_diagnostics(
            "plan",
            plan_path=str(plan_file),
            probes=probes,
            encoder_probe_fn=lambda enc: probed.append(enc) or True,
            advertised_encoders={"libx264"},
            filter_probe_fn=lambda: {"loudnorm", "subtitles"},
        )
    assert exc.value.code == "invalid_parameter"
    assert probed == []


def test_server_tools_ai_delegate_qc_catches_monkeypatched_validation_error(monkeypatch):
    from kinocut import server_tools_ai

    def bad_validate(_path: str) -> str:
        raise MCPVideoError("bad path", error_type="validation_error", code="invalid_path")

    monkeypatch.setattr(server_tools_ai, "_validate_input_path", bad_validate)
    res = server_tools_ai.video_quality_check("/nonexistent/bad.mp4")
    assert res["success"] is False
    assert res["error"]["code"] == "invalid_path"
