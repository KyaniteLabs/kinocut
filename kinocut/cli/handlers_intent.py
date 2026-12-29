"""CLI handlers for intent / watching surface."""

from __future__ import annotations

import logging
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from .runner import CommandRunner, _out
from ..json_artifacts import load_json_artifact, parse_json_artifact
from ..limits import MAX_CLI_JSON_ARTIFACT_BYTES

logger = logging.getLogger(__name__)


def _translate_summary(result: dict[str, Any]) -> str:
    """Text output for a translation: the destination plus any coverage warnings."""
    return "\n".join(
        [f"translated → {result['output_path']} ({result['cue_count']} cues)", *result.get("warnings", [])]
    )


def handle_intent_commands(args: Any, *, use_json: bool) -> bool:
    """Handle intent / caption-translate / review CLI commands."""
    runner = CommandRunner(args, use_json)
    _register_intent_commands(runner)
    _register_review_commands(runner)
    _register_te_commands(runner)
    _register_multiplier_commands(runner)
    return runner.dispatch()


def _register_intent_commands(runner: CommandRunner) -> None:
    """Register intent, broll, translate, and language-coverage commands."""

    def _intent(a: Any, j: bool) -> None:
        from kinocut.intent import list_intent_verbs, route_intent

        if a.list or not a.verb:
            r = {"artifact_kind": "intent_catalog", "verbs": list_intent_verbs()}
            _out(r, j, lambda res: "\n".join(f"{v['verb']}: {v['summary']}" for v in res["verbs"]))
            return
        params: dict[str, Any] = {}
        if a.params_json:
            params = parse_json_artifact(a.params_json, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
        plan = route_intent(a.verb, params)
        r = {"artifact_kind": "intent_plan", **plan.to_dict()}
        goal, source = getattr(a, "goal", None), getattr(a, "source", None)
        if goal:
            from kinocut.te import compile_goal_to_cutfile, is_sphere_goal, propose_360_assembly

            r["cutfile"] = compile_goal_to_cutfile(goal, source=source or "media/hero.mp4")
            r["next_action"] = "review_then_cutfile_render"
            if is_sphere_goal(goal) and source:
                try:
                    r["sphere_plan"] = propose_360_assembly(source, goal=goal)
                    r["next_action"] = "review_then_sphere_render"
                except Exception as exc:
                    from kinocut.errors import MCPVideoError
                    from kinocut.validation_errors import reason

                    logger.warning("360 assembly plan not attached: %s", exc)
                    r["sphere_plan_error"] = (
                        exc.to_dict() if isinstance(exc, MCPVideoError) else {"message": reason(exc)}
                    )
        _out(r, j, lambda res: f"{res['verb']} → {res['next_action']} via {res['compat_tools']}")

    def _broll(a: Any, j: bool) -> None:
        from kinocut.intent import propose_broll

        segments = load_json_artifact(a.segments_json, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
        proposals = propose_broll(segments, max_proposals=a.max_proposals)
        r = {
            "artifact_kind": "broll_proposals",
            "apply_policy": "human_review_required",
            "proposal_count": len(proposals),
            "proposals": [p.to_dict() for p in proposals],
        }
        _out(r, j, lambda res: f"{res['proposal_count']} b-roll proposals (review required)")

    def _translate(a: Any, j: bool) -> None:
        from kinocut.intent import translate_caption_file

        result = translate_caption_file(
            a.input,
            a.output,
            source_lang=a.source_lang,
            target_lang=a.target_lang,
        )
        _out(result.to_dict(), j, _translate_summary)

    def _coverage(a: Any, j: bool) -> None:
        from kinocut.intent import language_coverage_report

        r = language_coverage_report()
        _out(
            r,
            j,
            lambda res: " | ".join(
                f"{name}: {'ok' if meta['available'] else 'none'}" for name, meta in res["surfaces"].items()
            ),
        )

    runner.register("intent", _intent)
    runner.register("propose-broll", _broll)
    runner.register("translate-captions", _translate)
    runner.register("language-coverage", _coverage)


def _register_review_commands(runner: CommandRunner) -> None:
    """Register review-run, review-decide, qc-vision, and qc-narrative commands."""

    def _review_run(a: Any, j: bool) -> None:
        from kinocut.watching import run_review

        r = run_review(a.input).to_dict()
        _out(r, j, lambda res: f"review_run {res['verdict']} ({len(res['findings'])} findings)")

    def _review_decide(a: Any, j: bool) -> None:
        from kinocut.errors import MCPVideoError
        from kinocut.watching import decide_review

        run = load_json_artifact(a.review_run_json, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
        if not isinstance(run, dict):
            raise MCPVideoError(
                "Review artifact must be a JSON object.",
                error_type="validation_error",
                code="invalid_review_run",
            )
        if run.get("artifact_kind") == "360_assembly_plan":
            from kinocut.output_policy import output_operation
            from kinocut.te import decide_sphere_plan, render_sphere_plan

            r = decide_sphere_plan(run, a.decision)
            output = getattr(a, "output", None)
            if r.get("status") == "approved" and output:
                # Consent never narrows here: a command-local --overwrite only
                # widens the scope inherited from the global `kino --overwrite`
                # (established by main()); re-entering output_operation(False)
                # would discard that inherited consent. Private per-render
                # work roots keep internal files collision-free without any
                # overwrite consent at all.
                scope = output_operation(True) if getattr(a, "overwrite", False) else nullcontext()
                with scope:
                    r["sphere_render"] = render_sphere_plan(r, output)
            _out(r, j, lambda res: f"360 assembly status={res['status']}")
            return
        r = decide_review(run, a.decision, a.reason).to_dict()
        _out(r, j, lambda res: f"decision={res['decision']}")

    def _qc_vision(a: Any, j: bool) -> None:
        from kinocut.watching import run_vision_qc

        _out(run_vision_qc(a.input), j, lambda r: f"vision {r['verdict']}")

    def _qc_narrative(a: Any, j: bool) -> None:
        from kinocut.watching import run_narrative_qc

        _out(run_narrative_qc(a.input), j, lambda r: f"narrative {r['verdict']}")

    runner.register("review-run", _review_run)
    runner.register("review-decide", _review_decide)
    runner.register("qc-vision", _qc_vision)
    runner.register("qc-narrative", _qc_narrative)


def _register_te_project_commands(runner: CommandRunner) -> None:
    """Register init / estimate / brand / cutfile TE commands."""

    def _init(a: Any, j: bool) -> None:
        from kinocut.te.init_project import init_project

        r = init_project(a.path, name=a.name, with_cutfile=not a.no_cutfile)
        _out(r, j, lambda res: f"init → {res['path']}")

    def _estimate(a: Any, j: bool) -> None:
        from kinocut.te import estimate_operation

        r = estimate_operation(a.operation, duration_seconds=a.duration, complexity=a.complexity)
        _out(r, j, lambda res: f"{res['operation']}: ~{res['estimated_wall_seconds']}s wall")

    def _brand(a: Any, j: bool) -> None:
        from kinocut.te import BrandKit, load_brand_kit, save_brand_kit

        if a.action == "save":
            r = save_brand_kit(
                a.path,
                BrandKit(name=a.name, primary_color=a.primary, accent_color=a.accent),
            )
        else:
            r = {"artifact_kind": "brand_kit", **load_brand_kit(a.path).to_dict()}
        _out(r, j, lambda res: f"brand_kit {res.get('name')}")

    def _cutfile(a: Any, j: bool) -> None:
        from kinocut.te import load_cutfile

        r = load_cutfile(a.path).to_dict()
        _out(r, j, lambda res: f"cutfile ok name={res['name']} ops={len(res['ops'])}")

    def _cutfile_render(a: Any, j: bool) -> None:
        from kinocut.te import render_cutfile

        r = render_cutfile(
            a.path,
            output_path=a.output,
            save_receipt=a.receipt,
            keep_intermediates=bool(a.keep_intermediates),
            allow_external_producers=a.allow_external_producers,
        )
        _out(r, j, lambda res: f"cutfile render → {res.get('output_path')}")

    runner.register("init", _init)
    runner.register("estimate", _estimate)
    runner.register("brand-kit", _brand)
    runner.register("cutfile-validate", _cutfile)
    runner.register("cutfile-render", _cutfile_render)


def _register_te_review_commands(runner: CommandRunner) -> None:
    """Register metric-qc / mutations / publish / hooks / seek TE commands."""

    def _metric_qc(a: Any, j: bool) -> None:
        from kinocut.watching import run_metric_qc

        findings = run_metric_qc(
            a.input,
            min_duration_seconds=a.min_duration,
            max_black_ratio=a.max_black_ratio,
        )
        r = {
            "artifact_kind": "metric_qc",
            "finding_count": len(findings),
            "findings": [f.to_dict() for f in findings],
            "fail_count": sum(1 for f in findings if f.severity == "fail"),
        }
        _out(r, j, lambda res: f"metric_qc fails={res['fail_count']}")

    def _mutations(a: Any, j: bool) -> None:
        from kinocut.watching import propose_mutations_from_findings

        findings = load_json_artifact(a.findings_json, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
        props = propose_mutations_from_findings(findings)
        r = {
            "artifact_kind": "proposed_mutations",
            "apply_policy": "human_review_required",
            "mutation_count": len(props),
            "mutations": [p.to_dict() for p in props],
        }
        _out(r, j, lambda res: f"{res['mutation_count']} proposed mutations")

    def _publish(a: Any, j: bool) -> None:
        from kinocut.te import validate_publish_spec

        r = validate_publish_spec(a.platform, duration_seconds=a.duration, height=a.height, width=a.width)
        _out(r, j, lambda res: f"{res['platform']} {res['verdict']}")
        # The report is printed above; a failed gate must still fail the shell command.
        if r["blocked"]:
            raise SystemExit(1)

    def _hooks(a: Any, j: bool) -> None:
        from kinocut.te import generate_hook_candidates

        r = generate_hook_candidates(a.topic, count=a.count, language=a.language)
        _out(r, j, lambda res: f"{len(res['titles'])} hook candidates")

    def _seek(a: Any, j: bool) -> None:
        from kinocut.te import frame_to_timestamp, timestamp_to_frame

        if a.frame is not None:
            r = frame_to_timestamp(a.frame, a.fps)
        else:
            r = timestamp_to_frame(float(a.seconds or 0), a.fps)
        _out(r, j, lambda res: f"frame={res['frame']} t={res['seconds']}")

    runner.register("metric-qc", _metric_qc)
    runner.register("propose-mutations", _mutations)
    runner.register("publish-validate", _publish)
    runner.register("hook-candidates", _hooks)
    runner.register("seek-frame", _seek)


def _register_te_commands(runner: CommandRunner) -> None:
    """Register TE QoL CLI commands (project + review surfaces)."""
    _register_te_project_commands(runner)
    _register_te_review_commands(runner)


def _register_multiplier_commands(runner: CommandRunner) -> None:
    """Register otio-export, otio-import, review-ui, and edit-session commands."""

    def _otio_export(a: Any, j: bool) -> None:
        from kinocut.multipliers import export_otio_json

        timeline = load_json_artifact(a.timeline_json, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
        r = export_otio_json(timeline, a.output)
        _out(r, j, lambda res: f"otio → {res['path']}")

    def _otio_import(a: Any, j: bool) -> None:
        from kinocut.multipliers import import_otio_json

        r = import_otio_json(a.path)
        _out(r, j, lambda res: f"timeline {res['timeline_id']} nodes={len(res['nodes'])}")

    def _review_ui(a: Any, j: bool) -> None:
        from kinocut.errors import MCPVideoError
        from kinocut.multipliers import write_review_surface
        from kinocut.omarchy_native import latest_recording
        from kinocut.review_open import clear_media, forget_page, link_media, open_page, review_dir

        media = getattr(a, "media", None)
        if getattr(a, "latest_recording", False):
            if media:
                raise MCPVideoError(
                    "--media and --latest-recording cannot go together",
                    error_type="validation_error",
                    code="invalid_parameter",
                )
            if (latest := latest_recording()) is None:
                raise MCPVideoError("No screen recording found", error_type="validation_error", code="no_recording")
            media = str(latest)
        # The bay Kinocut keeps for itself, and any bay a person asked to open, is rewritten on every launch.
        reopen = a.output_dir is None or getattr(a, "open", False)
        bay = Path(a.output_dir) if a.output_dir else review_dir()
        if reopen:
            forget_page(bay)
        r = write_review_surface(str(bay))
        if media:
            r["media"] = link_media(bay, media)
        elif reopen:
            clear_media(bay)
        if getattr(a, "open", False):
            r["browser"] = open_page(r["html_path"], (r.get("media") or {}).get("name"))

        def _text(res: dict[str, Any]) -> str:
            text = f"review ui → {res['html_path']}"
            if res.get("media"):
                text += f" · media → {res['media']['path']}"
            if (res.get("browser") or {}).get("opened"):
                text += " · opened in the browser"
            return text

        _out(r, j, _text)

    def _session(a: Any, j: bool) -> None:
        from kinocut.te import session_close, session_open, session_step

        if a.action == "open":
            r = session_open(a.path, a.goal)
        elif a.action == "close":
            r = session_close(a.path, write_receipt=not a.no_receipt)
        else:
            r = session_step(a.path, action=a.step_action, score=a.score)
        _out(r, j, lambda res: f"session improvement={res.get('measured_improvement')}")

    runner.register("otio-export", _otio_export)
    runner.register("otio-import", _otio_import)
    runner.register("review-ui", _review_ui)
    runner.register("edit-session", _session)
