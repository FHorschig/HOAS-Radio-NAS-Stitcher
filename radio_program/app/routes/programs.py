from fastapi import APIRouter

from app.models import ProgramCreate, ProgramDetail, ProgramUpdate
from app.models_api import (
    ActionOkResponse,
    ProgramHistoryResponse,
    ProgramsListResponse,
)
from app.routes.deps import ServicesDep

router = APIRouter(prefix="/api/programs", tags=["programs"])


@router.get("", response_model=ProgramsListResponse)
async def list_programs(svc: ServicesDep) -> ProgramsListResponse:
    """List all saved programs and active program ID."""
    return await svc.db.run(svc.db.list_programs)


@router.post("", response_model=ProgramDetail, status_code=201)
async def create_program(
    payload: ProgramCreate,
    svc: ServicesDep,
) -> ProgramDetail:
    """Create a new program with an empty schedule."""
    return await svc.db.run(svc.db.create_program, payload)


@router.get("/{program_id}", response_model=ProgramDetail)
async def get_program(program_id: str, svc: ServicesDep) -> ProgramDetail:
    """Return full details and slots for one program."""
    return await svc.db.run(svc.db.get_program, program_id)


@router.put("/{program_id}", response_model=ProgramDetail)
async def update_program(
    program_id: str,
    payload: ProgramUpdate,
    svc: ServicesDep,
) -> ProgramDetail:
    """Update a program and its slots atomically, reloading active engine."""
    updated = await svc.db.run(svc.db.update_program, program_id, payload)
    active_id = await svc.db.run(svc.db.get_active_program_id)
    if active_id == program_id:
        await svc.engine.on_program_changed()
    return updated


@router.delete("/{program_id}", response_model=ActionOkResponse)
async def delete_program(program_id: str, svc: ServicesDep) -> ActionOkResponse:
    """Delete a program, auto-switching and reloading engine if active."""
    switched = await svc.db.run(svc.db.delete_program, program_id)
    await svc.engine.forget_program(program_id)
    if switched:
        await svc.engine.on_program_changed()
    return ActionOkResponse()


@router.post("/{program_id}/activate", response_model=ProgramDetail)
async def activate_program(program_id: str, svc: ServicesDep) -> ProgramDetail:
    """Set active program, update live stream if running, and pre-warm."""
    program = await svc.db.run(svc.db.set_active_program_id, program_id)
    await svc.engine.on_program_changed()
    await svc.engine.prewarm()
    return program


@router.get("/{program_id}/history", response_model=ProgramHistoryResponse)
async def get_program_history(
    program_id: str,
    svc: ServicesDep,
) -> ProgramHistoryResponse:
    """Return radio timeframes, music play counts, and played podcasts."""
    return await svc.db.run(svc.db.history.get_program_history, program_id)
