from typing import Literal

from fastapi import APIRouter, Query

from app.manual_catalog import (
    CatalogQuery,
    enqueue_manual_upcoming,
    fetch_queue_catalog,
    remove_manual_upcoming,
)
from app.models_upcoming import (
    QueueCatalogResponse,
    QueueManualAddRequest,
    QueueManualRemoveRequest,
    QueueMoveRequest,
    QueueRemoveRequest,
    QueueReshuffleRequest,
    QueueRestoreSlotsRequest,
    QueueSkipSlotRequest,
    UpcomingResponse,
)
from app.routes.deps import ServicesDep

router = APIRouter(prefix="/api/stream/upcoming", tags=["upcoming"])


@router.get("", response_model=UpcomingResponse)
async def get_upcoming(
    svc: ServicesDep,
    limit: int = Query(default=30, ge=1, le=100),
) -> UpcomingResponse:
    """Return current playback and next scheduled entries without waking."""
    return await svc.engine.upcoming.get_upcoming(limit=limit)


@router.get("/catalog", response_model=QueueCatalogResponse)
async def get_queue_catalog(
    svc: ServicesDep,
    q: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
    kind: Literal["all", "file", "podcast"] = Query(default="all"),
    refresh: bool = Query(default=False),
) -> QueueCatalogResponse:
    """Search songs and podcast episodes across all root sources."""
    req = CatalogQuery(query=q, limit=limit, kind=kind, refresh=refresh)
    return await fetch_queue_catalog(svc.engine.upcoming, req)


@router.post("/manual", response_model=UpcomingResponse)
async def add_manual_upcoming(
    payload: QueueManualAddRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Queue a song or podcast episode manually (max 5; preempts radio)."""
    return await enqueue_manual_upcoming(svc.engine.upcoming, payload)


@router.post("/manual/remove", response_model=UpcomingResponse)
async def remove_manual_upcoming_route(
    payload: QueueManualRemoveRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Remove a single manually queued item without disturbing others."""
    return await remove_manual_upcoming(svc.engine.upcoming, payload)


@router.post("/move", response_model=UpcomingResponse)
async def move_upcoming(
    payload: QueueMoveRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Reorder one queued NAS track inside the active program's deck."""
    return await svc.engine.upcoming.move_item(payload)


@router.post("/remove", response_model=UpcomingResponse)
async def remove_upcoming(
    payload: QueueRemoveRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Remove one queued NAS track occurrence from the upcoming deck."""
    return await svc.engine.upcoming.remove_item(payload)


@router.post("/reshuffle", response_model=UpcomingResponse)
async def reshuffle_upcoming(
    payload: QueueReshuffleRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Reshuffle upcoming queue(s) for active program cleanly."""
    return await svc.engine.upcoming.reshuffle(payload)


@router.post("/skip-slot", response_model=UpcomingResponse)
async def skip_upcoming_slot(
    payload: QueueSkipSlotRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Skip either the active slot or a future scheduled slot occurrence."""
    return await svc.engine.upcoming.skip_slot_occurrence(payload)


@router.post("/restore-slots", response_model=UpcomingResponse)
async def restore_skipped_slots(
    payload: QueueRestoreSlotsRequest,
    svc: ServicesDep,
) -> UpcomingResponse:
    """Restore future skipped slot occurrences for the active program."""
    return await svc.engine.upcoming.restore_skipped_slots(payload)
