from datetime import datetime

from app.core_bridge_proj import run_rust_projection
from app.models import Source
from app.models_upcoming import UpcomingEntry
from app.projector_active import build_active_entry
from app.projector_emit import emit_file, emit_podcast, emit_radio
from app.projector_entries import (
    ActiveSnapshot,
    EntryContext,
    ProjectionData,
    ProjectionInput,
    ProjectionRuntime,
    SimState,
)
from app.projector_time import next_any_slot_start, next_interrupt_time
from app.scheduler import (
    SlotCandidate,
    SlotMatch,
    active_slot_matches,
    filter_podcast_episodes,
)

MAX_SIM_STEPS_FACTOR = 4
__all__ = [
    "ActiveSnapshot",
    "ProjectionData",
    "ProjectionInput",
    "ProjectionRuntime",
    "project_upcoming",
]


def _eval_sim_source(
    inp: ProjectionInput,
    state: SimState,
    src: Source,
) -> SlotCandidate:
    """Build one SlotCandidate from simulated queue & episode state."""
    if src.type == "file":
        return SlotCandidate(src, bool(inp.data.peeked_decks.get(src.id)))
    if src.type == "podcast":
        eps = filter_podcast_episodes(
            inp.data.episodes_by_source.get(src.id, []),
            src.podcast_age_filter,
            src.podcast_order,
            state.played_guids.get(src.id, set()),
            state.cursor,
        )
        return SlotCandidate(src, bool(eps), eps[0] if eps else None)
    return SlotCandidate(src, True)


def _slot_candidates(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
) -> list[SlotCandidate]:
    """Evaluate non-consumed sources configured in match."""
    consumed = state.consumed_slot_sources.get(match.instance_key, set())
    sources = [
        inp.data.sources.get(sid)
        for sid in match.slot.source_ids
        if sid not in consumed
    ]
    return [_eval_sim_source(inp, state, s) for s in sources if s is not None]


def _emit_slot_chosen(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
    chosen: SlotCandidate,
) -> bool:
    """Emit chosen slot candidate entry onto simulated timeline."""
    boundary = next_interrupt_time(
        inp.program.slots, state.cursor, match, state.skipped
    )
    src = chosen.source
    ctx = EntryContext(state.cursor, boundary, src, match, False)
    if src.type == "file":
        return emit_file(inp, state, ctx, boundary)
    if src.type == "podcast" and chosen.episode is not None:
        return emit_podcast(inp, state, ctx, chosen.episode, boundary)
    return emit_radio(state, ctx)


def _step_slot(
    inp: ProjectionInput,
    state: SimState,
    match: SlotMatch,
) -> bool:
    """Advance simulation by one entry inside an active slot."""
    cands = _slot_candidates(inp, state, match)
    chosen = inp.picker.choose_slot_candidate(inp.program.id, match, cands)
    if chosen is None:
        state.skipped.add(match.instance_key)
        state.consumed_slot_sources.pop(match.instance_key, None)
        return True
    return _emit_slot_chosen(inp, state, match, chosen)


def _try_emit_bg(
    inp: ProjectionInput,
    state: SimState,
    src_id: str,
    flags: tuple[bool, datetime | None],
) -> bool:
    """Attempt to emit one entry from default or fallback source."""
    on_fb, boundary = flags
    src = inp.data.sources.get(src_id)
    if src is None:
        return False
    ctx = EntryContext(state.cursor, boundary, src, None, on_fb)
    if src.type == "file":
        return emit_file(inp, state, ctx, boundary)
    if src.type == "podcast":
        cand = _eval_sim_source(inp, state, src)
        return (
            emit_podcast(inp, state, ctx, cand.episode, boundary)
            if cand.episode is not None
            else False
        )
    return emit_radio(state, ctx)


def _step_default(inp: ProjectionInput, state: SimState) -> bool:
    """Advance simulation by one default or fallback source entry."""
    boundary = next_any_slot_start(
        inp.program.slots, state.cursor, state.skipped
    )
    for idx, src_id in enumerate(inp.program.effective_source_ids()):
        if _try_emit_bg(inp, state, src_id, (idx > 0, boundary)):
            return bool(state.items and state.items[-1].ends_at is not None)
    return False


def _init_sim_state(
    inp: ProjectionInput,
) -> tuple[UpcomingEntry | None, SimState]:
    """Initialize SimState and optional active entry."""
    cmap = {k: set(v) for k, v in inp.data.consumed_slot_sources.items()}
    state = SimState(
        cursor=inp.now,
        skipped=set(inp.skipped_keys),
        played_guids={k: set(v) for k, v in inp.data.played_guids.items()},
        consumed_slot_sources=cmap,
    )
    if inp.active is None:
        return None, state
    current = build_active_entry(inp, state, inp.active)
    if current.ends_at is not None:
        state.cursor = datetime.fromisoformat(current.ends_at)
    return current, state


def _run_sim_step(inp: ProjectionInput, state: SimState) -> bool:
    """Advance simulation by one entry (False when finished)."""
    matches = active_slot_matches(
        inp.program.slots, state.cursor, state.skipped
    )
    if matches:
        return _step_slot(inp, state, matches[0])
    return _step_default(inp, state)


def project_upcoming(
    inp: ProjectionInput,
) -> tuple[UpcomingEntry | None, list[UpcomingEntry]]:
    """Simulate forward schedule from now up to inp.limit upcoming entries."""
    if inp.picker.rust_picker is not None:
        return run_rust_projection(inp, inp.picker.rust_picker)
    current, state = _init_sim_state(inp)
    if current is not None and current.ends_at is None:
        return current, []
    for _ in range(max(1, inp.limit) * MAX_SIM_STEPS_FACTOR):
        if len(state.items) >= inp.limit or not _run_sim_step(inp, state):
            break
    indexed = [
        item.model_copy(update={"index": idx})
        for idx, item in enumerate(state.items[: inp.limit], start=1)
    ]
    return current, indexed
