from typing import Literal

from pydantic import BaseModel, model_validator

from app.models_api import VoteResponse


class SongTreeEntry(BaseModel):
    """Single audio file row returned in the Song Browser tree payload."""

    file_path: str
    title: str
    vote: Literal[-1, 0, 1] = 0
    like_count: int = 0
    hotness: float = 0.0
    effective_weight: float = 1.0
    play_count: int = 0
    last_played_at: str | None = None
    duration_sec: float | None = None


class SongBrowserResponse(BaseModel):
    """Response payload for GET /api/songs/tree."""

    source_id: str = ""
    source_name: str = ""
    source_path: str = ""
    songs: list[SongTreeEntry] = []
    manual_queue_count: int = 0
    manual_queue_limit: int = 5


class SongDetailsResponse(BaseModel):
    """Detailed metadata, rating, and play statistics for one song."""

    source_id: str
    source_name: str
    file_path: str
    file_name: str
    title: str
    artist: str | None = None
    album: str | None = None
    year: str | None = None
    genre: str | None = None
    format_name: str | None = None
    bitrate_kbps: int | None = None
    duration_sec: float | None = None
    file_size_bytes: int = 0
    vote: Literal[-1, 0, 1] = 0
    like_count: int = 0
    hotness: float = 0.0
    effective_weight: float = 1.0
    hotness_updated_at: str | None = None
    play_count: int = 0
    last_played_at: str | None = None


class SongRateRequest(BaseModel):
    """Request payload for POST /api/songs/rate."""

    source_id: str | None = None
    file_path: str
    level: Literal[-1, 0, 1, 2, 3, 4]


class FolderRateRequest(BaseModel):
    """Request payload for POST /api/songs/rate-folder."""

    source_id: str
    folder_path: str = ""
    level: Literal[-1, 0, 1, 2, 3, 4]
    overwrite_rated: bool = False

    @model_validator(mode="after")
    def check_level_for_scope(self) -> "FolderRateRequest":
        """Reject level 0 unless overwrite_rated is explicitly enabled."""
        if self.level == 0 and not self.overwrite_rated:
            raise ValueError("level 0 requires overwrite_rated=true")
        return self


class FolderRateResponse(BaseModel):
    """Response payload for POST /api/songs/rate-folder."""

    source_id: str
    folder_path: str
    level: Literal[-1, 0, 1, 2, 3, 4]
    overwrite_rated: bool = False
    rated_count: int
    skipped_count: int
    updated_votes: list[VoteResponse]
