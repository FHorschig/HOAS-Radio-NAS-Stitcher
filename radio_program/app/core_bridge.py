import importlib
from datetime import datetime, tzinfo
from typing import Any, Literal, cast

from app.content_helpers import (
    ContentConfig,
    PodcastContentMode,
    RadioTimeWindow,
)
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
_POD_MODE_TO_RC: dict[PodcastContentMode, Any] = {
    "filter": rc.PodcastContentMode.FILTER,
    "episodes": rc.PodcastContentMode.EPISODES,
}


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


def to_rc_radio_window(win: RadioTimeWindow | None) -> Any:
    """Convert RadioTimeWindow to Rust UniFFI RadioTimeWindow or None."""
    if win is None:
        return None
    return rc.RadioTimeWindow(
        start_minute=win.start_minute,
        end_minute=win.end_minute,
        repeat_hourly=win.repeat_hourly,
        repeat_until_minute=win.repeat_until_minute,
        weekdays=list(win.weekdays),
    )


def to_rc_content_config(cfg: ContentConfig | None) -> Any:
    """Convert ContentConfig to Rust UniFFI ContentConfig or None."""
    if cfg is None:
        return None
    pod_mode = (
        _POD_MODE_TO_RC[cfg.podcast_mode]
        if cfg.podcast_mode is not None
        else None
    )
    return rc.ContentConfig(
        radio_window=to_rc_radio_window(cfg.radio_window),
        podcast_mode=pod_mode,
        episode_guids=list(cfg.episode_guids),
        selected_dirs=list(cfg.selected_dirs),
        selected_files=list(cfg.selected_files),
        excluded_files=list(cfg.excluded_files),
        precache_episodes=bool(cfg.precache_episodes),
    )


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
        parent_source_id=src.parent_source_id,
        content_config=to_rc_content_config(src.content_config),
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
        repeat_until_minute=slot.repeat_until_minute,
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
        repeat_until_minute=(
            int(slot.repeat_until_minute)
            if slot.repeat_hourly and slot.repeat_until_minute is not None
            else None
        ),
        weekdays=[int(d) for d in slot.weekdays],
        end_on_episode_conclude=bool(slot.end_on_episode_conclude),
        sort_order=int(slot.sort_order),
        source_ids=[str(s) for s in slot.source_ids],
    )


def rc_filter_music_files(
    files: list[str],
    config: ContentConfig | None,
) -> list[str]:
    """Filter NAS files through Rust filter_music_files when config is set."""
    if config is None:
        return list(files)
    return list(
        rc.filter_music_files(list(files), to_rc_content_config(config))
    )


def rc_radio_window_active_end(
    window: RadioTimeWindow,
    now: datetime,
) -> datetime | None:
    """Return active radio window end timestamp via Rust core or None."""
    raw = rc.radio_window_active_end(
        to_rc_radio_window(window), now.isoformat()
    )
    return parse_iso_dt(raw, now.tzinfo)


def rc_next_radio_window_start(
    window: RadioTimeWindow,
    after: datetime,
) -> datetime | None:
    """Return next upcoming radio window start timestamp via Rust core."""
    raw = rc.next_radio_window_start(
        to_rc_radio_window(window), after.isoformat()
    )
    return parse_iso_dt(raw, after.tzinfo)


def is_radio_content_playable(source: Source, now: datetime) -> bool:
    """Return True if radio source/content is playable at now."""
    cfg = source.content_config
    if source.type != "radio" or cfg is None or cfg.radio_window is None:
        return True
    return rc_radio_window_active_end(cfg.radio_window, now) is not None


def radio_opens_before(source: Source, now: datetime, end_dt: datetime) -> bool:
    """Return True if a radio content window opens before end_dt."""
    cfg = source.content_config
    if cfg is None or cfg.radio_window is None:
        return False
    nxt = rc_next_radio_window_start(cfg.radio_window, now)
    return nxt is not None and nxt < end_dt
