from fastapi import APIRouter

from app.models import Source, SourcePayload, SourceTestRequest
from app.models_api import (
    ActionOkResponse,
    MediaFoldersResponse,
    SourcesListResponse,
    SourceTestResponse,
)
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


@router.get("/api/media-folders", response_model=MediaFoldersResponse)
async def list_media_folders(svc: ServicesDep) -> MediaFoldersResponse:
    """List relative NAS subdirectories under MEDIA_DIR up to depth 3."""
    folders = await svc.resolver.list_folders()
    return MediaFoldersResponse(folders=folders)
