from pydantic import BaseModel, Field

from app.models import SelectionMode, SourceType, StreamState


class UpcomingEntry(BaseModel):
    """Single current or upcoming projected playback entry."""

    index: int
    is_current: bool = False
    is_manual: bool = False
    manual_id: str | None = None
    starts_at: str
    ends_at: str | None = None
    duration_sec: float | None = None
    duration_estimated: bool = False
    truncated: bool = False
    title: str
    source_id: str
    source_name: str
    source_type: SourceType
    file_path: str | None = None
    episode_guid: str | None = None
    slot_id: str | None = None
    slot_name: str | None = None
    slot_window_start: str | None = None
    slot_selection_mode: SelectionMode | None = None
    on_fallback: bool = False
    deck_index: int | None = None
    can_reorder: bool = False
    can_remove: bool = False
    can_skip_slot: bool = False


class UpcomingResponse(BaseModel):
    """Response model for GET /api/stream/upcoming and queue mutations."""

    program_id: str
    program_name: str
    state: StreamState
    generated_at: str
    probing_remaining: int = 0
    skipped_slot_count: int = 0
    manual_queue_count: int = 0
    manual_queue_limit: int = 5
    current: UpcomingEntry | None = None
    items: list[UpcomingEntry]


class QueueMoveRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/move."""

    source_id: str
    file_path: str
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class QueueRemoveRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/remove."""

    source_id: str
    file_path: str
    deck_index: int = Field(ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class QueueReshuffleRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/reshuffle."""

    source_id: str | None = None
    limit: int = Field(default=30, ge=1, le=100)


class QueueSkipSlotRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/skip-slot."""

    slot_id: str
    slot_window_start: str
    limit: int = Field(default=30, ge=1, le=100)


class QueueRestoreSlotsRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/restore-slots."""

    limit: int = Field(default=30, ge=1, le=100)


class QueueManualAddRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/manual."""

    source_id: str
    file_path: str | None = None
    episode_guid: str | None = None
    limit: int = Field(default=30, ge=1, le=100)


class QueueManualRemoveRequest(BaseModel):
    """Request body for POST /api/stream/upcoming/manual/remove."""

    manual_id: str
    limit: int = Field(default=30, ge=1, le=100)


class QueueCatalogItem(BaseModel):
    """Single searchable song or podcast episode across all sources."""

    source_id: str
    source_name: str
    source_type: SourceType
    title: str
    subtitle: str = ""
    file_path: str | None = None
    episode_guid: str | None = None
    published_at: str | None = None
    duration_sec: float | None = None


class QueueCatalogResponse(BaseModel):
    """Response payload for GET /api/stream/upcoming/catalog."""

    items: list[QueueCatalogItem]
    total: int = 0
    manual_queue_count: int = 0
    manual_queue_limit: int = 5
