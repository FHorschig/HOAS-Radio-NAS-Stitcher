from fastapi import APIRouter, Response
from fastapi.responses import StreamingResponse

from app.models_api import (
    ActionOkResponse,
    FadeSettingsPayload,
    LanguageResponse,
    LanguageUpdateRequest,
    StatusResponse,
    VoteRequest,
    VoteResponse,
)
from app.routes.deps import ServicesDep

STREAM_HEADERS = {
    "Content-Type": "audio/mpeg",
    "Cache-Control": "no-cache, no-store",
    "Accept-Ranges": "none",
    "Access-Control-Allow-Origin": "*",
    "X-Accel-Buffering": "no",
}

api_router = APIRouter(tags=["stream-api"])
public_router = APIRouter(tags=["stream-public"])


@api_router.get("/api/status", response_model=StatusResponse)
async def get_status(svc: ServicesDep) -> StatusResponse:
    """Return live header playback, language, vote, and skip status."""
    return await svc.engine.get_status()


@api_router.get("/api/settings", response_model=FadeSettingsPayload)
async def get_settings(svc: ServicesDep) -> FadeSettingsPayload:
    """Return global and same-source crossfade settings."""
    return await svc.db.run(svc.db.get_fade_settings)


@api_router.put("/api/settings", response_model=FadeSettingsPayload)
async def update_settings(
    payload: FadeSettingsPayload,
    svc: ServicesDep,
) -> FadeSettingsPayload:
    """Persist global and same-source crossfade settings in SQLite."""
    return await svc.db.run(svc.db.set_fade_settings, payload)


@api_router.post("/api/stream/skip-slot", response_model=ActionOkResponse)
async def skip_slot(svc: ServicesDep) -> ActionOkResponse:
    """Skip currently active scheduled slot back to default music."""
    await svc.engine.skip_slot()
    return ActionOkResponse()


@api_router.post("/api/stream/skip-song", response_model=ActionOkResponse)
async def skip_song(svc: ServicesDep) -> ActionOkResponse:
    """Skip currently playing local NAS song to the next shuffled track."""
    await svc.engine.skip_song()
    return ActionOkResponse()


@api_router.put("/api/settings/language", response_model=LanguageResponse)
async def set_language(
    payload: LanguageUpdateRequest,
    svc: ServicesDep,
) -> LanguageResponse:
    """Persist UI language preference ('de' or 'en') in SQLite."""
    lang = await svc.db.run(svc.db.set_language, payload.language)
    return LanguageResponse(language=lang)


@api_router.post("/api/votes", response_model=VoteResponse)
async def upsert_vote(payload: VoteRequest, svc: ServicesDep) -> VoteResponse:
    """Record a global thumbs up/down/neutral vote for a local song."""
    state, gen = await svc.db.run(
        svc.db.history.upsert_vote_versioned, payload, svc.engine.now_iso()
    )
    await svc.engine.apply_vote(state, gen)
    return VoteResponse(
        program_id=payload.program_id,
        file_path=state.file_path,
        vote=state.vote,
        like_count=state.like_count,
        hotness=state.effective_hotness,
        effective_weight=state.effective_weight,
    )


@public_router.head("/stream.mp3")
async def head_stream() -> Response:
    """Return Cast-compatible headers without waking FFmpeg."""
    return Response(status_code=200, headers=STREAM_HEADERS)


@public_router.get("/stream.mp3")
async def get_stream(svc: ServicesDep) -> StreamingResponse:
    """Stream continuous stitched MP3 bytes to a Cast or browser client."""
    return StreamingResponse(
        svc.engine.subscribe(),
        media_type="audio/mpeg",
        headers=STREAM_HEADERS,
    )


@public_router.get("/health", response_model=ActionOkResponse)
async def health_check() -> ActionOkResponse:
    """Lightweight health endpoint on the LAN stream server."""
    return ActionOkResponse()
