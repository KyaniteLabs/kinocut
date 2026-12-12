"""Self-contained zero-network review surface and blinded A/B comparator."""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import MCPVideoError
from ..ffmpeg_helpers import (
    _atomic_artifact,
    _open_staged_writer,
    _validate_artifact_location,
    _validate_artifact_path,
)
from ..validation_errors import rejected_value

DEFECT_TAGS: tuple[str, ...] = (
    "caption_overflow",
    "audio_clipping",
    "bad_crop",
    "av_desync",
    "awkward_cut",
    "end_card_collision",
    "jittery_pan",
    "visual_artifact",
)

_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")


@dataclass(frozen=True)
class ABPair:
    """One paired comparison between a pinned baseline cut and a candidate cut."""

    pair_id: str
    baseline_path: str
    candidate_path: str
    baseline_label: str = "v2.3.0"
    candidate_label: str = "v2.4"
    fps: float = 30.0
    asset_id: str | None = None
    stress_tags: tuple[str, ...] = ()


def _validate_safe_rel_path(value: str, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MCPVideoError(
            f"{field_name} must be a non-empty local path", error_type="validation_error", code="invalid_parameter"
        )
    normalized = value.strip()
    if (
        normalized.startswith(("/", "\\"))
        or "://" in normalized
        or normalized.startswith("//")
        or "\\" in normalized
        or ".." in normalized.split("/")
        or any(ord(ch) < 32 for ch in normalized)
    ):
        raise MCPVideoError(
            f"{field_name} must be a safe relative local media path",
            error_type="validation_error",
            code="unsafe_path",
        )
    return normalized


def _commitment_digest(salt: str, pair_id: str, role_a: str, role_b: str) -> str:
    material = f"{salt}:{pair_id}:{role_a}:{role_b}".encode()
    return hashlib.sha256(material).hexdigest()


def _wilson_ci95(successes: int, total: int) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 6), round(min(1.0, center + half), 6))


def _exact_sign_test_p(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2**n)
    return round(min(1.0, 2.0 * tail), 6)


_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>Kinocut review surface</title>
  <style>
    body { font-family: ui-monospace, monospace; background:#0b0d10; color:#e8eaed; margin:1.5rem; }
    h1 { font-size:1.1rem; }
    #status { color:#9aa0a6; }
    pre { background:#151920; padding:1rem; overflow:auto; border:1px solid #2a2f3a; }
    video { max-width:100%; margin-top:0.5rem; background:#000; }
    .ab-grid { display:grid; grid-template-columns:1fr 1fr; gap:1rem; margin-top:1rem; }
    .panel { border:1px solid #2a2f3a; padding:0.75rem; background:#12161d; }
    .controls { display:flex; flex-wrap:wrap; gap:0.5rem; align-items:center; margin-top:0.75rem; }
    button { background:#1e2631; color:#e8eaed; border:1px solid #3a4454; padding:0.4rem 0.7rem; cursor:pointer; }
    button.active { border-color:#4ea8de; color:#4ea8de; }
    .hidden { display:none; }
  </style>
</head>
<body>
  <h1>Kinocut human review surface</h1>
  <p id="status">Loading timeline…</p>
  <div id="singleSection">
    <video id="player" controls></video>
    <pre id="out">{}</pre>
  </div>
  <div id="abSection" class="hidden">
    <div class="controls">
      <label for="pairSelect">Pair:</label>
      <select id="pairSelect"></select>
      <span id="commitmentBadge"></span>
    </div>
    <div class="ab-grid">
      <div class="panel">
        <strong id="labelA">Candidate A</strong>
        <video id="playerA" playsinline></video>
        <div id="defectsA"></div>
      </div>
      <div class="panel">
        <strong id="labelB">Candidate B</strong>
        <video id="playerB" playsinline></video>
        <div id="defectsB"></div>
      </div>
    </div>
    <div class="controls">
      <button id="playPauseBtn" type="button">Play / Pause</button>
      <button id="stepBackBtn" type="button">-1 frame</button>
      <button id="stepFwdBtn" type="button">+1 frame</button>
      <input id="scrubBar" type="range" min="0" max="100" step="0.01" value="0" style="flex:1"/>
      <span id="timeLabel">0.00s</span>
      <button id="audioABtn" type="button" class="active">Audio A (1)</button>
      <button id="audioBBtn" type="button">Audio B (2)</button>
    </div>
    <div class="controls">
      <button id="voteABtn" type="button">Prefer A</button>
      <button id="voteTieBtn" type="button">Tie</button>
      <button id="voteBBtn" type="button">Prefer B</button>
      <button id="exportVotesBtn" type="button">Export blinded_votes.json</button>
    </div>
    <pre id="abVotesOut">[]</pre>
  </div>
  <script>
    const params = new URLSearchParams(location.search);
    function safeFilename(value) {
      return value && /^[a-z0-9]/i.test(value) && !/[^a-z0-9._-]/i.test(value) ? value : null;
    }
    const timelineUrl = safeFilename(params.get('timeline')) || __DEFAULT_TIMELINE__;
    const mediaUrl = safeFilename(params.get('media'));
    const sessionUrl = safeFilename(params.get('session')) || __DEFAULT_SESSION__;
    const status = document.getElementById('status');
    const out = document.getElementById('out');
    const player = document.getElementById('player');
    if (mediaUrl) player.src = mediaUrl;
    let pollTimer = null;
    let abActive = false;
    async function load() {
      if (abActive) return;
      try {
        const res = await fetch(timelineUrl + '?t=' + Date.now(), {cache:'no-store'});
        if (abActive) return;
        const data = await res.json();
        if (abActive) return;
        out.textContent = JSON.stringify(data, null, 2);
        status.textContent = 'Loaded ' + timelineUrl + ' @ ' + new Date().toISOString();
      } catch (e) {
        if (abActive) return;
        status.textContent = 'Failed to load timeline: ' + e;
      }
    }
    function startSingleTimeline() {
      if (abActive) return;
      load();
      pollTimer = setInterval(load, 2000); // hot-reload poll
    }

    if (typeof window !== 'undefined' && typeof document.addEventListener === 'function' && sessionUrl) {
      (async function initBlindedAB() {
        const singleSection = document.getElementById('singleSection');
        const abSection = document.getElementById('abSection');
        const pairSelect = document.getElementById('pairSelect');
        const playerA = document.getElementById('playerA');
        const playerB = document.getElementById('playerB');
        const scrubBar = document.getElementById('scrubBar');
        const timeLabel = document.getElementById('timeLabel');
        const commitmentBadge = document.getElementById('commitmentBadge');
        const abVotesOut = document.getElementById('abVotesOut');
        if (!abSection || !playerA || !playerB) {
          startSingleTimeline();
          return;
        }

        let session = null;
        try {
          const res = await fetch(sessionUrl + '?t=' + Date.now(), {cache:'no-store'});
          session = await res.json();
        } catch (_) {
          startSingleTimeline();
          return;
        }
        if (!session || !Array.isArray(session.pairs) || session.pairs.length === 0) {
          startSingleTimeline();
          return;
        }

        abActive = true;
        if (pollTimer !== null && typeof clearInterval === 'function') {
          clearInterval(pollTimer);
          pollTimer = null;
        }
        if (status) {
          status.textContent = 'Blinded A/B review (' + session.pairs.length + ' pair' + (session.pairs.length === 1 ? '' : 's') + ')';
        }
        if (singleSection && singleSection.classList) singleSection.classList.add('hidden');
        if (abSection.classList) abSection.classList.remove('hidden');

        let activeAudio = 'A';
        let currentIdx = 0;
        const votesByPair = {};

        function setAudio(slot) {
          activeAudio = slot;
          playerA.muted = slot !== 'A';
          playerB.muted = slot !== 'B';
          const btnA = document.getElementById('audioABtn');
          const btnB = document.getElementById('audioBBtn');
          if (btnA && btnA.classList) btnA.classList.toggle('active', slot === 'A');
          if (btnB && btnB.classList) btnB.classList.toggle('active', slot === 'B');
        }

        function syncTime(t) {
          const clamped = Math.max(0, t);
          playerA.currentTime = clamped;
          playerB.currentTime = clamped;
          if (scrubBar) scrubBar.value = String(clamped);
          if (timeLabel) timeLabel.textContent = clamped.toFixed(2) + 's';
        }

        function renderDefectBoxes(containerId, pairId, slot) {
          const box = document.getElementById(containerId);
          if (!box) return;
          box.innerHTML = '';
          const tags = session.defect_tags || [];
          for (const tag of tags) {
            const lbl = document.createElement('label');
            lbl.style.marginRight = '0.6rem';
            const cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.dataset.slot = slot;
            cb.dataset.tag = tag;
            lbl.appendChild(cb);
            lbl.appendChild(document.createTextNode(' ' + tag));
            box.appendChild(lbl);
          }
        }

        function selectedDefects(slot) {
          const container = document.getElementById(slot === 'A' ? 'defectsA' : 'defectsB');
          if (!container) return [];
          return Array.from(container.querySelectorAll('input[type=checkbox]:checked')).map(el => el.dataset.tag);
        }

        function selectPair(idx) {
          currentIdx = idx;
          const pair = session.pairs[idx];
          playerA.src = pair.slot_a_src;
          playerB.src = pair.slot_b_src;
          setAudio(activeAudio);
          if (commitmentBadge) commitmentBadge.textContent = 'Commitment: ' + pair.commitment_sha256.slice(0, 12);
          renderDefectBoxes('defectsA', pair.pair_id, 'A');
          renderDefectBoxes('defectsB', pair.pair_id, 'B');
        }

        session.pairs.forEach((p, idx) => {
          const opt = document.createElement('option');
          opt.value = String(idx);
          opt.textContent = p.pair_id;
          pairSelect.appendChild(opt);
        });
        pairSelect.addEventListener('change', () => selectPair(Number(pairSelect.value)));
        playerA.addEventListener('loadedmetadata', () => {
          if (scrubBar && isFinite(playerA.duration)) scrubBar.max = String(playerA.duration);
        });
        playerA.addEventListener('timeupdate', () => {
          if (scrubBar) scrubBar.value = String(playerA.currentTime || 0);
          if (timeLabel) timeLabel.textContent = (playerA.currentTime || 0).toFixed(2) + 's';
          if (Math.abs((playerB.currentTime || 0) - (playerA.currentTime || 0)) > 0.08) {
            playerB.currentTime = playerA.currentTime || 0;
          }
        });
        scrubBar.addEventListener('input', () => syncTime(Number(scrubBar.value)));

        const playBtn = document.getElementById('playPauseBtn');
        if (playBtn) playBtn.addEventListener('click', () => {
          if (playerA.paused) {
            playerA.play();
            playerB.play();
          } else {
            playerA.pause();
            playerB.pause();
          }
        });
        const stepBack = document.getElementById('stepBackBtn');
        const stepFwd = document.getElementById('stepFwdBtn');
        const stepSize = () => 1.0 / ((session.pairs[currentIdx] && session.pairs[currentIdx].fps) || 30.0);
        if (stepBack) stepBack.addEventListener('click', () => {
          playerA.pause(); playerB.pause(); syncTime((playerA.currentTime || 0) - stepSize());
        });
        if (stepFwd) stepFwd.addEventListener('click', () => {
          playerA.pause(); playerB.pause(); syncTime((playerA.currentTime || 0) + stepSize());
        });
        const btnA = document.getElementById('audioABtn');
        const btnB = document.getElementById('audioBBtn');
        if (btnA) btnA.addEventListener('click', () => setAudio('A'));
        if (btnB) btnB.addEventListener('click', () => setAudio('B'));
        document.addEventListener('keydown', (ev) => {
          if (ev.key === '1' || ev.key === 'a' || ev.key === 'A') setAudio('A');
          if (ev.key === '2' || ev.key === 'b' || ev.key === 'B') setAudio('B');
        });

        function commitVote(choice) {
          const pair = session.pairs[currentIdx];
          votesByPair[pair.pair_id] = {
            pair_id: pair.pair_id,
            commitment_sha256: pair.commitment_sha256,
            choice,
            defect_tags: { A: selectedDefects('A'), B: selectedDefects('B') },
            committed_at: new Date().toISOString()
          };
          abVotesOut.textContent = JSON.stringify(Object.values(votesByPair), null, 2);
          status.textContent = 'Committed blinded vote for ' + pair.pair_id + ' (' + choice + ')';
        }
        document.getElementById('voteABtn').addEventListener('click', () => commitVote('A'));
        document.getElementById('voteTieBtn').addEventListener('click', () => commitVote('tie'));
        document.getElementById('voteBBtn').addEventListener('click', () => commitVote('B'));
        document.getElementById('exportVotesBtn').addEventListener('click', () => {
          const blob = new Blob([JSON.stringify({session_id: session.session_id, votes: Object.values(votesByPair)}, null, 2)], {type: 'application/json'});
          const link = document.createElement('a');
          link.href = URL.createObjectURL(blob);
          link.download = 'blinded_votes.json';
          link.click();
        });
        selectPair(0);
      })().catch(() => {
        startSingleTimeline();
      });
    } else {
      startSingleTimeline();
    }
  </script>
</body>
</html>
"""


def _write_json_atomic(path: Path, payload: Any) -> None:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    with _atomic_artifact(_validate_artifact_path(str(path))) as staged, _open_staged_writer(staged) as stream:
        stream.write(encoded)


def write_review_surface(output_dir: str, *, timeline_name: str = "timeline.json") -> dict[str, Any]:
    """Write a static hot-reloading review HTML page into output_dir."""
    root = Path(output_dir)
    if not _SAFE_NAME_RE.fullmatch(timeline_name):
        raise MCPVideoError(
            "Expected a relative timeline filename", error_type="validation_error", code="invalid_parameter"
        )
    _validate_artifact_location(str(root), "Review directory")
    html_path = root / "review.html"
    payload = (
        _HTML.replace("__DEFAULT_TIMELINE__", json.dumps(timeline_name))
        .replace("__DEFAULT_SESSION__", "null")
        .encode("utf-8")
    )
    with _atomic_artifact(_validate_artifact_path(str(html_path))) as staged, _open_staged_writer(staged) as stream:
        stream.write(payload)
    return {
        "artifact_kind": "review_surface",
        "html_path": str(html_path.resolve()),
        "timeline_filename": timeline_name,
        "hot_reload_ms": 2000,
        "notes": "Open review.html next to the timeline file; polls every 2s.",
    }


def _validate_blinded_surface_inputs(
    pairs: Sequence[ABPair | dict[str, Any]],
    session_name: str,
    key_name: str,
    timeline_name: str,
) -> None:
    if not pairs:
        raise MCPVideoError(
            "At least one A/B pair is required", error_type="validation_error", code="invalid_parameter"
        )
    for name in (session_name, key_name, timeline_name):
        if not _SAFE_NAME_RE.fullmatch(name):
            raise MCPVideoError(
                f"Expected safe relative filename, got {rejected_value(name)}",
                error_type="validation_error",
                code="invalid_parameter",
            )


def _build_blinded_pair_records(
    pairs: Sequence[ABPair | dict[str, Any]],
    salt: str,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    public_pairs: list[dict[str, Any]] = []
    assignments: dict[str, dict[str, Any]] = {}
    seen_ids: set[str] = set()

    for raw_pair in pairs:
        pair = raw_pair if isinstance(raw_pair, ABPair) else ABPair(**raw_pair)
        if not _SAFE_NAME_RE.fullmatch(pair.pair_id) or pair.pair_id in seen_ids:
            raise MCPVideoError(
                f"Invalid or duplicate pair_id ({rejected_value(pair.pair_id)})",
                error_type="validation_error",
                code="invalid_parameter",
            )
        seen_ids.add(pair.pair_id)
        if pair.fps <= 0 or not math.isfinite(pair.fps):
            raise MCPVideoError(
                "pair.fps must be positive and finite", error_type="validation_error", code="invalid_parameter"
            )
        base_src = _validate_safe_rel_path(pair.baseline_path, field_name="baseline_path")
        cand_src = _validate_safe_rel_path(pair.candidate_path, field_name="candidate_path")

        if secrets.randbelow(2) == 0:
            slot_a_src, slot_b_src, role_a, role_b = base_src, cand_src, "baseline", "candidate"
        else:
            slot_a_src, slot_b_src, role_a, role_b = cand_src, base_src, "candidate", "baseline"

        commitment = _commitment_digest(salt, pair.pair_id, role_a, role_b)
        public_pairs.append(
            {
                "pair_id": pair.pair_id,
                "slot_a_src": slot_a_src,
                "slot_b_src": slot_b_src,
                "fps": float(pair.fps),
                "commitment_sha256": commitment,
                "asset_id": pair.asset_id,
                "stress_tags": list(pair.stress_tags),
            }
        )
        assignments[pair.pair_id] = {
            "A": role_a,
            "B": role_b,
            "baseline_label": pair.baseline_label,
            "candidate_label": pair.candidate_label,
            "commitment_sha256": commitment,
        }
    return public_pairs, assignments


def write_blinded_review_surface(
    output_dir: str,
    *,
    pairs: Sequence[ABPair | dict[str, Any]],
    session_name: str = "blinded_session.json",
    key_name: str = "blinded_key.json",
    timeline_name: str = "timeline.json",
) -> dict[str, Any]:
    """Write a zero-network side-by-side blinded A/B review UI and salted commitment key."""
    _validate_blinded_surface_inputs(pairs, session_name, key_name, timeline_name)
    root = Path(output_dir)
    _validate_artifact_location(str(root), "Review directory")
    root.mkdir(parents=True, exist_ok=True)

    salt = secrets.token_hex(16)
    session_id = f"ab_{secrets.token_hex(8)}"
    public_pairs, assignments = _build_blinded_pair_records(pairs, salt)

    session_path = root / session_name
    key_path = root / key_name
    html_path = root / "review.html"
    _write_json_atomic(
        session_path,
        {"schema_version": 1, "session_id": session_id, "defect_tags": list(DEFECT_TAGS), "pairs": public_pairs},
    )
    _write_json_atomic(
        key_path,
        {"schema_version": 1, "session_id": session_id, "salt": salt, "assignments": assignments},
    )

    html_payload = (
        _HTML.replace("__DEFAULT_TIMELINE__", json.dumps(timeline_name))
        .replace("__DEFAULT_SESSION__", json.dumps(session_name))
        .encode("utf-8")
    )
    with _atomic_artifact(_validate_artifact_path(str(html_path))) as staged, _open_staged_writer(staged) as stream:
        stream.write(html_payload)

    return {
        "artifact_kind": "blinded_ab_review_surface",
        "session_id": session_id,
        "html_path": str(html_path.resolve()),
        "session_path": str(session_path.resolve()),
        "key_path": str(key_path.resolve()),
        "pair_count": len(public_pairs),
    }


def _load_json_or_obj(source: Any) -> Any:
    if isinstance(source, (str, Path)):
        return json.loads(Path(source).read_text(encoding="utf-8"))
    return source


def _parse_votes_and_key(
    votes_or_path: Sequence[dict[str, Any]] | dict[str, Any] | str | Path,
    key_or_path: dict[str, Any] | str | Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_votes = _load_json_or_obj(votes_or_path)
    vote_list = raw_votes.get("votes", []) if isinstance(raw_votes, dict) else raw_votes
    if not isinstance(vote_list, list):
        raise MCPVideoError(
            "Votes payload must be a list or {votes: [...]}", error_type="validation_error", code="invalid_parameter"
        )
    key_data = _load_json_or_obj(key_or_path)
    if not isinstance(key_data, dict) or "salt" not in key_data or "assignments" not in key_data:
        raise MCPVideoError(
            "Invalid blinded_key.json structure", error_type="validation_error", code="invalid_parameter"
        )
    return vote_list, key_data


def _unblind_single_vote(
    vote: dict[str, Any],
    assignments: dict[str, dict[str, Any]],
    salt: str,
    seen_pairs: set[str],
    defect_counts: dict[str, dict[str, int]],
) -> tuple[dict[str, Any], str]:
    pair_id = vote.get("pair_id")
    if pair_id not in assignments:
        raise MCPVideoError(
            f"Unknown pair_id in vote ({rejected_value(pair_id)})",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if pair_id in seen_pairs:
        raise MCPVideoError(
            f"Duplicate vote for pair_id ({rejected_value(pair_id)})",
            error_type="validation_error",
            code="invalid_parameter",
        )
    seen_pairs.add(pair_id)

    meta = assignments[pair_id]
    expected_commitment = _commitment_digest(salt, pair_id, meta["A"], meta["B"])
    if vote.get("commitment_sha256") != expected_commitment or meta.get("commitment_sha256") != expected_commitment:
        raise MCPVideoError(
            f"Commitment verification failed for pair ({rejected_value(pair_id)})",
            error_type="validation_error",
            code="commitment_mismatch",
        )

    choice = vote.get("choice")
    if choice not in {"A", "B", "tie"}:
        raise MCPVideoError(
            f"Invalid vote choice ({rejected_value(choice)})",
            error_type="validation_error",
            code="invalid_parameter",
        )

    winner = "tie" if choice == "tie" else meta[choice]
    raw_defects = vote.get("defect_tags") or {}
    mapped_defects: dict[str, list[str]] = {"candidate": [], "baseline": []}
    for slot in ("A", "B"):
        role = meta[slot]
        tags = [str(tag) for tag in (raw_defects.get(slot) or [])]
        mapped_defects[role] = tags
        for tag in tags:
            defect_counts[role][tag] = defect_counts[role].get(tag, 0) + 1

    record = {
        "pair_id": pair_id,
        "blinded_choice": choice,
        "winner": winner,
        "assignment": {"A": meta["A"], "B": meta["B"]},
        "commitment_sha256": expected_commitment,
        "defects": mapped_defects,
    }
    return record, winner


def _build_vote_summary(
    n_pairs: int,
    candidate_wins: int,
    baseline_wins: int,
    ties: int,
    defect_counts: dict[str, dict[str, int]],
) -> dict[str, Any]:
    non_tie_pairs = candidate_wins + baseline_wins
    return {
        "n_pairs": n_pairs,
        "candidate_wins": candidate_wins,
        "baseline_wins": baseline_wins,
        "ties": ties,
        "non_tie_pairs": non_tie_pairs,
        "candidate_win_rate": round(candidate_wins / n_pairs, 6) if n_pairs else 0.0,
        "candidate_win_rate_ci95": list(_wilson_ci95(candidate_wins, n_pairs)),
        "non_tie_win_rate": round(candidate_wins / non_tie_pairs, 6) if non_tie_pairs else None,
        "non_tie_win_rate_ci95": list(_wilson_ci95(candidate_wins, non_tie_pairs)) if non_tie_pairs else None,
        "net_preference": round((candidate_wins - baseline_wins) / n_pairs, 6) if n_pairs else 0.0,
        "sign_test_p_value": _exact_sign_test_p(candidate_wins, baseline_wins),
        "defect_counts": defect_counts,
    }


def score_blinded_votes(
    votes_or_path: Sequence[dict[str, Any]] | dict[str, Any] | str | Path,
    key_or_path: dict[str, Any] | str | Path,
) -> dict[str, Any]:
    """Verify salted commitments, unblind votes, and compute paired statistics."""
    vote_list, key_data = _parse_votes_and_key(votes_or_path, key_or_path)
    salt = str(key_data["salt"])
    assignments: dict[str, dict[str, Any]] = key_data["assignments"]
    candidate_wins = 0
    baseline_wins = 0
    ties = 0
    defect_counts: dict[str, dict[str, int]] = {"candidate": {}, "baseline": {}}
    unblinded_votes: list[dict[str, Any]] = []
    seen_pairs: set[str] = set()

    for vote in vote_list:
        record, winner = _unblind_single_vote(vote, assignments, salt, seen_pairs, defect_counts)
        unblinded_votes.append(record)
        if winner == "tie":
            ties += 1
        elif winner == "candidate":
            candidate_wins += 1
        else:
            baseline_wins += 1

    return {
        "schema_version": 1,
        "session_id": key_data.get("session_id"),
        "summary": _build_vote_summary(len(unblinded_votes), candidate_wins, baseline_wins, ties, defect_counts),
        "votes": unblinded_votes,
    }


def export_blinded_votes(
    votes_or_path: Sequence[dict[str, Any]] | dict[str, Any] | str | Path,
    key_or_path: dict[str, Any] | str | Path,
    *,
    output_path: str | Path,
) -> dict[str, Any]:
    """Score blinded votes against the salted key and export ``blinded_votes.json`` atomically."""
    report = score_blinded_votes(votes_or_path, key_or_path)
    dest = Path(output_path)
    _validate_artifact_location(str(dest.parent), "Votes directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(dest, report)
    return {**report, "output_path": str(dest.resolve())}
