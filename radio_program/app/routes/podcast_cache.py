from fastapi import APIRouter

from app.errors import ApiError
from app.models_cache import (
    ContentPrecacheResponse,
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
    """Persist auto_delete_played_episodes toggle in SQLite settings."""
    saved = await svc.db.run(
        svc.db.podcast_cache.set_auto_delete,
        payload.auto_delete_played_episodes,
    )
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
    response_model=ContentPrecacheResponse,
)
async def precache_content_episodes(
    content_id: str,
    svc: ServicesDep,
) -> ContentPrecacheResponse:
    """Download unplayed episodes matching a podcast Content window."""
    source = await svc.db.run(svc.db.get_source, content_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    if source.type != "podcast":
        raise ApiError(400, "invalid_source_type")
    return await _require_cache(svc).sync_content(source, bypass_cache=True)
