from typing import Literal

from pydantic import BaseModel, Field

from app.models import Language, ProgramSummary, Source, SourceType, StreamState

CastBackendKind = Literal["ha", "pychromecast", "unavailable"]


class ProgramsListResponse(BaseModel):
    """Response model for GET /api/programs."""

    active_program_id: str
    programs: list[ProgramSummary]


class SourcesListResponse(BaseModel):
    """Response model for GET /api/sources."""

    sources: list[Source]


class MediaFoldersResponse(BaseModel):
    """Response model for GET /api/media-folders."""

    folders: list[str]


class NextEpisodePreview(BaseModel):
    """Next playable podcast episode summary in test previews."""

    title: str
    published_at: str | None = None


class SourceTestPreview(BaseModel):
    """Structured preview returned by POST /api/sources/test."""

    file_count: int | None = None
    matched_episodes: int | None = None
    next_episode: NextEpisodePreview | None = None


class SourceTestResponse(BaseModel):
    """Response model for POST /api/sources/test."""

    ok: bool
    code: str
    detail: str | None = None
    preview: SourceTestPreview = Field(default_factory=SourceTestPreview)


class LanguageUpdateRequest(BaseModel):
    """Request body for PUT /api/settings/language."""

    language: Language


class LanguageResponse(BaseModel):
    """Response model for PUT /api/settings/language."""

    language: Language


class FadeSettingsPayload(BaseModel):
    """Global crossfade durations (ms); podcasts never fade."""

    crossfade_ms: int = Field(default=500, ge=0, le=5000)
    same_source_crossfade_ms: int = Field(default=500, ge=0, le=5000)


class VoteRequest(BaseModel):
    """Request body for POST /api/votes."""

    program_id: str | None = None
    file_path: str
    source_id: str | None = None
    vote: Literal[-1, 0, 1]


class VoteResponse(BaseModel):
    """Response model for POST /api/votes."""

    program_id: str | None = None
    file_path: str
    vote: Literal[-1, 0, 1]
    like_count: int = 0
    hotness: float = 0.0
    effective_weight: float = 1.0


class ActionOkResponse(BaseModel):
    """Generic success payload for stream/cast action endpoints."""

    ok: bool = True
    code: str = "ok"


class StatusResponse(BaseModel):
    """Live header status returned by GET /api/status."""

    state: StreamState
    listeners: int
    language: Language
    active_program_id: str
    active_program_name: str
    local_time: str
    timezone: str
    stream_url: str
    status_note_code: str | None = None
    last_error_code: str | None = None
    last_error_detail: str | None = None
    active_source_id: str | None = None
    active_source_name: str | None = None
    active_source_type: SourceType | None = None
    active_slot_id: str | None = None
    active_slot_name: str | None = None
    current_title: str | None = None
    current_file_path: str | None = None
    can_vote: bool = False
    current_vote: Literal[-1, 0, 1] = 0
    current_hotness: float = 0.0
    current_like_count: int = 0
    can_skip_slot: bool = False
    can_skip_song: bool = False
    on_fallback: bool = False


class CastDevice(BaseModel):
    """Single Cast receiver or Speaker Group."""

    device_id: str
    name: str
    state: str
    is_casting_us: bool


class CastDevicesResponse(BaseModel):
    """Response model for GET /api/cast/devices."""

    backend: CastBackendKind
    stream_url: str
    devices: list[CastDevice]


class CastActionRequest(BaseModel):
    """Request body for POST /api/cast/play and POST /api/cast/stop."""

    device_id: str


class RadioHistoryEntry(BaseModel):
    """Recorded live radio listening time frame."""

    source_id: str
    started_at: str
    ended_at: str


class MusicPlayCountEntry(BaseModel):
    """Recorded local music track play count."""

    file_path: str
    source_id: str | None = None
    play_count: int
    last_played_at: str


class PodcastPlayedEntry(BaseModel):
    """Recorded played podcast episode."""

    source_id: str
    episode_guid: str
    episode_title: str | None = None
    episode_url: str | None = None
    published_at: str | None = None
    played_at: str


class ProgramHistoryResponse(BaseModel):
    """Response model for GET /api/programs/{id}/history."""

    radio: list[RadioHistoryEntry]
    music: list[MusicPlayCountEntry]
    podcasts: list[PodcastPlayedEntry]


class SourceRescanResponse(BaseModel):
    """Response model for POST /api/sources/{id}/rescan."""

    ok: bool = True
    source_id: str
    file_count: int


class ContentsListResponse(BaseModel):
    """Response model for GET /api/contents."""

    contents: list[Source]


class EpisodeItem(BaseModel):
    """Podcast episode metadata returned by GET /api/sources/{id}/episodes."""

    guid: str
    title: str
    url: str
    published_at: str | None = None
    duration_sec: float | None = None


class SourceEpisodesResponse(BaseModel):
    """Response model for GET /api/sources/{id}/episodes."""

    source_id: str
    episodes: list[EpisodeItem]


class SourceFilesResponse(BaseModel):
    """Response model for GET /api/sources/{id}/files."""

    source_id: str
    files: list[str]


class ConfigImportResponse(BaseModel):
    """Response model for POST /api/config/import."""

    ok: bool = True
    sources_created: int
    sources_deduplicated: int
    sources_skipped_local: int
    contents_created: int = 0
    contents_deduplicated: int = 0
    programs_created: int
    programs_updated: int
    slots_skipped: int
