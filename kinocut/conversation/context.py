"""Session context for voice editing (V01 contract section 5): references, time mapping, snapshot.

``that cut`` / ``this cut`` resolve to the single active cut; an explicit label resolves only
while that cut is active. Edited-video times are mapped against the revision named when the turn
was accepted. With at most one removal there is one junction: an edited frame index that lands
exactly on the junction has two source boundaries, so the mapping asks instead of guessing.
Playback never changes the default domain (original).
"""

from __future__ import annotations

from typing import Literal

from kinocut.contracts.conversation import (
    ActiveCut,
    Clarification,
    FrameRange,
    JobSnapshot,
    PreviewState,
    SessionSnapshot,
    SourceIdentity,
)
from kinocut.projectstore.conversation import SessionState

_AMBIGUOUS = "ambiguous_reference"
_JUNCTION = "ambiguous_junction"
_THAT_CUT = frozenset({"", "that cut", "this cut", "it", "the cut", "that", "this", "current cut"})


def resolve_cut_ref(active: ActiveCut | None, ref: str | None) -> Literal["none", "match"] | str:
    """``match`` when ``ref`` names the active cut, ``none`` when nothing is active, else a reason code.

    The caller turns a reason code into a focused clarification: an unknown reference is never
    silently re-pointed at the active cut.
    """
    if active is None:
        return "none" if ref in (None, "") or str(ref).strip().lower() in _THAT_CUT else _AMBIGUOUS
    if ref in (None, "") or str(ref).strip().lower() in _THAT_CUT:
        return "match"
    lowered = str(ref).strip().lower()
    if lowered in {active.cut_id.lower(), active.label.lower(), active.label.lower().removeprefix("cut ")}:
        return "match"
    return _AMBIGUOUS


def map_edited_to_original(range_edited: FrameRange, active: ActiveCut | None, frame_count: int) -> FrameRange | str:
    """Map an edited-time range to original source frames, or return ``ambiguous_junction``.

    With the active removal ``[cs, ce)`` every edited frame ``e >= cs`` is source frame
    ``e + (ce - cs)``. An endpoint that lands exactly on the junction frame could mean either
    boundary, so it is refused with the junction code; a range that spans the junction becomes one
    contiguous original removal that contains the old one (never two removals).
    """
    if active is None:
        return range_edited
    cut_start, cut_end = active.range.start_frame, active.range.end_frame
    removed = cut_end - cut_start
    if range_edited.start_frame == cut_start or range_edited.end_frame == cut_start:
        return _JUNCTION
    start = range_edited.start_frame + (removed if range_edited.start_frame > cut_start else 0)
    end = range_edited.end_frame + (removed if range_edited.end_frame > cut_start else 0)
    if end > frame_count:
        return "range_beyond_source"
    return FrameRange(start_frame=start, end_frame=end)


def active_cut(state: SessionState) -> ActiveCut | None:
    """The single active removal as the snapshot reports it (``None`` when no cut is active)."""
    entry = state.active_cut()
    if entry is None or entry.cut_id is None:
        return None
    start, end = entry.ranges_frames[0]
    return ActiveCut(cut_id=entry.cut_id, label=entry.label, range=FrameRange(start_frame=start, end_frame=end))  # type: ignore[arg-type]


def snapshot(
    *,
    session_id: str,
    source: SourceIdentity,
    state: SessionState,
    head_revision_id: str | None,
    head_revision_number: int,
    time_domain: str = "original",
    selection: FrameRange | None = None,
    clarification: Clarification | None = None,
    preview: PreviewState | None = None,
    jobs: tuple[JobSnapshot, ...] = (),
) -> SessionSnapshot:
    """Build the authoritative snapshot from reconstructed state; no field is invented.

    ``preview`` is the preview package's verdict for the current revision (``current``, ``preparing``
    or visibly ``stale``); the snapshot never fills one in on its own.
    """
    return SessionSnapshot(
        session_id=session_id,
        epoch=state.epoch,
        source=source,
        revision_id=head_revision_id,
        revision_number=head_revision_number,
        active_cut=active_cut(state),
        can_undo=state.can_undo,
        can_redo=state.can_redo,
        time_domain=time_domain,  # type: ignore[arg-type]
        selection=selection,
        active_clarification=clarification,
        preview=preview,
        running_jobs=jobs,
    )


__all__ = ["active_cut", "map_edited_to_original", "resolve_cut_ref", "snapshot"]
