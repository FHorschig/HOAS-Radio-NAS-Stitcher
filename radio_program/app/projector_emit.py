from datetime import datetime, timedelta
from pathlib import Path

from app.models import Source
from app.projector_entries import (
    EntryContext,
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
    inp: ProjectionInput,
    source_id: str,
) -> tuple[str, int] | None:
    """Return (file_path, deck_index) from peeked_decks or None if empty."""
    deck = inp.data.peeked_decks.get(source_id, [])
    idx = state.deck_offsets.get(source_id, 0)
    if idx >= len(deck):
        return None
    state.deck_offsets[source_id] = idx + 1
    return deck[idx], idx


def _apply_podcast_post_state(
    state: SimState, match: SlotMatch, source_id: str
) -> None:
    """Apply podcast fill mode to simulated slot state."""
    key = match.instance_key
    mode = match.slot.fill_mode_for(source_id)
    if mode == "end_early":
        state.skipped.add(key)
        state.consumed_slot_sources.pop(key, None)
    elif mode == "next_source":
        state.consumed_slot_sources.setdefault(key, set()).add(source_id)


def apply_post_item_slot_state(
    state: SimState,
    match: SlotMatch,
    source: Source,
    ends_at: datetime,
    truncated: bool,
) -> None:
    """Update simulated skipped/consumed state after a slot item finishes."""
    key = match.instance_key
    if ends_at >= match.window_end:
        state.skipped.add(key)
        state.consumed_slot_sources.pop(key, None)
        return
    if not truncated and source.type == "podcast":
        _apply_podcast_post_state(state, match, source.id)


def _soft_end_bounds(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
    bounds: tuple[datetime, datetime, float],
) -> tuple[datetime, bool]:
    """Compute end time when soft_end is enabled for a slot item."""
    start_dt, nat_end, overrun_elapsed = bounds
    if start_dt >= match.window_end:
        rem_cap = max(0.0, inp.overrun_cap_sec - overrun_elapsed)
        return clamp_end(nat_end, start_dt + timedelta(seconds=rem_cap))
    pre = next_preempt_start(inp.program.slots, start_dt, match, state.skipped)
    if pre is not None and pre < nat_end:
        return pre, True
    cap_end = match.window_end + timedelta(seconds=inp.overrun_cap_sec)
    return clamp_end(nat_end, cap_end)


def compute_slot_item_end(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
    source: Source,
    bounds: tuple[datetime, datetime, float],
) -> tuple[datetime, bool]:
    """Compute slot item end/truncation and apply post-item slot state."""
    start_dt, nat_end, _ = bounds
    if not match.slot.soft_end:
        limit = next_interrupt_time(
            inp.program.slots, start_dt, match, state.skipped
        )
        ends_at, truncated = clamp_end(nat_end, limit)
    else:
        ends_at, truncated = _soft_end_bounds(inp, state, match, bounds)
    apply_post_item_slot_state(state, match, source, ends_at, truncated)
    return ends_at, truncated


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
    inp: ProjectionInput,
    state: SimState,
    ctx: EntryContext,
    boundary: datetime | None,
) -> bool:
    """Append next file track from peeked_decks and advance cursor."""
    picked = _next_deck_item(state, inp, ctx.source.id)
    if picked is None:
        return False
    dur, estimated = file_duration(inp.data, picked[0])
    nat_end = ctx.starts_at + timedelta(seconds=dur)
    ends_at, truncated = (
        compute_slot_item_end(
            inp,
            state,
            ctx.slot_match,
            ctx.source,
            (ctx.starts_at, nat_end, 0.0),
        )
        if ctx.slot_match is not None and not ctx.on_fallback
        else clamp_end(nat_end, boundary)
    )
    if ends_at <= state.cursor:
        return False
    ectx = EntryContext(
        ctx.starts_at, ends_at, ctx.source, ctx.slot_match, ctx.on_fallback
    )
    return _append_file_entry(state, ectx, picked, (estimated, truncated))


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
        compute_slot_item_end(
            inp,
            state,
            ctx.slot_match,
            ctx.source,
            (ctx.starts_at, nat_end, 0.0),
        )
        if ctx.slot_match is not None and not ctx.on_fallback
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
