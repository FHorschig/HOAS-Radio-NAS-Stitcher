from fastapi import APIRouter

from app.models_api import (
    ActionOkResponse,
    CastActionRequest,
    CastDevicesResponse,
)
from app.routes.deps import ServicesDep

router = APIRouter(prefix="/api/cast", tags=["cast"])


@router.get("/devices", response_model=CastDevicesResponse)
async def list_cast_devices(
    svc: ServicesDep,
    prewarm: bool = False,
) -> CastDevicesResponse:
    """Return discovered Cast speakers and optionally pre-warm stream."""
    if prewarm:
        await svc.engine.prewarm()
    return await svc.cast_manager.list_devices()


@router.post("/discover", response_model=CastDevicesResponse)
async def discover_cast_devices(svc: ServicesDep) -> CastDevicesResponse:
    """Trigger fresh Cast device discovery."""
    return await svc.cast_manager.discover()


@router.post("/play", response_model=ActionOkResponse)
async def cast_play(
    payload: CastActionRequest,
    svc: ServicesDep,
) -> ActionOkResponse:
    """Pre-warm stream engine and cast active program to receiver."""
    program = await svc.db.run(svc.db.get_active_program)
    await svc.engine.prewarm(wait_ready_sec=svc.engine.cast_prewarm_wait_sec)
    await svc.cast_manager.play(payload.device_id, program.name)
    return ActionOkResponse()


@router.post("/stop", response_model=ActionOkResponse)
async def cast_stop(
    payload: CastActionRequest,
    svc: ServicesDep,
) -> ActionOkResponse:
    """Stop Cast playback on the chosen receiver."""
    await svc.cast_manager.stop(payload.device_id)
    return ActionOkResponse()
