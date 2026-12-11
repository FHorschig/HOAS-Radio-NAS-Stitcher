from typing import Literal

from fastapi import APIRouter, Query

from app.errors import ApiError
from app.models import Source, SourcePayload, SourceTestRequest
from app.models_api import (
    ActionOkResponse,
    EpisodeItem,
    MediaFoldersResponse,
    SourceEpisodesResponse,
    SourceFilesResponse,
    SourceRescanResponse,
    SourcesListResponse,
    SourceTestResponse,
)
from app.models_upcoming import QueueReshuffleRequest
from app.routes.deps import ServicesDep
from app.sources_media import SourceResolveError
from app.sources_rss import RssFetchError

router = APIRouter(tags=["sources"])


@router.get("/api/sources", response_model=SourcesListResponse)
async def list_sources(
    svc: ServicesDep,
    only: Literal["all", "sources", "contents"] = Query(default="all"),
) -> SourcesListResponse:
    """Return configured audio sources and/or content subsets."""
    if only == "sources":
        sources = await svc.db.run(svc.db.list_root_sources)
    elif only == "contents":
        sources = await svc.db.run(svc.db.list_contents, None)
    else:
        sources = await svc.db.run(svc.db.list_sources)
    return SourcesListResponse(sources=sources)


@router.post("/api/sources", response_model=Source, status_code=201)
async def create_source(payload: SourcePayload, svc: ServicesDep) -> Source:
    """Create and persist a new audio source."""
    return await svc.db.run(svc.db.create_source, payload)


@router.put("/api/sources/{source_id}", response_model=Source)
async def update_source(
    source_id: str,
    payload: SourcePayload,
    svc: ServicesDep,
) -> Source:
    """Update an existing audio source."""
    return await svc.db.run(svc.db.update_source, source_id, payload)


@router.delete("/api/sources/{source_id}", response_model=ActionOkResponse)
async def delete_source(source_id: str, svc: ServicesDep) -> ActionOkResponse:
    """Delete an unreferenced audio source and any cached podcast files."""
    if svc.podcast_cache is not None:
        await svc.podcast_cache.delete_source_with_cache(source_id)
    else:
        await svc.db.run(svc.db.delete_source, source_id)
    return ActionOkResponse()


@router.post("/api/sources/test", response_model=SourceTestResponse)
async def test_source(
    payload: SourceTestRequest,
    svc: ServicesDep,
) -> SourceTestResponse:
    """Test a radio, NAS folder, or podcast source and return preview data."""
    return await svc.resolver.test_source(payload, svc.current_time())


async def _require_source_type(
    svc: ServicesDep,
    source_id: str,
    expected_type: str,
) -> Source:
    """Return source by ID matching expected_type or raise 404/400 ApiError."""
    source = await svc.db.run(svc.db.get_source, source_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    if source.type != expected_type:
        raise ApiError(400, "invalid_source_type")
    return source


@router.post(
    "/api/sources/{source_id}/rescan", response_model=SourceRescanResponse
)
async def rescan_source(
    source_id: str,
    svc: ServicesDep,
) -> SourceRescanResponse:
    """Force-rescan a local folder source and refresh its active queue."""
    source = await _require_source_type(svc, source_id, "file")
    files = await svc.resolver.list_nas_files(
        source.path or "", bypass_cache=True
    )
    svc.resolver.nas_cache.invalidate_folders()
    await svc.engine.upcoming.reshuffle(
        QueueReshuffleRequest(source_id=source.id)
    )
    return SourceRescanResponse(source_id=source.id, file_count=len(files))


@router.get(
    "/api/sources/{source_id}/episodes", response_model=SourceEpisodesResponse
)
async def list_source_episodes(
    source_id: str,
    svc: ServicesDep,
    bypass_cache: bool = Query(default=False),
) -> SourceEpisodesResponse:
    """Fetch RSS episodes for a podcast source to pick Content episodes."""
    source = await _require_source_type(svc, source_id, "podcast")
    try:
        raw = await svc.resolver.rss.fetch(
            source.url, bypass_cache=bypass_cache
        )
    except RssFetchError as exc:
        raise ApiError(502, exc.code, exc.detail) from exc
    items = [
        EpisodeItem(
            guid=ep.guid,
            title=ep.title,
            url=ep.url,
            published_at=ep.published_at.isoformat()
            if ep.published_at
            else None,
            duration_sec=ep.duration_sec,
        )
        for ep in raw
    ]
    return SourceEpisodesResponse(source_id=source.id, episodes=items)


@router.get(
    "/api/sources/{source_id}/files", response_model=SourceFilesResponse
)
async def list_source_files(
    source_id: str,
    svc: ServicesDep,
    bypass_cache: bool = Query(default=False),
) -> SourceFilesResponse:
    """List relative NAS files under a file source for playlist selection."""
    source = await _require_source_type(svc, source_id, "file")
    try:
        files = await svc.resolver.list_nas_files(
            source.path or "", bypass_cache=bypass_cache
        )
    except SourceResolveError as exc:
        raise ApiError(400, exc.code, exc.detail) from exc
    return SourceFilesResponse(source_id=source.id, files=files)


@router.get("/api/media-folders", response_model=MediaFoldersResponse)
async def list_media_folders(svc: ServicesDep) -> MediaFoldersResponse:
    """List relative NAS subdirectories under MEDIA_DIR up to depth 3."""
    folders = await svc.resolver.list_folders()
    return MediaFoldersResponse(folders=folders)
