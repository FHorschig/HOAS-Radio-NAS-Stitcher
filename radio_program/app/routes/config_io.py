from fastapi import APIRouter, Query, Request, Response

from app.core_bridge import rc
from app.errors import ApiError
from app.models_api import ConfigImportResponse
from app.routes.deps import ServicesDep

router = APIRouter(tags=["config"])
EXPORT_FILENAME = "radio-program-config.json"


def _export_sync(db_path: str, program_id: str | None) -> str:
    """Export portable config JSON via shared Rust core."""
    try:
        return str(rc.export_config_json_from_db(db_path, program_id))
    except rc.CoreError.NotFound as exc:
        raise ApiError(404, exc.code, exc.detail) from exc
    except rc.CoreError as exc:
        raise ApiError(400, "export_failed", str(exc)) from exc


def _import_sync(db_path: str, text: str) -> ConfigImportResponse:
    """Import portable config JSON via shared Rust core."""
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


@router.get("/api/config/export")
async def export_config(
    svc: ServicesDep,
    program_id: str | None = Query(default=None),
) -> Response:
    """Export programs and portable sources (skipping local folders) as JSON."""
    payload = await svc.db.run(_export_sync, str(svc.db.db_path), program_id)
    headers = {
        "Content-Disposition": f'attachment; filename="{EXPORT_FILENAME}"'
    }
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
    summary = await svc.db.run(_import_sync, str(svc.db.db_path), raw)
    if summary.programs_created > 0 or summary.programs_updated > 0:
        await svc.engine.on_program_changed()
    return summary
