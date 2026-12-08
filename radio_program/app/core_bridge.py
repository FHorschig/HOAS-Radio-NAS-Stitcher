import importlib
from datetime import datetime, tzinfo
from typing import Any, Literal, cast

from app.models import (
    PodcastAgeFilter,
    PodcastOrder,
    ProgramDetail,
    ProgramSlot,
    SelectionMode,
    Source,
    SourceType,
)

rc: Any = importlib.import_module("radio_core_py.radio_core")
RSS_PARSE_ERR: type[Exception] = rc.CoreError.RssParse

_SRC_TYPE_TO_RC: dict[SourceType, Any] = {
    "radio": rc.SourceType.RADIO,
    "file": rc.SourceType.FILE,
    "podcast": rc.SourceType.PODCAST,
}
_RC_TO_SRC_TYPE: dict[Any, SourceType] = {
    v: k for k, v in _SRC_TYPE_TO_RC.items()
}
_ORDER_TO_RC: dict[PodcastOrder, Any] = {
    "oldest_first": rc.PodcastOrder.OLDEST_FIRST,
    "newest_first": rc.PodcastOrder.NEWEST_FIRST,
}
_AGE_TO_RC: dict[PodcastAgeFilter, Any] = {
    "all": rc.PodcastAgeFilter.ALL,
    "today": rc.PodcastAgeFilter.TODAY,
    "this_week": rc.PodcastAgeFilter.THIS_WEEK,
    "this_month": rc.PodcastAgeFilter.THIS_MONTH,
    "this_year": rc.PodcastAgeFilter.THIS_YEAR,
}
_MODE_TO_RC: dict[SelectionMode, Any] = {
    "queue": rc.SelectionMode.QUEUE,
    "random": rc.SelectionMode.RANDOM,
}
_RC_TO_MODE: dict[Any, SelectionMode] = {v: k for k, v in _MODE_TO_RC.items()}


def parse_iso_dt(raw: str | None, tz: tzinfo | None = None) -> datetime | None:
    """Parse ISO-8601 string from Rust core and convert to optional tz."""
    if not raw:
        return None
    dt = datetime.fromisoformat(raw)
    return dt.astimezone(tz) if tz is not None else dt


def to_rc_age(val: PodcastAgeFilter) -> Any:
    """Convert PodcastAgeFilter literal to Rust enum."""
    return _AGE_TO_RC[val]


def to_rc_order(val: PodcastOrder) -> Any:
    """Convert PodcastOrder literal to Rust enum."""
    return _ORDER_TO_RC[val]


def from_rc_source_type(val: Any) -> SourceType:
    """Convert Rust SourceType enum to Python literal."""
    return _RC_TO_SRC_TYPE[val]


def from_rc_mode(val: Any) -> SelectionMode | None:
    """Convert optional Rust SelectionMode enum to Python literal."""
    return _RC_TO_MODE[val] if val is not None else None


def to_rc_source(src: Source) -> Any:
    """Convert Pydantic Source to Rust UniFFI Source record."""
    return rc.Source(
        id=src.id,
        name=src.name,
        source_type=_SRC_TYPE_TO_RC[src.type],
        url=src.url,
        path=src.path,
        podcast_order=_ORDER_TO_RC[src.podcast_order],
        podcast_age_filter=_AGE_TO_RC[src.podcast_age_filter],
        created_at=src.created_at,
        updated_at=src.updated_at,
    )


def to_rc_slot(slot: ProgramSlot) -> Any:
    """Convert Pydantic ProgramSlot to Rust UniFFI ProgramSlot record."""
    return rc.ProgramSlot(
        id=slot.id,
        name=slot.name,
        enabled=slot.enabled,
        selection_mode=_MODE_TO_RC[slot.selection_mode],
        start_minute=slot.start_minute,
        end_minute=slot.end_minute,
        repeat_hourly=slot.repeat_hourly,
        weekdays=list(slot.weekdays),
        end_on_episode_conclude=slot.end_on_episode_conclude,
        sort_order=slot.sort_order,
        source_ids=list(slot.source_ids),
    )


def to_rc_program(prog: ProgramDetail) -> Any:
    """Convert Pydantic ProgramDetail to Rust UniFFI ProgramDetail record."""
    return rc.ProgramDetail(
        id=prog.id,
        name=prog.name,
        default_source_id=prog.default_source_id,
        fallback_source_id=prog.fallback_source_id,
        source_ids=prog.effective_source_ids(),
        crossfade_ms=prog.crossfade_ms,
        created_at=prog.created_at,
        updated_at=prog.updated_at,
        slots=[to_rc_slot(slot) for slot in prog.slots],
    )


def from_rc_slot(slot: Any) -> ProgramSlot:
    """Convert Rust UniFFI ProgramSlot back to Pydantic ProgramSlot."""
    mode = cast(Literal["queue", "random"], _RC_TO_MODE[slot.selection_mode])
    return ProgramSlot(
        id=str(slot.id),
        name=str(slot.name),
        enabled=bool(slot.enabled),
        selection_mode=mode,
        start_minute=int(slot.start_minute),
        end_minute=int(slot.end_minute),
        repeat_hourly=bool(slot.repeat_hourly),
        weekdays=[int(d) for d in slot.weekdays],
        end_on_episode_conclude=bool(slot.end_on_episode_conclude),
        sort_order=int(slot.sort_order),
        source_ids=[str(s) for s in slot.source_ids],
    )
