"""Adapter parity (AC2, contract D12): CLI, Python client and MCP adapter return byte-identical records.

Property: for 1,000 seeded command streams (the slow lane; regular shards run a 40-seed smoke), the
canonical envelope bytes of every CommandReceipt / SessionSnapshot / TurnResult record are identical
across the three adapters. Seeds are independent, so they run in a small process pool; each worker
probes the clip's source identity once (a pure function of the clip bytes).

Record identity is bound to the store (revision ids hash the project id) and to the kernel edit
project, so each adapter runs against its own fresh store seeded with the same identities and the
same source bytes; what is compared is whether the adapters add any divergence of their own.
"""

from __future__ import annotations

import concurrent.futures
import functools
import io
import json
import os
import random
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from kinocut.client.conversation import ConversationClient
from kinocut.projectstore import layout


SEED = 20270101
SEQUENCES = int(
    os.environ.get("KINOCUT_PARITY_SEQUENCES", "1000")
)  # the acceptance number; env override is for local tuning only
SESSION_ID = "session:parity"
EDIT_PROJECT_ID = "edit_project:" + "ab" * 32
PROJECT_ID = "project:" + "cd" * 32

UTTERANCES = [
    "remove seconds six through eight",
    "remove seconds six through eight",
    "remove the first six seconds",
    "remove the last ten seconds",
    "cut from 0:02 to 0:03",
    "remove seconds seven through nine",
    "move the start to 5 seconds",
    "shorten the start to two seconds",
    "shift the cut one second later",
    "clear the cut",
    "remove that bit",
    "remove when the dog enters",
    "remove 10 to 12 edited-time",
    "remove seconds 2 4",
    "also remove 4 to 5 seconds",
    "remove twelve no twenty minutes",
    "remove seconds six through eight no wait seven through nine",
]
VERBS = ["undo", "redo", "status", "help", "stop talking", "use edited times", "use original times"]


def seeded_stream(seed: int) -> list[dict]:
    """A model-based walk over the command alphabet with explicit epochs (barge-in) and stale deliveries."""
    rng = random.Random(SEED * 1_000_003 + seed)
    epoch = 0
    commands: list[dict] = []
    for index in range(rng.randint(6, 20)):
        roll = rng.random()
        if roll < 0.62:
            epoch = max(epoch, 1)
            stale = rng.random() < 0.1
            commands.append(
                {
                    "op": "turn",
                    "command_id": f"c{index}",
                    "epoch": max(1, epoch - 1) if stale else epoch,
                    "base_revision_id": None,
                    "utterance": rng.choice(UTTERANCES),
                }
            )
        elif roll < 0.77:
            commands.append(
                {
                    "op": "control",
                    "command_id": f"c{index}",
                    "epoch": max(epoch, 1),
                    "base_revision_id": None,
                    "verb": rng.choice(VERBS),
                }
            )
        elif roll < 0.88:
            epoch += 1
            commands.append({"op": "interrupt", "command_id": f"i{index}", "epoch": epoch})
        else:
            commands.append({"op": "state", "time_domain": rng.choice(["original", "edited"])})
    return commands


def seeded_store(root: Path, name: str) -> Path:
    store = root / name
    metadata = layout.contained_path(store.resolve(), layout.project_metadata_path())
    metadata.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"project_id": PROJECT_ID, "schema_version": 1}, sort_keys=True, separators=(",", ":")) + "\n"
    metadata.write_text(line, encoding="utf-8")
    return store


def client_bytes(store: Path, media: Path, stream: list[dict]) -> list[bytes]:
    client = ConversationClient(
        project_dir=store, session_id=SESSION_ID, edit_project_id=EDIT_PROJECT_ID, strict_profile=False
    )
    client.open_clip(media)
    return client.run_stream(stream)


def cli_bytes(store: Path, media: Path, stream: list[dict]) -> list[bytes]:
    """The CLI adapter in process: the real parser builds the namespace and the real handler writes stdout."""
    from kinocut.cli.handlers_conversation import handle_conversation_command
    from kinocut.cli.parser import build_parser

    commands_file = store.parent / f"{store.name}.commands.json"
    commands_file.write_text(json.dumps(stream), encoding="utf-8")
    args = build_parser().parse_args(
        [
            "conversation",
            "-i",
            str(media),
            "--session-id",
            SESSION_ID,
            "--project-dir",
            str(store),
            "--edit-project-id",
            EDIT_PROJECT_ID,
            "--commands",
            str(commands_file),
            "--no-strict-profile",
        ]
    )
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        assert handle_conversation_command(args, use_json=True) is True
    return [line.encode("utf-8") for line in buffer.getvalue().splitlines()]


def mcp_bytes(store: Path, media: Path, stream: list[dict]) -> list[bytes]:
    from kinocut import server_tools_conversation as tools

    result = tools.video_conversation(
        commands=stream,
        input_path=str(media),
        session_id=SESSION_ID,
        project_dir=str(store),
        edit_project_id=EDIT_PROJECT_ID,
        strict_profile=False,
    )
    assert set(result["session"]) == {
        "session_id",
        "edit_project_id",
        "source_sha256",
        "frame_count",
        "fps_num",
        "fps_den",
    }
    return [record.encode("utf-8") for record in result["records"]]


def _check_seed(job: tuple[int, str, str]) -> tuple[int, dict[str, int], dict[str, int]]:
    """Worker body: run one seed through the three adapters on three identity-seeded stores."""
    seed, media_text, root_text = job
    media, root = Path(media_text), Path(root_text)
    _memoize_identity()
    stream = seeded_stream(seed)
    stores = [seeded_store(root / f"s{seed}", name) for name in ("client", "cli", "mcp")]
    results = [
        client_bytes(stores[0], media, stream),
        cli_bytes(stores[1], media, stream),
        mcp_bytes(stores[2], media, stream),
    ]
    assert len(results[0]) == len(stream), f"seed {seed}: one record per command"
    for name, lines in zip(("client", "cli", "mcp"), results, strict=True):
        assert lines == results[0], f"seed {seed}: the {name} adapter diverged from the client"
    outcomes: dict[str, int] = {}
    codes: dict[str, int] = {}
    for line in results[0]:
        data = json.loads(line)["record"]
        receipt = data["receipt"] if isinstance(data.get("receipt"), dict) else data
        if "command_id" in receipt and "outcome" in receipt:
            key = f"receipt:{receipt['outcome']}"
            outcomes[key] = outcomes.get(key, 0) + 1
            if receipt.get("rejection_code"):
                codes[receipt["rejection_code"]] = codes.get(receipt["rejection_code"], 0) + 1
            if "outcome" in data and data is not receipt:
                outcomes[data["outcome"]] = outcomes.get(data["outcome"], 0) + 1
        elif "outcome" in data:
            outcomes[data["outcome"]] = outcomes.get(data["outcome"], 0) + 1
    return seed, outcomes, codes


def _memoize_identity() -> None:
    """The source identity is a pure function of the clip bytes; probe it once per worker process."""
    import kinocut.client.conversation as module

    if not getattr(module.source_identity, "_parity_cache", False):
        cached = functools.lru_cache(maxsize=4)(module.source_identity)
        cached._parity_cache = True  # type: ignore[attr-defined]
        module.source_identity = cached  # type: ignore[assignment]


def _assert_coverage(outcomes: dict[str, int], codes: dict[str, int], sequences: int) -> None:
    # The walk exercised the paths parity matters for, not only the happy one.
    assert outcomes.get("receipt:committed", 0) > sequences, "committed mutations were compared"
    assert outcomes.get("receipt:rejected", 0) > 0
    assert codes.get("superseded_epoch", 0) > 0 and codes.get("range_beyond_source", 0) > 0
    assert outcomes.get("clarification", 0) > 0 and outcomes.get("control_result", 0) > 0


def _run_sequences(sequences: int, tmp_path: Path, media: Path) -> tuple[dict[str, int], dict[str, int]]:
    root = tmp_path / "parity"
    outcomes: dict[str, int] = {}
    codes: dict[str, int] = {}
    jobs = [(seed, str(media), str(root)) for seed in range(sequences)]
    workers = max(1, min(4, os.cpu_count() or 1))
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
        for _, seed_outcomes, seed_codes in pool.map(_check_seed, jobs, chunksize=8):
            for key, count in seed_outcomes.items():
                outcomes[key] = outcomes.get(key, 0) + count
            for key, count in seed_codes.items():
                codes[key] = codes.get(key, 0) + count
    return outcomes, codes


def test_adapter_parity_smoke(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    """The regular shards run a short smoke; the 1,000-sequence property is the slow lane."""
    media, _ = clip
    outcomes, codes = _run_sequences(40, tmp_path, media)
    _assert_coverage(outcomes, codes, 40)


@pytest.mark.slow
def test_adapter_parity_over_one_thousand_seeded_sequences(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    media, _ = clip
    outcomes, codes = _run_sequences(SEQUENCES, tmp_path, media)
    assert outcomes.get("receipt:committed", 0) >= 1000, "every seed produced committed receipts to compare"
    _assert_coverage(outcomes, codes, SEQUENCES)


def test_the_real_kino_process_prints_the_same_bytes(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    """The process boundary adds nothing: `kino conversation` stdout equals the client's bytes."""
    media, _ = clip
    for seed in range(6):
        stream = seeded_stream(seed)
        expected = client_bytes(seeded_store(tmp_path / "proc" / f"s{seed}", "client"), media, stream)
        store = seeded_store(tmp_path / "proc" / f"s{seed}", "cli")
        commands_file = tmp_path / "proc" / f"s{seed}" / "stream.json"
        commands_file.write_text(json.dumps(stream), encoding="utf-8")
        env = {**os.environ, "KINOCUT_STATE_DIR": str(tmp_path / "state")}
        env.pop("PYTHONPATH", None)
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "kinocut",
                "--format",
                "json",
                "conversation",
                "-i",
                str(media),
                "--session-id",
                SESSION_ID,
                "--project-dir",
                str(store),
                "--edit-project-id",
                EDIT_PROJECT_ID,
                "--commands",
                str(commands_file),
                "--no-strict-profile",
            ],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(Path(__file__).resolve().parents[2]),
            check=False,
            timeout=180,
        )
        assert completed.returncode == 0, completed.stderr[-800:]
        assert [line.encode("utf-8") for line in completed.stdout.splitlines()] == expected, f"seed {seed}"


def test_seed_streams_are_reproducible():
    assert seeded_stream(7) == seeded_stream(7) and seeded_stream(7) != seeded_stream(8)
