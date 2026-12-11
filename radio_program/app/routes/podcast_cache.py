from fastapi import APIRouter

from app.errors import ApiError
from app.models import Source
from app.models_cache import (
    ContentPrecacheStatusResponse,
    PodcastCacheClearRequest,
    PodcastCacheClearResponse,
    PodcastCacheListResponse,
    PodcastCacheSettingsPayload,
)
from app.podcast_cache import PodcastCacheManager
from app.routes.deps import ServicesDep

router = APIRouter(tags=["podcast-cache"])


def _require_cache(svc: ServicesDep) -> PodcastCacheManager:
    """Return PodcastCacheManager from AppServices or raise 503."""
    if svc.podcast_cache is None:
        raise ApiError(503, "podcast_cache_unavailable")
    return svc.podcast_cache


async def _require_podcast_content(svc: ServicesDep, content_id: str) -> Source:
    """Load Content entry by ID and ensure it is a child podcast subset."""
    source = await svc.db.run(svc.db.get_source, content_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    if source.type != "podcast" or source.parent_source_id is None:
        raise ApiError(400, "invalid_source_type")
    return source


@router.get(
    "/api/podcast-cache/settings",
    response_model=PodcastCacheSettingsPayload,
)
async def get_podcast_cache_settings(
    svc: ServicesDep,
) -> PodcastCacheSettingsPayload:
    """Return auto_delete_played_episodes boolean setting."""
    enabled = await svc.db.run(svc.db.podcast_cache.get_auto_delete)
    return PodcastCacheSettingsPayload(auto_delete_played_episodes=enabled)


@router.put(
    "/api/podcast-cache/settings",
    response_model=PodcastCacheSettingsPayload,
)
async def update_podcast_cache_settings(
    payload: PodcastCacheSettingsPayload,
    svc: ServicesDep,
) -> PodcastCacheSettingsPayload:
    """Persist auto_delete toggle and purge played cache when enabled."""
    saved = await svc.db.run(
        svc.db.podcast_cache.set_auto_delete,
        payload.auto_delete_played_episodes,
    )
    if saved and svc.podcast_cache is not None:
        await svc.podcast_cache.sweep_played(svc.engine.active_podcast_key())
    return PodcastCacheSettingsPayload(auto_delete_played_episodes=saved)


@router.get(
    "/api/podcast-cache/episodes",
    response_model=PodcastCacheListResponse,
)
async def list_podcast_cache_episodes(
    svc: ServicesDep,
) -> PodcastCacheListResponse:
    """List all locally downloaded podcast episodes and total size."""
    return await _require_cache(svc).list_state()


@router.post(
    "/api/podcast-cache/clear",
    response_model=PodcastCacheClearResponse,
)
async def clear_podcast_cache(
    payload: PodcastCacheClearRequest,
    svc: ServicesDep,
) -> PodcastCacheClearResponse:
    """Delete selected downloaded podcast episodes, keeping deselected ones."""
    return await _require_cache(svc).delete_selected(payload.episodes)


@router.post(
    "/api/contents/{content_id}/precache",
    status_code=202,
    response_model=ContentPrecacheStatusResponse,
)
async def precache_content_episodes(
    content_id: str,
    svc: ServicesDep,
) -> ContentPrecacheStatusResponse:
    """Schedule non-blocking download of unplayed Content episodes."""
    source = await _require_podcast_content(svc, content_id)
    return _require_cache(svc).schedule_content_sync(source, bypass_cache=True)


@router.get(
    "/api/contents/{content_id}/precache",
    response_model=ContentPrecacheStatusResponse,
)
async def get_precache_content_status(
    content_id: str,
    svc: ServicesDep,
) -> ContentPrecacheStatusResponse:
    """Poll background pre-cache status and counters for content_id."""
    await _require_podcast_content(svc, content_id)
    return _require_cache(svc).get_precache_status(content_id)
