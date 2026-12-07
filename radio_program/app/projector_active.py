from datetime import datetime, timedelta

from app.models_upcoming import UpcomingEntry
from app.projector_entries import (
    DEFAULT_PODCAST_DURATION_SEC,
    MIN_REMAINING_SEC,
    ActiveSnapshot,
    EntryContext,
    ProjectionInput,
    SimState,
    build_entry,
    clamp_end,
    file_duration,
)
from app.projector_time import (
    next_any_slot_start,
    next_interrupt_time,
    next_preempt_start,
)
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


def _active_podcast_in_win(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
    natural_end: datetime,
) -> tuple[datetime, bool]:
    """Compute end time when active podcast is still before window_end."""
    pre = next_preempt_start(inp.program.slots, inp.now, match, state.skipped)
    if pre is not None and pre < natural_end:
        return pre, True
    cap_end = match.window_end + timedelta(seconds=inp.overrun_cap_sec)
    state.skipped.add(match.instance_key)
    return clamp_end(natural_end, cap_end)


def _active_podcast_end(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
    bounds: tuple[datetime, float],
) -> tuple[datetime, bool]:
    """Compute end time for active podcast slot honoring overrun cap."""
    natural_end, overrun_elapsed = bounds
    if not match.slot.end_on_episode_conclude:
        return clamp_end(natural_end, _active_boundary(inp, state, match))
    if inp.now < match.window_end:
        return _active_podcast_in_win(inp, state, match, natural_end)
    rem_cap = max(0.0, inp.overrun_cap_sec - overrun_elapsed)
    state.skipped.add(match.instance_key)
    return clamp_end(natural_end, inp.now + timedelta(seconds=rem_cap))


def _resolve_active_podcast(
    inp: ProjectionInput,
    state: SimState,
    snap: ActiveSnapshot,
    total_dur: float | None,
) -> tuple[datetime | None, bool]:
    """Resolve ends_at for an actively playing podcast slot."""
    _record_active_ep(state, snap)
    rem = max(
        MIN_REMAINING_SEC,
        (total_dur or DEFAULT_PODCAST_DURATION_SEC) - snap.elapsed_sec,
    )
    nat = inp.now + timedelta(seconds=rem)
    match = snap.plan.details.slot_match
    assert match is not None
    return _active_podcast_end(
        inp, state, match, (nat, snap.overrun_elapsed_sec)
    )


def _resolve_non_podcast_end(
    inp: ProjectionInput,
    state: SimState,
    snap: ActiveSnapshot,
    total_dur: float | None,
) -> tuple[datetime | None, bool]:
    """Resolve ends_at for currently active file, radio, or non-slot item."""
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
    match = snap.plan.details.slot_match
    total_dur, _ = _active_duration(inp, snap)
    if match is not None and snap.plan.source.type == "podcast":
        return _resolve_active_podcast(inp, state, snap, total_dur)
    return _resolve_non_podcast_end(inp, state, snap, total_dur)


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
