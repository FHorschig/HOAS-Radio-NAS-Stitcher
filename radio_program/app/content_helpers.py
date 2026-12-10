import json
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

PodcastContentMode = Literal["filter", "episodes"]

MAX_HOURLY_WINDOW_MIN = 60
MAX_WEEKDAY = 6


def _validate_window_bounds(
    start_minute: int,
    end_minute: int,
    repeat_hourly: bool,
    repeat_until_minute: int | None,
) -> int | None:
    """Validate radio time window bounds and hourly repeat_until constraint."""
    if end_minute <= start_minute:
        raise ValueError("end_minute must be greater than start_minute")
    if not repeat_hourly:
        return None
    if end_minute - start_minute > MAX_HOURLY_WINDOW_MIN:
        raise ValueError("repeat_hourly radio window cannot exceed 60 minutes")
    if repeat_until_minute is not None and repeat_until_minute < start_minute:
        raise ValueError("repeat_until_minute must be >= start_minute")
    return repeat_until_minute


def validate_weekdays(weekdays: list[int]) -> list[int]:
    """Validate and deduplicate sorted weekday indices (0=Mon..6=Sun)."""
    if not weekdays:
        raise ValueError("weekdays must not be empty")
    unique = sorted(set(weekdays))
    if any(day < 0 or day > MAX_WEEKDAY for day in unique):
        raise ValueError("weekdays must be integers between 0 and 6")
    return unique


class RadioTimeWindow(BaseModel):
    """Playability window for a Radio Content subset."""

    start_minute: int = Field(ge=0, lt=1440)
    end_minute: int = Field(gt=0, le=1440)
    repeat_hourly: bool = False
    repeat_until_minute: int | None = Field(default=None, ge=0, le=1440)
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])

    @model_validator(mode="after")
    def check_window(self) -> "RadioTimeWindow":
        """Validate radio window timing and normalize weekdays."""
        self.repeat_until_minute = _validate_window_bounds(
            self.start_minute,
            self.end_minute,
            self.repeat_hourly,
            self.repeat_until_minute,
        )
        self.weekdays = validate_weekdays(self.weekdays)
        return self


class ContentConfig(BaseModel):
    """Type-specific subset configuration attached to a Content item."""

    radio_window: RadioTimeWindow | None = None
    podcast_mode: PodcastContentMode | None = None
    episode_guids: list[str] = Field(default_factory=list)
    selected_dirs: list[str] = Field(default_factory=list)
    selected_files: list[str] = Field(default_factory=list)
    excluded_files: list[str] = Field(default_factory=list)
    precache_episodes: bool = False


def normalize_rel_path(raw: str) -> str:
    """Normalize a relative media path to clean forward-slash form."""
    return raw.strip().replace("\\", "/").strip("/")


def dedup_paths(items: list[str], allow_empty: bool) -> list[str]:
    """Deduplicate normalized relative paths while preserving order."""
    out: list[str] = []
    for raw in items:
        norm = normalize_rel_path(raw)
        if (norm or allow_empty) and norm not in out:
            out.append(norm)
    return out


def dedup_guids(items: list[str]) -> list[str]:
    """Deduplicate non-empty trimmed episode GUIDs preserving order."""
    out: list[str] = []
    for raw in items:
        val = raw.strip()
        if val and val not in out:
            out.append(val)
    return out


def normalize_content_config(
    source_type: str,
    config: ContentConfig | None,
) -> ContentConfig:
    """Normalize a ContentConfig according to its parent source type."""
    raw = config or ContentConfig()
    if source_type == "radio":
        return ContentConfig(radio_window=raw.radio_window)
    if source_type == "podcast":
        mode: PodcastContentMode = raw.podcast_mode or "filter"
        guids = dedup_guids(raw.episode_guids) if mode == "episodes" else []
        return ContentConfig(
            podcast_mode=mode,
            episode_guids=guids,
            precache_episodes=bool(raw.precache_episodes),
        )
    return ContentConfig(
        selected_dirs=dedup_paths(raw.selected_dirs, allow_empty=True),
        selected_files=dedup_paths(raw.selected_files, allow_empty=False),
        excluded_files=dedup_paths(raw.excluded_files, allow_empty=False),
    )


def parse_content_config(raw: str | None) -> ContentConfig | None:
    """Parse JSON column string into ContentConfig or return None."""
    if not raw:
        return None
    try:
        return ContentConfig.model_validate(json.loads(raw))
    except (ValueError, TypeError):
        return None


def dump_content_config(config: ContentConfig | None) -> str | None:
    """Serialize optional ContentConfig to compact JSON string."""
    if config is None:
        return None
    return config.model_dump_json()


def history_source_id(source: Any) -> str:
    """Return shared history/progress key (parent source ID for Content)."""
    parent_id = getattr(source, "parent_source_id", None)
    return str(parent_id) if parent_id else str(source.id)
