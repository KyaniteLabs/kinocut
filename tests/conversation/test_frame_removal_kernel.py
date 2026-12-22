"""Frame-indexed removal through the kernel: descriptor forms, durable ids, lowering, internal-op gating."""

from __future__ import annotations

import json

import pytest

from kinocut.errors import MCPVideoError
from kinocut.projectstore import (
    FrameRemovalPlan,
    apply_frame_removal_plan,
    compile_frame_removal_plan,
    compile_operations,
    create_edit_project,
    open_project,
    read_records,
    submit_frame_removal_job,
    get_branch,
)
from kinocut.projectstore import render_jobs
from kinocut.projectstore.conversation import CREATED_BY as JOURNAL_CREATOR
from kinocut.projectstore.disfluency_cuts import frame_removal_descriptor
from kinocut.workflow import validate_workflow_spec

DIGEST = "sha256:" + "a" * 64
# ids computed on the untouched d9fa166b normaliser: the legacy float form must keep them byte-identical.
LEGACY_ID_TWO_SEGMENTS = "sha256:5ff8158da271685acccca99fed1dad9ea516177f31f5669f5adddbbadc222d84"
LEGACY_ID_ONE_SEGMENT = "sha256:025c8d43b427146ac745bbe38adc70e5e8b358b433cf55aa3ae05d8dc2c2aa5a"


def frame_descriptor(**changes):
    base = frame_removal_descriptor(source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(53, 77)])
    return {**base, **changes}


def test_legacy_float_form_ids_are_unchanged() -> None:
    assert compile_operations(
        ({"kind": "silence_cut", "source": DIGEST, "keep_segments": [[0.0, 0.2], [0.4, 4.0]]},)
    ) == (LEGACY_ID_TWO_SEGMENTS,)
    assert compile_operations(({"kind": "silence_cut", "source": DIGEST, "keep_segments": [[0.0, 1.0]]},)) == (
        LEGACY_ID_ONE_SEGMENT,
    )


def test_frame_form_compiles_to_a_stable_id_and_derives_keep_frames() -> None:
    plan = compile_frame_removal_plan(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(53, 77)]
    )
    assert isinstance(plan, FrameRemovalPlan)
    assert plan.keep_frames == ((0, 53), (77, 384))
    assert plan.frame_rate == (24, 1) and plan.frame_count == 384 and plan.ranges_frames == ((53, 77),)
    again = compile_frame_removal_plan(
        source_digest=DIGEST, frame_rate=(48, 2), frame_count=384, ranges_frames=[(53, 77)]
    )
    assert again.operation_id == plan.operation_id  # the rate is reduced, so 48/2 and 24/1 are the same plan
    other = compile_frame_removal_plan(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(54, 78)]
    )
    assert other.operation_id != plan.operation_id
    assert compile_operations((frame_descriptor(),)) == (plan.operation_id,)
    # the frame form is a different operation from any float form: no float can round-trip into it
    assert plan.operation_id not in {LEGACY_ID_ONE_SEGMENT, LEGACY_ID_TWO_SEGMENTS}


@pytest.mark.parametrize(
    "changes",
    [
        {"start": 0},  # TimelineClip.start-style key: unknown fields are rejected (F-V01-2)
        {"keep_segments": [[0.0, 2.2]]},  # mixing the two forms
        {"ranges_frames": [[0, 384]]},  # removing everything
        {"ranges_frames": [[77, 53]]},  # reversed
        {"ranges_frames": [[10, 400]]},  # beyond the source
        {"ranges_frames": [[10, 20], [15, 25]]},  # overlapping
        {"ranges_frames": []},
        {"ranges_frames": [[10, 20.0]]},  # floats are not frames
        {"ranges_frames": [[True, 20]]},
        {"frame_rate": [0, 1]},
        {"frame_rate": [24]},
        {"frame_count": 0},
        {"frame_count": 384.0},
    ],
)
def test_descriptor_validation_fails_closed(changes) -> None:
    with pytest.raises(MCPVideoError):
        compile_operations((frame_descriptor(**changes),))


def test_frame_form_requires_all_three_frame_keys() -> None:
    base = frame_descriptor()
    for key in ("ranges_frames", "frame_rate", "frame_count"):
        partial = {k: v for k, v in base.items() if k != key}
        with pytest.raises(MCPVideoError):
            compile_operations((partial,))


# computed at 8a2d1793, before the descriptor builder refused non-int inputs, for ranges [(53, 77)],
# rate (24, 1), count 384: the strict builder must not move an integer plan's id
INTEGER_PLAN_ID = "sha256:d1e3ab9d4adea55254bbe1a5b8434da0fc766864ace8edff495efeaf7ca1ab1b"


def test_integer_inputs_keep_their_descriptor_and_id_across_the_strict_builder() -> None:
    plan = compile_frame_removal_plan(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(53, 77)]
    )
    assert plan.operation_id == INTEGER_PLAN_ID
    descriptor = frame_removal_descriptor(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(53, 77)]
    )
    assert descriptor == {
        "kind": "silence_cut",
        "source": DIGEST,
        "ranges_frames": [[53, 77]],
        "frame_rate": [24, 1],
        "frame_count": 384,
    }
    assert compile_operations((descriptor,)) == (INTEGER_PLAN_ID,)
    # an unreduced integer rate still passes through as given (the normaliser reduces it, so the id holds)
    unreduced = frame_removal_descriptor(
        source_digest=DIGEST, frame_rate=(48, 2), frame_count=384, ranges_frames=[(53, 77)]
    )
    assert unreduced["frame_rate"] == [48, 2] and compile_operations((unreduced,)) == (INTEGER_PLAN_ID,)


NON_INT_SHAPES = [
    ("float_fractional", dict(ranges_frames=[(10.7, 20.2)])),
    ("float_frame", dict(ranges_frames=[(10.0, 20.0)])),
    ("string_frame", dict(ranges_frames=[("10", "20")])),
    ("bool_frame", dict(ranges_frames=[(True, 20)])),
    ("float_rate", dict(frame_rate=(24.0, 1))),
    ("bool_rate", dict(frame_rate=(True, 1))),
    ("string_rate", dict(frame_rate=("24", "1"))),
    ("float_frame_count", dict(frame_count=384.0)),
    ("bool_frame_count", dict(frame_count=True)),
    ("string_frame_count", dict(frame_count="384")),
    ("three_term_range", dict(ranges_frames=[(10, 20, 30)])),
    ("string_range", dict(ranges_frames=["ab"])),
    ("one_term_rate", dict(frame_rate=(24,))),
]


@pytest.mark.parametrize(
    ("changes"), [changes for _, changes in NON_INT_SHAPES], ids=[name for name, _ in NON_INT_SHAPES]
)
def test_frame_removal_descriptor_refuses_every_non_int_shape_with_the_typed_rejection(changes) -> None:
    # review round 1 (R2): nothing is coerced at the kernel's own entry, so a float, a bool or a numeric
    # string can never take the operation id of the integer plan it would truncate to
    kwargs = {
        "source_digest": DIGEST,
        "frame_rate": (24, 1),
        "frame_count": 384,
        "ranges_frames": [(10, 20)],
        **changes,
    }
    for build in (frame_removal_descriptor, compile_frame_removal_plan):
        with pytest.raises(MCPVideoError) as info:
            build(**kwargs)
        assert info.value.code == "invalid_record"
    integer = frame_removal_descriptor(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(10, 20)]
    )
    assert compile_operations((integer,)) == (
        compile_frame_removal_plan(
            source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(10, 20)]
        ).operation_id,
    )


def test_adjacent_removal_ranges_are_accepted_and_kept_adjacent() -> None:
    # the kernel normaliser validates non-overlap; adjacent ranges stay adjacent in the descriptor
    plan = compile_frame_removal_plan(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(10, 20), (20, 30)]
    )
    assert plan.ranges_frames == ((10, 20), (20, 30)) and plan.keep_frames == ((0, 10), (30, 384))


def test_lowering_is_one_frame_cut_step_with_integer_params_only(tmp_path) -> None:
    project = open_project(tmp_path / "p")
    edit_project = create_edit_project(project)
    plan = compile_frame_removal_plan(
        source_digest=DIGEST, frame_rate=(24, 1), frame_count=384, ranges_frames=[(53, 77)]
    )
    revision = apply_frame_removal_plan(project, edit_project.edit_project_id, plan)
    assert revision.operation_ids == (plan.operation_id,)
    assert read_records(project, "edit_revision")[0].parent_revision_id is None

    from kinocut.projectstore.compat import _normalize_operation, _lower_operation

    normalized = _normalize_operation(frame_descriptor(), 0)
    steps: list = []
    _lower_operation(normalized, {DIGEST: "src0"}, "out0", steps)
    assert len(steps) == 1
    step = steps[0]
    assert step["op"] == "frame_cut" and step["id"] == "frame_cut_out0"
    assert step["inputs"] == {"src": "@sources.src0"}
    assert step["params"] == {"keep": [[0, 53], [77, 384]], "fps_num": 24, "fps_den": 1, "frame_count": 384}
    assert "start" not in json.dumps(step["params"])  # no authored float seconds, no TimelineClip.start


def test_legacy_form_still_lowers_to_trim_and_merge(tmp_path) -> None:
    from kinocut.projectstore.compat import _lower_operation, _normalize_operation

    steps: list = []
    _lower_operation(
        _normalize_operation({"kind": "silence_cut", "source": DIGEST, "keep_segments": [[0.0, 2.2], [3.2, 16.0]]}, 0),
        {DIGEST: "src0"},
        "out0",
        steps,
    )
    assert [s["op"] for s in steps] == ["trim", "trim", "merge"]
    assert steps[0]["params"] == {"start": 0.0, "end": 2.2}


def test_frame_cut_is_internal_only(tmp_path) -> None:
    from kinocut.workflow.ops import INTERNAL_OP_ADAPTERS, OP_ADAPTERS, get_op_adapter

    assert "frame_cut" in INTERNAL_OP_ADAPTERS and "frame_cut" not in OP_ADAPTERS
    assert get_op_adapter("frame_cut") is None
    assert get_op_adapter("frame_cut", allow_internal_ops=True) is not None
    spec = {
        "schema_version": 1,
        "name": "repurpose_slice",
        "sources": {"src0": {"path": "sources/src0.mp4"}},
        "steps": [
            {
                "id": "frame_cut_out0",
                "op": "frame_cut",
                "inputs": {"src": "@sources.src0"},
                "params": {"keep": [[0, 5]], "fps_num": 24, "fps_den": 1, "frame_count": 10},
                "output": "@outputs.out0",
            }
        ],
        "outputs": {"out0": {"path": ".kinocut/repurpose/out_0.mp4"}},
    }
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    with pytest.raises(MCPVideoError):
        validate_workflow_spec(str(tmp_path / "spec.json"))
    verdict = validate_workflow_spec(str(tmp_path / "spec.json"), allow_internal_ops=True)
    assert len(verdict["steps"]) == 1 and verdict["steps"][0]["op"] == "frame_cut"


def test_kernel_path_renders_exact_frames_on_a_real_clip(tmp_path) -> None:
    from tests.conversation._support import gate, small_fixture, source_ids

    from kinocut.projectstore import ingest_blob
    from kinocut.projectstore import render_runner
    from kinocut.conversation.compiler import source_identity

    media, manifest = small_fixture(tmp_path / "fx")
    assert source_ids(media, manifest) == list(range(192))  # the oracle reads the untouched source
    project = open_project(tmp_path / "p")
    digest = ingest_blob(project, str(media), media_type="video/mp4").digest
    source = source_identity(digest, str(media))
    assert (source.fps_num, source.fps_den, source.frame_count) == (24, 1, 192)
    edit_project = create_edit_project(project)
    for start, end in ((53, 77), (54, 78)):
        plan = compile_frame_removal_plan(
            source_digest=digest, frame_rate=(24, 1), frame_count=192, ranges_frames=[(start, end)]
        )
        head = get_branch(project, edit_project.edit_project_id).head_revision_id
        revision = apply_frame_removal_plan(project, edit_project.edit_project_id, plan, base_revision_id=head)
        job = submit_frame_removal_job(project, edit_project.edit_project_id, revision.record_id, plan)
        assert job.created_by == "tool:disfluency-cut"
        render_jobs.mark_running(project, job.job_id, 424242)
        assert render_runner.run_job(project, job.job_id) == "succeeded"
        receipt = json.loads(render_jobs.job_receipt_path(project, job.job_id).read_text())
        assert receipt["lineage"]["revision_id"] == revision.record_id and receipt["lineage"]["source_digests"] == [
            digest
        ]
        output = render_jobs.job_spec_path(project, job.job_id).parent / ".kinocut" / "repurpose" / "out_0.mp4"
        verdict = gate(output, [start, end], manifest)
        assert verdict["pass"], verdict
        assert verdict["decoded_frames"] == 168 and verdict["first_video_pts"] == 0.0


def test_engine_refuses_a_frame_count_that_does_not_match_the_source(tmp_path) -> None:
    from kinocut.engine_edit import frame_cut

    from tests.conversation._support import small_fixture

    media, _ = small_fixture(tmp_path / "fx")
    with pytest.raises(MCPVideoError) as info:
        frame_cut(str(media), [[0, 53], [77, 384]], 24, 1, 384, output_path=str(tmp_path / "out.mp4"))
    assert getattr(info.value, "code", None) == "frame_count_mismatch"
    assert not (tmp_path / "out.mp4").exists()  # nothing was written for a refused plan


def test_journal_creator_may_use_internal_ops_like_the_disfluency_creator() -> None:
    from kinocut.projectstore.render_jobs import INTERNAL_OP_JOB_CREATORS

    assert "tool:disfluency-cut" in INTERNAL_OP_JOB_CREATORS and "tool:repurpose" in INTERNAL_OP_JOB_CREATORS
    assert JOURNAL_CREATOR == "tool:conversation"
