from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

SourceType = Literal["radio", "file", "podcast"]
PodcastOrder = Literal["oldest_first", "newest_first"]
PodcastAgeFilter = Literal[
    "all", "today", "this_week", "this_month", "this_year"
]
SelectionMode = Literal["queue", "random"]
Language = Literal["de", "en"]
StreamState = Literal["dormant", "starting", "playing", "error"]


def _is_http_url(url: str | None) -> bool:
    """Return True if url is a non-empty http:// or https:// string."""
    if not url:
        return False
    return url.startswith(("http://", "https://"))


def _is_valid_rel_path(path: str | None) -> bool:
    """Return True if path is a relative path without parent traversal."""
    if path is None:
        return False
    candidate = Path(path)
    return not candidate.is_absolute() and ".." not in candidate.parts


MAX_HOURLY_DURATION = 59
MINUTES_PER_HOUR = 60
MAX_WEEKDAY = 6


def _validate_slot_minutes(
    start_minute: int,
    end_minute: int,
    repeat_hourly: bool,
) -> None:
    """Validate slot start/end bounds and hourly repetition constraints."""
    if end_minute <= start_minute:
        raise ValueError("end_minute must be greater than start_minute")
    duration = end_minute - start_minute
    in_hour = (start_minute % MINUTES_PER_HOUR) + duration
    if repeat_hourly and (
        duration > MAX_HOURLY_DURATION or in_hour > MINUTES_PER_HOUR
    ):
        raise ValueError("repeat_hourly slot must fit within one clock hour")


def _validate_weekdays(weekdays: list[int]) -> list[int]:
    """Validate and deduplicate sorted weekday indices (0=Mon..6=Sun)."""
    if not weekdays:
        raise ValueError("weekdays must not be empty")
    unique = sorted(set(weekdays))
    if any(day < 0 or day > MAX_WEEKDAY for day in unique):
        raise ValueError("weekdays must be integers between 0 and 6")
    return unique


def _validate_source_fields(
    source_type: SourceType,
    url: str | None,
    path: str | None,
) -> None:
    """Validate URL/path presence according to source type."""
    if source_type in ("radio", "podcast") and not _is_http_url(url):
        raise ValueError("http(s) url is required for radio and podcast")
    if source_type == "file" and not _is_valid_rel_path(path):
        raise ValueError("valid relative path is required for file sources")


class Source(BaseModel):
    """Persisted audio source returned by API responses."""

    id: str
    name: str
    type: SourceType
    url: str | None = None
    path: str | None = None
    podcast_order: PodcastOrder = "newest_first"
    podcast_age_filter: PodcastAgeFilter = "all"
    created_at: str
    updated_at: str


class SourcePayload(BaseModel):
    """Validated input schema for creating or updating a source."""

    name: str = Field(min_length=1, max_length=120)
    type: SourceType
    url: str | None = None
    path: str | None = None
    podcast_order: PodcastOrder = "newest_first"
    podcast_age_filter: PodcastAgeFilter = "all"

    @model_validator(mode="after")
    def check_source_fields(self) -> "SourcePayload":
        """Validate type-specific url/path fields."""
        _validate_source_fields(self.type, self.url, self.path)
        return self


class SourceTestRequest(BaseModel):
    """Request body for POST /api/sources/test."""

    type: SourceType
    url: str | None = None
    path: str | None = None
    podcast_order: PodcastOrder = "newest_first"
    podcast_age_filter: PodcastAgeFilter = "all"


class ProgramSlotInput(BaseModel):
    """Input schema for a scheduled slot inside a program."""

    id: str | None = None
    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    selection_mode: SelectionMode = "queue"
    start_minute: int = Field(ge=0, lt=1440)
    end_minute: int = Field(gt=0, le=1440)
    repeat_hourly: bool = False
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    end_on_episode_conclude: bool = True
    sort_order: int = 0
    source_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def check_slot(self) -> "ProgramSlotInput":
        """Validate slot timing, weekdays, and unique source_ids."""
        _validate_slot_minutes(
            self.start_minute,
            self.end_minute,
            self.repeat_hourly,
        )
        self.weekdays = _validate_weekdays(self.weekdays)
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("source_ids must be unique within a slot")
        return self


class ProgramSlot(ProgramSlotInput):
    """Persisted scheduled slot with guaranteed non-empty ID."""

    id: str  # type: ignore[assignment]


def _from_legacy_pair(
    default_id: str, fallback_id: str
) -> tuple[list[str], str, str]:
    """Build ordered source list from default_source_id/fallback_source_id."""
    if not default_id:
        raise ValueError("At least one program source is required")
    fb_id = fallback_id or default_id
    ids = [default_id, fb_id] if fb_id != default_id else [default_id]
    return ids, default_id, fb_id


def _reconcile_program_sources(
    source_ids: list[str],
    default_id: str,
    fallback_id: str,
) -> tuple[list[str], str, str]:
    """Normalize source_ids or synthesize from default/fallback IDs."""
    if not source_ids:
        return _from_legacy_pair(default_id, fallback_id)
    if len(set(source_ids)) != len(source_ids):
        raise ValueError("source_ids must be unique")
    fb = source_ids[1] if len(source_ids) > 1 else source_ids[0]
    return list(source_ids), source_ids[0], fb


class ProgramCreate(BaseModel):
    """Request body for creating a new program."""

    name: str = Field(min_length=1, max_length=120)
    default_source_id: str = ""
    fallback_source_id: str = ""
    source_ids: list[str] = Field(default_factory=list)
    crossfade_ms: int = Field(default=500, ge=0, le=5000)

    @model_validator(mode="after")
    def check_sources(self) -> "ProgramCreate":
        """Reconcile ordered source_ids with legacy default/fallback IDs."""
        ids, def_id, fb_id = _reconcile_program_sources(
            self.source_ids, self.default_source_id, self.fallback_source_id
        )
        self.source_ids = ids
        self.default_source_id = def_id
        self.fallback_source_id = fb_id
        return self


class ProgramUpdate(ProgramCreate):
    """Request body for atomically updating a program and its slots."""

    slots: list[ProgramSlotInput] = Field(default_factory=list)


class ProgramSummary(BaseModel):
    """Summary entry for a program in GET /api/programs."""

    id: str
    name: str
    default_source_id: str
    fallback_source_id: str
    source_ids: list[str] = Field(default_factory=list)
    crossfade_ms: int
    slot_count: int


class ProgramDetail(BaseModel):
    """Full program details including ordered slots."""

    id: str
    name: str
    default_source_id: str
    fallback_source_id: str
    source_ids: list[str] = Field(default_factory=list)
    crossfade_ms: int
    created_at: str
    updated_at: str
    slots: list[ProgramSlot]

    def effective_source_ids(self) -> list[str]:
        """Return ordered priority list matching default/fallback fields."""
        if self.source_ids and self.source_ids[0] == self.default_source_id:
            return list(self.source_ids)
        out = [self.default_source_id] if self.default_source_id else []
        extras = self.source_ids or (
            [self.fallback_source_id] if self.fallback_source_id else []
        )
        return out + [s for s in extras if s and s not in out]

    def fallback_source_ids(self) -> list[str]:
        """Return ordered fallback chain for failed scheduled slots."""
        all_ids = self.effective_source_ids()
        if len(all_ids) <= 1:
            return all_ids
        return [*all_ids[1:], all_ids[0]]
