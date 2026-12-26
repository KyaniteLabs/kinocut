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


# ---------------------------------------------------------------------------
# 3. 5-Platform ShortsPlan & public shorts_plan_create
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 4. doctor --for <workload>
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 5. Drop 800-LOC gate in repo-readiness-audit.py
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 6. Zero-shoot manifest & fail-closed offline fetch_benchmark_corpus.py
# ---------------------------------------------------------------------------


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
