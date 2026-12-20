from datetime import datetime, timedelta

from app.models_upcoming import UpcomingEntry
from app.projector_emit import compute_slot_item_end
from app.projector_entries import (
    DEFAULT_PODCAST_DURATION_SEC,
    DEFAULT_TRACK_DURATION_SEC,
    MIN_REMAINING_SEC,
    ActiveSnapshot,
    EntryContext,
    ProjectionInput,
    SimState,
    build_entry,
    clamp_end,
    file_duration,
)
from app.projector_time import next_any_slot_start, next_interrupt_time
from app.scheduler import SlotMatch


def _active_duration(
    inp: ProjectionInput,
    snap: ActiveSnapshot,
) -> tuple[float | None, bool]:
    """Resolve total expected duration for currently playing item."""
    if snap.duration_sec is not None and snap.duration_sec > 0:
        return snap.duration_sec, False
    plan = snap.plan
    if plan.source.type == "file" and plan.details.file_path is not None:
        return file_duration(inp.data, plan.details.file_path)
    if plan.source.type == "podcast":
        return DEFAULT_PODCAST_DURATION_SEC, True
    return None, False


def _active_boundary(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch | None,
) -> datetime | None:
    """Compute next interrupting schedule boundary for active playback."""
    if match is None:
        return next_any_slot_start(inp.program.slots, inp.now, state.skipped)
    return next_interrupt_time(inp.program.slots, inp.now, match, state.skipped)


def _resolve_active_slot_item(
    inp: ProjectionInput,
    state: SimState,
    snap: ActiveSnapshot,
    total_dur: float | None,
) -> tuple[datetime | None, bool]:
    """Resolve ends_at for an active file or podcast inside a slot."""
    _record_active_ep(state, snap)
    fallback = (
        DEFAULT_PODCAST_DURATION_SEC
        if snap.plan.source.type == "podcast"
        else DEFAULT_TRACK_DURATION_SEC
    )
    rem = max(MIN_REMAINING_SEC, (total_dur or fallback) - snap.elapsed_sec)
    nat = inp.now + timedelta(seconds=rem)
    match = snap.plan.details.slot_match
    assert match is not None
    bounds = (inp.now, nat, snap.overrun_elapsed_sec)
    return compute_slot_item_end(inp, state, match, snap.plan.source, bounds)


def _resolve_non_slot_or_radio(
    inp: ProjectionInput,
    state: SimState,
    snap: ActiveSnapshot,
    total_dur: float | None,
) -> tuple[datetime | None, bool]:
    """Resolve ends_at for active radio, fallback, manual, or default item."""
    match = snap.plan.details.slot_match
    boundary = (
        inp.now + timedelta(seconds=MIN_REMAINING_SEC)
        if match is not None and inp.now >= match.window_end
        else _active_boundary(inp, state, match)
    )
    if total_dur is None:
        return boundary, False
    rem = max(MIN_REMAINING_SEC, total_dur - snap.elapsed_sec)
    return clamp_end(inp.now + timedelta(seconds=rem), boundary)


def _resolve_active_end(
    inp: ProjectionInput,
    state: SimState,
    snap: ActiveSnapshot,
) -> tuple[datetime | None, bool]:
    """Compute ends_at and truncated flag for active playback."""
    det = snap.plan.details
    total_dur, _ = _active_duration(inp, snap)
    if (
        det.slot_match is not None
        and not det.on_fallback
        and not det.is_manual
        and snap.plan.source.type in ("podcast", "file")
    ):
        return _resolve_active_slot_item(inp, state, snap, total_dur)
    return _resolve_non_slot_or_radio(inp, state, snap, total_dur)


def _record_active_ep(state: SimState, snap: ActiveSnapshot) -> None:
    """Record active podcast episode GUID in simulated played set."""
    ep = snap.plan.details.episode
    if ep is not None:
        state.played_guids.setdefault(snap.plan.source.id, set()).add(ep.guid)


def build_active_entry(
    inp: ProjectionInput,
    state: SimState,
    snap: ActiveSnapshot,
) -> UpcomingEntry:
    """Create UpcomingEntry representing live current playback."""
    _, estimated = _active_duration(inp, snap)
    ends_at, truncated = _resolve_active_end(inp, state, snap)
    det = snap.plan.details
    starts_at = inp.now - timedelta(seconds=max(0.0, snap.elapsed_sec))
    ctx = EntryContext(
        starts_at, ends_at, snap.plan.source, det.slot_match, det.on_fallback
    )
    base = build_entry(
        ctx, snap.plan.title, estimated=estimated, truncated=truncated
    )
    return base.model_copy(
        update={
            "is_current": True,
            "file_path": det.file_path,
            "episode_guid": det.episode.guid if det.episode else None,
        }
    )
