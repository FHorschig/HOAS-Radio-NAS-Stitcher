from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response

from app.core_bridge import rc
from app.db import Database
from app.errors import ApiError
from app.models_api import ConfigImportResponse
from app.routes.deps import ServicesDep

router = APIRouter(tags=["config"])
EXPORT_FILENAME = "radio-program-config.json"
SOURCES_EXPORT_FILENAME = "radio-sources.json"
ExportScope = Literal["all", "sources"]


def _run_export_core(
    db_path: str,
    program_id: str | None,
    scope: ExportScope | None,
) -> str:
    """Invoke shared Rust config export and map CoreError to ApiError."""
    try:
        if scope == "sources":
            return str(rc.export_sources_json_from_db(db_path))
        return str(rc.export_config_json_from_db(db_path, program_id))
    except rc.CoreError.NotFound as exc:
        raise ApiError(404, exc.code, exc.detail) from exc
    except rc.CoreError as exc:
        raise ApiError(400, "export_failed", str(exc)) from exc


def _export_sync(
    db: Database,
    program_id: str | None,
    scope: ExportScope | None,
) -> str:
    """Export portable config or sources-only JSON under exclusive gate."""
    with db.io_gate.exclusive():
        db.pool.close()
        return _run_export_core(str(db.db_path), program_id, scope)


def _run_import_core(db_path: str, text: str) -> ConfigImportResponse:
    """Invoke shared Rust config import and map CoreError to ApiError."""
    try:
        res = rc.import_config_json_to_db(db_path, text)
    except rc.CoreError.Validation as exc:
        raise ApiError(400, exc.code, exc.detail) from exc
    except rc.CoreError as exc:
        raise ApiError(400, "import_failed", str(exc)) from exc
    return ConfigImportResponse(
        sources_created=int(res.sources_created),
        sources_deduplicated=int(res.sources_deduplicated),
        sources_skipped_local=int(res.sources_skipped_local),
        contents_created=int(res.contents_created),
        contents_deduplicated=int(res.contents_deduplicated),
        programs_created=int(res.programs_created),
        programs_updated=int(res.programs_updated),
        slots_skipped=int(res.slots_skipped),
    )


def _import_sync(db: Database, text: str) -> ConfigImportResponse:
    """Import portable config JSON and unconditionally invalidate DB cache."""
    with db.io_gate.exclusive():
        db.pool.close()
        try:
            return _run_import_core(str(db.db_path), text)
        finally:
            db.cache.invalidate()


@router.get("/api/config/export")
async def export_config(
    svc: ServicesDep,
    program_id: Annotated[str | None, Query()] = None,
    scope: Annotated[ExportScope | None, Query()] = None,
) -> Response:
    """Export portable config, one program, or sources-only as JSON."""
    if scope == "sources" and program_id is not None:
        raise ApiError(
            400,
            "invalid_export_scope",
            "program_id cannot be combined with scope=sources",
        )
    payload = await svc.db.run(_export_sync, svc.db, program_id, scope)
    filename = (
        SOURCES_EXPORT_FILENAME if scope == "sources" else EXPORT_FILENAME
    )
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(
        content=payload, media_type="application/json", headers=headers
    )


@router.post("/api/config/import", response_model=ConfigImportResponse)
async def import_config(
    request: Request,
    svc: ServicesDep,
) -> ConfigImportResponse:
    """Import portable programs and sources JSON with URL deduplication."""
    raw = (await request.body()).decode("utf-8", errors="replace")
    summary = await svc.db.run(_import_sync, svc.db, raw)
    if summary.programs_created > 0 or summary.programs_updated > 0:
        await svc.engine.on_program_changed()
    return summary
