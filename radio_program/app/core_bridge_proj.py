from datetime import tzinfo
from typing import Any

from app.core_bridge import (
    from_rc_mode,
    from_rc_source_type,
    parse_iso_dt,
    rc,
    to_rc_program,
    to_rc_source,
)
from app.engine_state import ManualQueueItem
from app.models_upcoming import UpcomingEntry
from app.projector_entries import (
    ActiveSnapshot,
    ProjectionData,
    ProjectionInput,
)
from app.scheduler import episode_to_rc, slot_match_to_rc


def to_rc_manual(item: ManualQueueItem) -> Any:
    """Convert Python ManualQueueItem to Rust UniFFI ManualQueueEntry."""
    ep = episode_to_rc(item.episode) if item.episode is not None else None
    rc_src = to_rc_source(item.source)
    return rc.ManualQueueEntry(
        id=item.id,
        source_id=item.source.id,
        source_name=item.source.name,
        source_type=rc_src.source_type,
        title=item.title,
        file_path=item.file_path,
        episode=ep,
        duration_sec=item.duration_sec,
    )


def to_rc_active(snap: ActiveSnapshot) -> Any:
    """Convert Python ActiveSnapshot to Rust UniFFI ActiveSnapshot."""
    det = snap.plan.details
    ep = episode_to_rc(det.episode) if det.episode is not None else None
    sm = slot_match_to_rc(det.slot_match) if det.slot_match else None
    return rc.ActiveSnapshot(
        source=to_rc_source(snap.plan.source),
        title=snap.plan.title,
        file_path=det.file_path,
        episode=ep,
        slot_match=sm,
        on_fallback=det.on_fallback,
        is_manual=det.is_manual,
        elapsed_sec=snap.elapsed_sec,
        duration_sec=snap.duration_sec,
        overrun_elapsed_sec=snap.overrun_elapsed_sec,
    )


def _to_rc_consumed(data: ProjectionData) -> list[Any]:
    """Flatten consumed slot source sets into Rust ConsumedSlotSource list."""
    return [
        rc.ConsumedSlotSource(slot_id=slot_id, window_start=ws, source_id=sid)
        for (slot_id, ws), sids in data.consumed_slot_sources.items()
        for sid in sids
    ]


def to_rc_proj_data(data: ProjectionData) -> Any:
    """Convert Python ProjectionData to Rust UniFFI ProjectionData."""
    return rc.ProjectionData(
        sources={k: to_rc_source(v) for k, v in data.sources.items()},
        peeked_decks={k: list(v) for k, v in data.peeked_decks.items()},
        durations={
            k: v for k, v in data.durations.items() if v is not None and v > 0
        },
        episodes_by_source={
            k: [episode_to_rc(e) for e in v]
            for k, v in data.episodes_by_source.items()
        },
        played_guids={k: list(v) for k, v in data.played_guids.items()},
        manual_queue=[to_rc_manual(m) for m in data.manual_queue],
        consumed_slot_sources=_to_rc_consumed(data),
    )


def _norm_iso(raw: str | None, tz: tzinfo | None) -> str | None:
    """Normalize Rust RFC3339 timestamp to match Python datetime.isoformat."""
    dt = parse_iso_dt(raw, tz)
    return dt.isoformat() if dt is not None else None


def from_rc_upcoming(entry: Any, tz: tzinfo | None = None) -> UpcomingEntry:
    """Convert Rust UniFFI UpcomingEntry to Pydantic UpcomingEntry."""
    starts = _norm_iso(entry.starts_at, tz) or str(entry.starts_at)
    return UpcomingEntry(
        index=int(entry.index),
        is_current=bool(entry.is_current),
        is_manual=bool(entry.is_manual),
        manual_id=entry.manual_id,
        starts_at=starts,
        ends_at=_norm_iso(entry.ends_at, tz),
        duration_sec=entry.duration_sec,
        duration_estimated=bool(entry.duration_estimated),
        truncated=bool(entry.truncated),
        title=str(entry.title),
        source_id=str(entry.source_id),
        source_name=str(entry.source_name),
        source_type=from_rc_source_type(entry.source_type),
        file_path=entry.file_path,
        episode_guid=entry.episode_guid,
        slot_id=entry.slot_id,
        slot_name=entry.slot_name,
        slot_window_start=_norm_iso(entry.slot_window_start, tz),
        slot_selection_mode=from_rc_mode(entry.slot_selection_mode),
        on_fallback=bool(entry.on_fallback),
        deck_index=entry.deck_index,
        can_reorder=bool(entry.can_reorder),
        can_remove=bool(entry.can_remove),
        can_skip_slot=bool(entry.can_skip_slot),
    )


def run_rust_projection(
    inp: ProjectionInput,
    rust_picker: Any,
) -> tuple[UpcomingEntry | None, list[UpcomingEntry]]:
    """Invoke shared Rust project_upcoming and map results to Pydantic."""
    tz = inp.now.tzinfo
    skipped = [
        rc.SlotInstanceKey(slot_id=sid, window_start=ws)
        for sid, ws in inp.skipped_keys
    ]
    active = to_rc_active(inp.active) if inp.active is not None else None
    res = rc.project_upcoming(
        to_rc_program(inp.program),
        rust_picker,
        to_rc_proj_data(inp.data),
        inp.now.isoformat(),
        inp.limit,
        skipped,
        active,
        inp.overrun_cap_sec,
    )
    cur = from_rc_upcoming(res.current, tz) if res.current is not None else None
    items = [from_rc_upcoming(it, tz) for it in res.items]
    return cur, items
