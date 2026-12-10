from pydantic import BaseModel, Field


class PodcastCacheSettingsPayload(BaseModel):
    """Settings payload for auto-deleting played podcast episodes."""

    auto_delete_played_episodes: bool = False


class CachedEpisodeItem(BaseModel):
    """Metadata row for one locally cached podcast episode."""

    source_id: str
    source_name: str
    episode_guid: str
    file_name: str
    episode_title: str
    episode_url: str
    published_at: str | None = None
    duration_sec: float | None = None
    file_size_bytes: int = 0
    downloaded_at: str
    is_played: bool = False


class PodcastCacheListResponse(BaseModel):
    """Response model for GET /api/podcast-cache/episodes."""

    episodes: list[CachedEpisodeItem]
    total_bytes: int
    auto_delete_played_episodes: bool = False


class PodcastCacheKey(BaseModel):
    """Primary key tuple identifying one cached podcast episode."""

    source_id: str
    episode_guid: str


class PodcastCacheClearRequest(BaseModel):
    """Request body for POST /api/podcast-cache/clear."""

    episodes: list[PodcastCacheKey] = Field(default_factory=list)


class PodcastCacheClearResponse(BaseModel):
    """Response model for POST /api/podcast-cache/clear."""

    deleted_count: int
    freed_bytes: int


class ContentPrecacheResponse(BaseModel):
    """Response model for POST /api/contents/{id}/precache."""

    downloaded_count: int
    cached_count: int
    failed_count: int
