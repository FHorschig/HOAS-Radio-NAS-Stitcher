from fastapi import APIRouter

from app.errors import ApiError
from app.models import Source, SourcePayload, SourceTestRequest
from app.models_api import (
    ActionOkResponse,
    MediaFoldersResponse,
    SourceRescanResponse,
    SourcesListResponse,
    SourceTestResponse,
)
from app.models_upcoming import QueueReshuffleRequest
from app.routes.deps import ServicesDep

router = APIRouter(tags=["sources"])


@router.get("/api/sources", response_model=SourcesListResponse)
async def list_sources(svc: ServicesDep) -> SourcesListResponse:
    """Return all configured audio sources."""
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
    """Delete an unreferenced audio source."""
    await svc.db.run(svc.db.delete_source, source_id)
    return ActionOkResponse()


@router.post("/api/sources/test", response_model=SourceTestResponse)
async def test_source(
    payload: SourceTestRequest,
    svc: ServicesDep,
) -> SourceTestResponse:
    """Test a radio, NAS folder, or podcast source and return preview data."""
    return await svc.resolver.test_source(payload, svc.current_time())


async def _require_file_source(svc: ServicesDep, source_id: str) -> Source:
    """Return file source by ID or raise 404/400 ApiError."""
    source = await svc.db.run(svc.db.get_source, source_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    if source.type != "file":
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
    source = await _require_file_source(svc, source_id)
    files = await svc.resolver.list_nas_files(
        source.path or "", bypass_cache=True
    )
    svc.resolver.nas_cache.invalidate_folders()
    await svc.engine.upcoming.reshuffle(
        QueueReshuffleRequest(source_id=source.id)
    )
    return SourceRescanResponse(source_id=source.id, file_count=len(files))


@router.get("/api/media-folders", response_model=MediaFoldersResponse)
async def list_media_folders(svc: ServicesDep) -> MediaFoldersResponse:
    """List relative NAS subdirectories under MEDIA_DIR up to depth 3."""
    folders = await svc.resolver.list_folders()
    return MediaFoldersResponse(folders=folders)
