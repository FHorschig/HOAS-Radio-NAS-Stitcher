from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.errors import ApiError
from app.models_api import VoteResponse
from app.models_songs import (
    FolderRateRequest,
    FolderRateResponse,
    SongBrowserResponse,
    SongDetailsResponse,
    SongRateRequest,
)
from app.routes.deps import ServicesDep
from app.song_browser import (
    apply_folder_rating,
    apply_single_rating,
    build_song_browser,
    build_song_details,
    resolve_file_source,
    validate_song_file,
)
from app.song_probe import audio_mime_for

router = APIRouter(tags=["songs"])


@router.get("/api/songs/tree", response_model=SongBrowserResponse)
async def get_songs_tree(
    svc: ServicesDep,
    source_id: str | None = Query(default=None),
    refresh: bool = Query(default=False),
) -> SongBrowserResponse:
    """Return songs, votes, play stats, and cached durations for tree view."""
    return await build_song_browser(svc, source_id, refresh)


@router.get("/api/songs/details", response_model=SongDetailsResponse)
async def get_song_details(
    svc: ServicesDep,
    source_id: str = Query(...),
    file_path: str = Query(...),
) -> SongDetailsResponse:
    """Return probed metadata, vote state, and play history for one song."""
    return await build_song_details(svc, source_id, file_path)


@router.get("/api/songs/preview")
async def preview_song(
    svc: ServicesDep,
    source_id: str = Query(...),
    file_path: str = Query(...),
) -> FileResponse:
    """Stream one local audio file with Range support for preview playback."""
    source = await svc.db.run(resolve_file_source, svc.db, source_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    _, full = validate_song_file(svc.resolver, source, file_path)
    return FileResponse(
        path=full,
        media_type=audio_mime_for(full),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/songs/rate", response_model=VoteResponse)
async def rate_song(payload: SongRateRequest, svc: ServicesDep) -> VoteResponse:
    """Set exact rating level (-1, 0, 1..4) for one song and update decks."""
    return await apply_single_rating(svc, payload)


@router.post("/api/songs/rate-folder", response_model=FolderRateResponse)
async def rate_folder(
    payload: FolderRateRequest, svc: ServicesDep
) -> FolderRateResponse:
    """Apply rating to unrated (or all if overwrite_rated) folder songs."""
    return await apply_folder_rating(svc, payload)
