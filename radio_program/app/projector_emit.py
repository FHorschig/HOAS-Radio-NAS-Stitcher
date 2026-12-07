from datetime import datetime, timedelta
from pathlib import Path

from app.projector_entries import (
    EntryContext,
    ProjectionData,
    ProjectionInput,
    SimState,
    build_entry,
    clamp_end,
    episode_duration,
    file_duration,
)
from app.projector_time import next_interrupt_time, next_preempt_start
from app.scheduler import EpisodeInfo, SlotMatch


def _next_deck_item(
    state: SimState,
    data: ProjectionData,
    source_id: str,
) -> tuple[str, int] | None:
    """Return (file_path, deck_index) from peeked_decks or None if empty."""
    deck = data.peeked_decks.get(source_id, [])
    idx = state.deck_offsets.get(source_id, 0)
    if idx >= len(deck):
        return None
    state.deck_offsets[source_id] = idx + 1
    return deck[idx], idx


def _append_file_entry(
    state: SimState,
    ctx: EntryContext,
    picked: tuple[str, int],
    flags: tuple[bool, bool],
) -> bool:
    """Append constructed file UpcomingEntry and advance cursor."""
    file_path, deck_idx = picked
    estimated, truncated = flags
    entry = build_entry(
        ctx, Path(file_path).stem, estimated=estimated, truncated=truncated
    ).model_copy(
        update={
            "file_path": file_path,
            "deck_index": deck_idx,
            "can_reorder": True,
            "can_remove": True,
        }
    )
    state.items.append(entry)
    assert ctx.ends_at is not None
    state.cursor = ctx.ends_at
    return True


def emit_file(
    state: SimState,
    data: ProjectionData,
    ctx: EntryContext,
    boundary: datetime | None,
) -> bool:
    """Append next file track from peeked_decks and advance cursor."""
    picked = _next_deck_item(state, data, ctx.source.id)
    if picked is None:
        return False
    dur, estimated = file_duration(data, picked[0])
    ends_at, truncated = clamp_end(
        ctx.starts_at + timedelta(seconds=dur), boundary
    )
    if ends_at <= state.cursor:
        return False
    ectx = EntryContext(
        ctx.starts_at, ends_at, ctx.source, ctx.slot_match, ctx.on_fallback
    )
    return _append_file_entry(state, ectx, picked, (estimated, truncated))


def _podcast_slot_bounds(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
    natural_end: datetime,
) -> tuple[datetime, bool]:
    """Compute end timestamp and truncation for a podcast slot entry."""
    if not match.slot.end_on_episode_conclude:
        limit = next_interrupt_time(
            inp.program.slots, state.cursor, match, state.skipped
        )
        return clamp_end(natural_end, limit)
    preempt = next_preempt_start(
        inp.program.slots, state.cursor, match, state.skipped
    )
    if preempt is not None and preempt < natural_end:
        return preempt, True
    cap_end = match.window_end + timedelta(seconds=inp.overrun_cap_sec)
    state.skipped.add(match.instance_key)
    return clamp_end(natural_end, cap_end)


def _append_podcast_entry(
    state: SimState,
    ctx: EntryContext,
    ep: EpisodeInfo,
    flags: tuple[bool, bool],
) -> bool:
    """Append constructed podcast UpcomingEntry and advance cursor."""
    estimated, truncated = flags
    entry = build_entry(
        ctx, ep.title, estimated=estimated, truncated=truncated
    ).model_copy(update={"episode_guid": ep.guid})
    state.items.append(entry)
    assert ctx.ends_at is not None
    state.cursor = ctx.ends_at
    return True


def emit_podcast(
    inp: ProjectionInput,
    state: SimState,
    ctx: EntryContext,
    ep: EpisodeInfo,
    boundary: datetime | None,
) -> bool:
    """Append next podcast episode entry and advance cursor."""
    state.played_guids.setdefault(ctx.source.id, set()).add(ep.guid)
    dur, estimated = episode_duration(ep)
    nat_end = ctx.starts_at + timedelta(seconds=dur)
    ends_at, truncated = (
        _podcast_slot_bounds(inp, state, ctx.slot_match, nat_end)
        if ctx.slot_match is not None
        else clamp_end(nat_end, boundary)
    )
    if ends_at <= state.cursor:
        return False
    ectx = EntryContext(
        ctx.starts_at, ends_at, ctx.source, ctx.slot_match, ctx.on_fallback
    )
    return _append_podcast_entry(state, ectx, ep, (estimated, truncated))


def emit_radio(state: SimState, ctx: EntryContext) -> bool:
    """Append continuous radio block and advance cursor if bounded."""
    if ctx.ends_at is not None and ctx.ends_at <= state.cursor:
        return False
    state.items.append(build_entry(ctx, ctx.source.name))
    if ctx.ends_at is not None:
        state.cursor = ctx.ends_at
    return True
