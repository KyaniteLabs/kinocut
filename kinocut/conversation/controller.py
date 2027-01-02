"""Conversation controller (V01 contract sections 3-5): the model proposes, this validates, the kernel executes.

The controller owns no media engine. It turns a validated :class:`EditProposal` into one journalled
command (:mod:`kinocut.projectstore.conversation`), maps edited-time references against the
revision the turn named, asks a focused clarification instead of guessing, and rebuilds the
authoritative snapshot from the journal on every call. Deterministic control verbs (``undo``,
``redo``) are commands too; stop/help verbs never touch state.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from kinocut.contracts.export_receipt import ExportReceipt
from kinocut.contracts.conversation import (
    Clarification,
    CommandReceipt,
    EditProposal,
    FrameRange,
    PreviewRecord,
    SessionSnapshot,
    SourceIdentity,
    TurnEnvelope,
    TurnResult,
)
from kinocut.projectstore import create_edit_project
from kinocut.projectstore import conversation as journal
from kinocut.projectstore.conversation import CommandRejected
from kinocut.projectstore import render_jobs
from kinocut.projectstore.store import Project

from . import context, exports, previews
from .compiler import compile_removal, job_snapshot, render_removal, unsupported_properties

MAX_CLARIFICATIONS_PER_REQUEST = 2
MAX_CLARIFICATIONS_PER_EPISODE = 3
_MUTATING = {"set_removal", "adjust_removal", "clear_removal"}
_CONTROL = {"undo", "redo"}


class ConversationController:
    """One voice-editing session over one imported clip and one kernel edit project."""

    def __init__(
        self,
        project: Project,
        *,
        session_id: str,
        source: SourceIdentity,
        edit_project_id: str | None = None,
        strict_profile: bool = True,
    ) -> None:
        self.project = project
        self.strict_profile = strict_profile
        self.unsupported_properties = unsupported_properties(source)
        self.session_id = session_id
        self.source = source
        self.edit_project_id = (
            edit_project_id or create_edit_project(project, created_by=journal.CREATED_BY).edit_project_id
        )
        journal.start_session(project, self.edit_project_id)
        self._request_clarifications = 0
        self._episode_clarifications = 0
        self._active_clarification: Clarification | None = None
        self._jobs: tuple[Any, ...] = ()

    # -- reads ---------------------------------------------------------------------------------------

    def get_state(self, *, selection: FrameRange | None = None, time_domain: str = "original") -> SessionSnapshot:
        entries = journal.read_journal(self.project, self.session_id)
        state = journal.session_state(self.project, self.session_id, entries=entries)
        head = journal.head_revision(self.project, self.edit_project_id)
        preview_records = previews.records(self.project, self.session_id)
        return context.snapshot(
            session_id=self.session_id,
            source=self.source,
            state=state,
            head_revision_id=head,
            head_revision_number=self._head_number(),
            time_domain=time_domain,
            selection=selection,
            clarification=self._active_clarification,
            preview=previews.current_from_records(
                preview_records, revision_id=head, ranges_frames=self._active_ranges(state)
            ),
            jobs=self._jobs_snapshot(entries, preview_records),
        )

    def _jobs_snapshot(self, entries: Any, preview_records: Any) -> tuple[Any, ...]:
        """Every job the session can see: in-memory renders plus the durable artifact jobs of this session."""
        heads = render_jobs.job_heads(self.project)  # one read for every job the session can see
        seen = {job.job_id for job in self._jobs}
        snapshots = [job_snapshot(heads.get(job.job_id, job)) for job in self._jobs]
        latest: dict[str, Any] = {}
        for entry in entries:
            latest[entry.command_id] = entry
        for entry in latest.values():
            if entry.kind == "export" and entry.status == journal.CommandStatus.COMMITTED:
                job = heads.get(exports.job_id_for(self.session_id, entry.command_id))
                if job is not None and job.job_id not in seen:
                    snapshots.append(job_snapshot(job, kind="export"))
                    seen.add(job.job_id)
        for record in preview_records:
            job = heads.get(previews.render_job_id_for(record.preview_id))
            if job is not None and job.job_id not in seen:
                snapshots.append(job_snapshot(job, kind="preview"))
                seen.add(job.job_id)
        return tuple(snapshots)

    @staticmethod
    def _active_ranges(state: journal.SessionState) -> tuple[tuple[int, int], ...]:
        active = state.active_cut()
        return active.ranges_frames if active is not None else ()

    def _head_number(self) -> int:
        head = journal.head_revision(self.project, self.edit_project_id)
        revision = journal.revision_by_id(self.project, head) if head else None
        return revision.revision_number if revision else 0

    # -- turns ---------------------------------------------------------------------------------------

    def submit_turn(self, envelope: TurnEnvelope, proposal: EditProposal | dict[str, Any] | None) -> TurnResult:
        """Interpret one turn: a proposal becomes a command, an ambiguity a clarification, nothing else mutates."""
        if envelope.session_id != self.session_id:
            raise CommandRejected("source_changed", "the envelope belongs to another session")
        if isinstance(proposal, dict):
            try:
                proposal = EditProposal(**proposal)
            except ValidationError as exc:
                return self._unsupported(
                    envelope,
                    f"the proposal is not a typed operation of this contract: {exc.error_count()} field error(s)",
                )
        if proposal is None:
            return TurnResult(
                turn_ref=envelope.turn_ref,
                outcome="unsupported",
                snapshot=self.get_state(),
                message="no operation was proposed",
            )
        if proposal.turn_ref != envelope.turn_ref:
            return self._unsupported(envelope, "the proposal names another turn")
        if proposal.operation in {"request_preview", "export"}:
            return self._artifact_turn(envelope, proposal)
        args, clarification = self._args_for(envelope, proposal)
        if clarification is not None:
            return self._clarify(envelope, clarification)
        if self.strict_profile and self.unsupported_properties:
            receipt = journal.reject_command(
                self.project,
                session_id=self.session_id,
                edit_project_id=self.edit_project_id,
                kind=proposal.operation,
                args=args,
                epoch=envelope.epoch,
                command_id=envelope.command_id,
                base_revision_id=envelope.base_revision_id,
                code="unsupported_property",
                message="; ".join(self.unsupported_properties),
            )
            return TurnResult(
                turn_ref=envelope.turn_ref,
                outcome="unsupported",
                snapshot=self.get_state(),
                receipt=receipt,
                message=receipt.message,
            )
        receipt = journal.submit_command(
            self.project,
            session_id=self.session_id,
            edit_project_id=self.edit_project_id,
            source=self.source,
            kind=proposal.operation,
            args=args,
            epoch=envelope.epoch,
            command_id=envelope.command_id,
            base_revision_id=envelope.base_revision_id,
        )
        self._request_clarifications = 0
        if receipt.outcome == "committed":
            self._active_clarification = None  # the question was answered by a committed edit
        return TurnResult(
            turn_ref=envelope.turn_ref,
            outcome="proposal" if receipt.outcome == "committed" else "error",
            snapshot=self.get_state(),
            receipt=receipt,
            message=receipt.message,
        )

    def control(self, envelope: TurnEnvelope, verb: str, *, cut_ref: str | None = None) -> TurnResult:
        """Deterministic control verbs: ``undo`` and ``redo`` commit; stop/help verbs only report."""
        if envelope.session_id != self.session_id:
            raise CommandRejected("source_changed", "the envelope belongs to another session")
        if verb in {"stop_talking", "stop_playback", "help", "use_original_times"}:
            return TurnResult(
                turn_ref=envelope.turn_ref, outcome="control_result", snapshot=self.get_state(), message=verb
            )
        if verb not in _CONTROL:
            return self._unsupported(envelope, f"{verb} is not a control verb of this build")
        receipt = journal.submit_command(
            self.project,
            session_id=self.session_id,
            edit_project_id=self.edit_project_id,
            source=self.source,
            kind=verb,
            args={"cut_ref": cut_ref} if cut_ref else {},
            epoch=envelope.epoch,
            command_id=envelope.command_id,
            base_revision_id=envelope.base_revision_id,
        )
        return TurnResult(
            turn_ref=envelope.turn_ref,
            outcome="control_result" if receipt.outcome == "committed" else "error",
            snapshot=self.get_state(),
            receipt=receipt,
            message=receipt.message,
        )

    def resolve_clarification(self, envelope: TurnEnvelope, proposal: EditProposal | dict[str, Any]) -> TurnResult:
        """Answer the active clarification with a typed proposal (cap: 2 per request, 3 per episode)."""
        if self._active_clarification is None:
            return self._unsupported(envelope, "there is no open clarification to answer")
        return self.submit_turn(envelope, proposal)

    def clarify(
        self, envelope: TurnEnvelope, reason: str, question: str, options: list[str] | None = None
    ) -> TurnResult:
        """Ask a clarification found before any proposal exists (surface grammar), under the same caps."""
        if envelope.session_id != self.session_id:
            raise CommandRejected("source_changed", "the envelope belongs to another session")
        return self._clarify(envelope, self._question(reason, question, options))

    def interrupt(self, *, epoch: int, command_id: str) -> CommandReceipt:
        """A new interpretive turn supersedes earlier ones: lower epochs can no longer commit."""
        self._active_clarification = None
        self._request_clarifications = 0
        return journal.advance_epoch(
            self.project, self.session_id, self.edit_project_id, epoch=epoch, command_id=command_id
        )

    def render(self, *, command_id: str) -> CommandReceipt:
        """Queue the kernel render of the current revision's removal (the compiled cut)."""
        state = journal.session_state(self.project, self.session_id)
        active = state.active_cut()
        head = journal.head_revision(self.project, self.edit_project_id)
        if active is None or head is None:
            raise CommandRejected("unknown_cut", "there is no active cut to render")
        plan = compile_removal(self.source, active.ranges_frames)
        job = render_removal(self.project, self.edit_project_id, head, plan)
        self._jobs = (*self._jobs[-3:], job)
        entry = journal.latest_commands(self.project, self.session_id).get(active.command_id)
        if entry is None:
            raise CommandRejected("commit_failed", "the active cut has no journal entry")
        return journal.receipt_for(self.project, entry, "render queued").model_copy(update={"job_id": job.job_id})

    def reconcile(self) -> list[CommandReceipt]:
        """Reconcile unfinished journal entries after a crash (exactly-once completion)."""
        return journal.reconcile_session(self.project, self.edit_project_id, self.session_id)

    # -- previews and exports (V04): bound requests, never mutating ---------------------------------

    def _artifact_turn(self, envelope: TurnEnvelope, proposal: EditProposal) -> TurnResult:
        """A preview or export request is journalled as a bound authorization; the revision never changes."""
        if proposal.operation == "request_preview":
            ticket = previews.request(
                self,
                command_id=envelope.command_id,
                epoch=envelope.epoch,
                base_revision_id=envelope.base_revision_id,
                domain=proposal.preview_domain or "edited",
            )
            receipt = ticket.receipt
            message = receipt.message or ("preview requested" if ticket.record else "preview request refused")
        else:
            ticket = exports.authorize(
                self,
                command_id=envelope.command_id,
                epoch=envelope.epoch,
                base_revision_id=envelope.base_revision_id,
                preview_identity=proposal.preview_identity,
            )
            receipt = ticket.receipt
            message = receipt.message
        return TurnResult(
            turn_ref=envelope.turn_ref,
            outcome="proposal" if receipt.outcome == "committed" else "error",
            snapshot=self.get_state(),
            receipt=receipt,
            message=message[:512],
        )

    def prepare_preview(self, preview_id: str) -> PreviewRecord:
        """Produce the media of a bound preview request (the adapter runs this off the turn path)."""
        return previews.prepare(self.project, preview_id, source=self.source)

    def export_status(self, command_id: str, *, current_revision_id: str | None = None) -> exports.ExportStatus | None:
        """The observed state of one export authorization (job head + receipt head), or ``None``."""
        auth = exports.authorization_for(self, command_id)
        if auth is None:
            return None
        current = current_revision_id or journal.head_revision(self.project, self.edit_project_id)
        return exports.status(self.project, auth, current_revision_id=current)

    def cancel_export(self, command_id: str) -> exports.ExportStatus:
        """Cancel an export's job through the kernel; the observed outcome is reported, never assumed."""
        auth = exports.authorization_for(self, command_id)
        if auth is None:
            raise CommandRejected("nothing_to_export", "there is no export authorization of that command")
        exports.cancel(self.project, auth)
        return self.export_status(command_id)  # type: ignore[return-value]

    def finish_export(self, command_id: str, *, destination: str, source_path: str | None = None) -> ExportReceipt:
        """Encode, verify and publish an authorized export to ``destination`` (raises ``ExportError``)."""
        auth = exports.authorization_for(self, command_id)
        if auth is None:
            raise CommandRejected("nothing_to_export", "there is no export authorization of that command")
        return exports.finish(self.project, auth, destination=destination, source=self.source, source_path=source_path)

    # -- proposal arguments ------------------------------------------------------------------------

    def _args_for(self, envelope: TurnEnvelope, proposal: EditProposal) -> tuple[dict[str, Any], Clarification | None]:
        state = journal.session_state(self.project, self.session_id)
        active = context.active_cut(state)
        if proposal.operation in {"adjust_removal", "clear_removal"}:
            verdict = context.resolve_cut_ref(active, proposal.cut_ref)
            if verdict == "none":
                return {}, self._question(
                    "ambiguous_reference", "There is no cut to change yet. Say which frames to remove."
                )
            if verdict == "ambiguous_reference":
                return {}, self._question("ambiguous_reference", "Which cut do you mean? There is one active cut.")
        if proposal.operation in {"set_removal", "adjust_removal"}:
            if proposal.operation == "set_removal":
                frames: FrameRange | str = proposal.range  # type: ignore[assignment]
            else:
                current = active.range if active is not None else FrameRange(start_frame=0, end_frame=1)
                try:
                    frames = FrameRange(
                        start_frame=proposal.start_frame if proposal.start_frame is not None else current.start_frame,
                        end_frame=proposal.end_frame if proposal.end_frame is not None else current.end_frame,
                    )
                except ValidationError:
                    # An adjustment that would invert or empty the cut is a conflict to ask about, never a crash.
                    return {}, self._question(
                        "conflicting_instructions",
                        "That would place the start after the end of the cut. Say where the start should be, before the current end.",
                    )
            if proposal.time_domain == "edited" or envelope.time_domain == "edited":
                mapped = context.map_edited_to_original(frames, active, self.source.frame_count)  # type: ignore[arg-type]
                if isinstance(mapped, str):
                    return {}, self._question(
                        mapped,
                        "That lands exactly on the cut junction. Do you mean the frame before or after the cut?",
                        ["before the cut", "after the cut"],
                    )
                frames = mapped
            return {"range": frames}, None
        return {}, None

    def _question(self, reason: str, text: str, options: list[str] | None = None) -> Clarification:
        self._request_clarifications += 1
        self._episode_clarifications += 1
        if (
            self._episode_clarifications > MAX_CLARIFICATIONS_PER_EPISODE
            or self._request_clarifications > MAX_CLARIFICATIONS_PER_REQUEST
        ):
            text = (
                "I could not resolve that after several tries. The last committed edit is unchanged; please rephrase."
            )
            reason = "stale_context"
            self._request_clarifications = 0
        self._active_clarification = Clarification(
            question_id=f"q:{self._episode_clarifications}",
            reason_code=reason,  # type: ignore[arg-type]
            question=text,
            options=tuple(options or ()),
            retry_allowance_remaining=max(0, MAX_CLARIFICATIONS_PER_EPISODE - self._episode_clarifications),
        )
        return self._active_clarification

    def _clarify(self, envelope: TurnEnvelope, clarification: Clarification) -> TurnResult:
        return TurnResult(
            turn_ref=envelope.turn_ref,
            outcome="clarification",
            snapshot=self.get_state(),
            clarification=clarification,
            message=clarification.question,
        )

    def _unsupported(self, envelope: TurnEnvelope, message: str) -> TurnResult:
        return TurnResult(
            turn_ref=envelope.turn_ref, outcome="unsupported", snapshot=self.get_state(), message=message[:512]
        )


__all__ = ["MAX_CLARIFICATIONS_PER_EPISODE", "MAX_CLARIFICATIONS_PER_REQUEST", "ConversationController"]
