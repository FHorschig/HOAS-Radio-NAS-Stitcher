from fastapi import APIRouter, Query

from app.errors import ApiError
from app.models import Source, SourcePayload
from app.models_api import ActionOkResponse, ContentsListResponse
from app.routes.deps import ServicesDep

router = APIRouter(tags=["contents"])


def _require_parent_id(payload: SourcePayload) -> SourcePayload:
    """Ensure Content payloads always specify a parent_source_id."""
    if not (payload.parent_source_id or "").strip():
        raise ApiError(400, "parent_source_required")
    return payload


@router.get("/api/contents", response_model=ContentsListResponse)
async def list_contents(
    svc: ServicesDep,
    parent_source_id: str | None = Query(default=None),
) -> ContentsListResponse:
    """Return configured Content subsets, optionally filtered by parent."""
    items = await svc.db.run(svc.db.list_contents, parent_source_id)
    return ContentsListResponse(contents=items)


def _maybe_schedule_precache(svc: ServicesDep, saved: Source) -> Source:
    """Schedule background episode pre-cache when enabled on Podcast Content."""
    cfg = saved.content_config
    if (
        saved.type == "podcast"
        and cfg is not None
        and cfg.precache_episodes
        and svc.podcast_cache is not None
    ):
        svc.podcast_cache.schedule_content_sync(saved)
    return saved


@router.post("/api/contents", response_model=Source, status_code=201)
async def create_content(payload: SourcePayload, svc: ServicesDep) -> Source:
    """Create a new Content subset linked to a parent Source."""
    saved = await svc.db.run(svc.db.create_source, _require_parent_id(payload))
    return _maybe_schedule_precache(svc, saved)


@router.put("/api/contents/{content_id}", response_model=Source)
async def update_content(
    content_id: str,
    payload: SourcePayload,
    svc: ServicesDep,
) -> Source:
    """Update an existing Content subset."""
    saved = await svc.db.run(
        svc.db.update_source, content_id, _require_parent_id(payload)
    )
    return _maybe_schedule_precache(svc, saved)


@router.delete("/api/contents/{content_id}", response_model=ActionOkResponse)
async def delete_content(
    content_id: str,
    svc: ServicesDep,
) -> ActionOkResponse:
    """Delete an unreferenced Content subset."""
    await svc.db.run(svc.db.delete_source, content_id)
    return ActionOkResponse()
