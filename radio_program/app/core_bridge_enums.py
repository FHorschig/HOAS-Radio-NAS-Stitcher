import importlib
from typing import Any, Literal, cast

from app.content_helpers import PodcastContentMode
from app.models import (
    PodcastAgeFilter,
    PodcastFillMode,
    PodcastOrder,
    SelectionMode,
    SourceType,
)

rc: Any = importlib.import_module("radio_core_py.radio_core")
RSS_PARSE_ERR: type[Exception] = rc.CoreError.RssParse

SRC_TYPE_TO_RC: dict[SourceType, Any] = {
    "radio": rc.SourceType.RADIO,
    "file": rc.SourceType.FILE,
    "podcast": rc.SourceType.PODCAST,
}
RC_TO_SRC_TYPE: dict[Any, SourceType] = {
    v: k for k, v in SRC_TYPE_TO_RC.items()
}
ORDER_TO_RC: dict[PodcastOrder, Any] = {
    "oldest_first": rc.PodcastOrder.OLDEST_FIRST,
    "newest_first": rc.PodcastOrder.NEWEST_FIRST,
}
AGE_TO_RC: dict[PodcastAgeFilter, Any] = {
    "all": rc.PodcastAgeFilter.ALL,
    "today": rc.PodcastAgeFilter.TODAY,
    "this_week": rc.PodcastAgeFilter.THIS_WEEK,
    "this_month": rc.PodcastAgeFilter.THIS_MONTH,
    "this_year": rc.PodcastAgeFilter.THIS_YEAR,
}
MODE_TO_RC: dict[SelectionMode, Any] = {
    "queue": rc.SelectionMode.QUEUE,
    "random": rc.SelectionMode.RANDOM,
}
RC_TO_MODE: dict[Any, SelectionMode] = {v: k for k, v in MODE_TO_RC.items()}
POD_MODE_TO_RC: dict[PodcastContentMode, Any] = {
    "filter": rc.PodcastContentMode.FILTER,
    "episodes": rc.PodcastContentMode.EPISODES,
}
FILL_MODE_TO_RC: dict[PodcastFillMode, Any] = {
    "next_source": rc.PodcastFillMode.NEXT_SOURCE,
    "play_another": rc.PodcastFillMode.PLAY_ANOTHER,
    "end_early": rc.PodcastFillMode.END_EARLY,
}
RC_TO_FILL_MODE: dict[Any, PodcastFillMode] = {
    v: k for k, v in FILL_MODE_TO_RC.items()
}


def fill_modes_to_rc(modes: dict[str, PodcastFillMode]) -> dict[str, Any]:
    """Convert Python source_fill_modes mapping to Rust enum values."""
    return {sid: FILL_MODE_TO_RC[mode] for sid, mode in modes.items()}


def fill_modes_from_rc(raw: Any) -> dict[str, PodcastFillMode]:
    """Convert Rust source_fill_modes mapping to Python literals."""
    return {
        str(sid): cast(PodcastFillMode, RC_TO_FILL_MODE[mode])
        for sid, mode in dict(raw).items()
    }


def selection_mode_from_rc(val: Any) -> SelectionMode:
    """Convert Rust SelectionMode enum to Literal['queue', 'random']."""
    return cast(Literal["queue", "random"], RC_TO_MODE[val])
