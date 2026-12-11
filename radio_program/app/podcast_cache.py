import asyncio
from pathlib import Path

import httpx

from app.db import Database
from app.models import Source
from app.models_cache import (
    ContentPrecacheResponse,
    ContentPrecacheStatusResponse,
    PodcastCacheClearResponse,
    PodcastCacheKey,
    PodcastCacheListResponse,
)
from app.podcast_cache_bg import (
    DEFAULT_PERIODIC_SYNC_SEC,
    ActiveKeyFn,
    PodcastCacheBg,
    SyncCallbacks,
)
from app.podcast_cache_io import (
    PodcastCacheLimits,
    build_cache_list_response,
    cache_file_name,
    played_cache_keys,
    remove_cached_files,
)
from app.podcast_cache_sync import PodcastCacheSync, SyncDeps
from app.sources import SourceResolver

__all__ = ["PodcastCacheLimits", "PodcastCacheManager", "cache_file_name"]


class PodcastCacheManager:
    """Downloads, resolves, lists, and deletes locally cached podcasts."""

    def __init__(
        self,
        cache_dir: Path,
        db: Database,
        resolver: SourceResolver,
        http_client: httpx.AsyncClient,
    ) -> None:
        """Initialize podcast cache directory, DB store, and HTTP client."""
        self.cache_dir = cache_dir
        self._db = db
        cb = SyncCallbacks(
            self._list_contents, self.sync_content, self.sweep_played
        )
        self._bg = PodcastCacheBg(cb)
        self._sync = PodcastCacheSync(
            SyncDeps(cache_dir, db, resolver, http_client, self._bg)
        )

    @property
    def lock(self) -> asyncio.Lock:
        """Return shared asyncio download lock."""
        return self._bg.lock

    @property
    def limits(self) -> PodcastCacheLimits:
        """Return configured episode count and storage byte caps."""
        return self._bg.limits

    @limits.setter
    def limits(self, value: PodcastCacheLimits) -> None:
        """Override configured episode count and storage byte caps."""
        self._bg.limits = value

    async def _list_contents(self) -> list[Source]:
        """Load configured Content entries asynchronously."""
        return await self._db.run(self._db.list_contents)

    async def resolve_cached_path(
        self, source_id: str, guid: str
    ) -> Path | None:
        """Return existing non-empty local audio Path or None."""
        return await self._sync.resolve_cached_path(source_id, guid)

    async def sync_content(
        self, content: Source, bypass_cache: bool = False
    ) -> ContentPrecacheResponse:
        """Download unplayed episodes matching a podcast Content subset."""
        return await self._sync.sync_content(content, bypass_cache=bypass_cache)

    def schedule_content_sync(
        self, content: Source, bypass_cache: bool = False
    ) -> ContentPrecacheStatusResponse:
        """Schedule non-blocking background pre-cache task for a Content."""
        return self._bg.schedule(content, bypass_cache)

    def get_precache_status(
        self, content_id: str
    ) -> ContentPrecacheStatusResponse:
        """Return latest background pre-cache status for content_id."""
        return self._bg.get_status(content_id)

    async def list_state(self) -> PodcastCacheListResponse:
        """Return all cached episodes, total byte size, and auto-delete."""
        items = await self._db.run(self._db.podcast_cache.list_all)
        auto_del = await self._db.run(self._db.podcast_cache.get_auto_delete)
        return build_cache_list_response(items, auto_del)

    async def _delete_locked(
        self, keys: list[PodcastCacheKey]
    ) -> PodcastCacheClearResponse:
        """Delete DB rows and disk files while caller holds download lock."""
        names = await self._db.run(self._db.podcast_cache.delete_many, keys)
        freed = await asyncio.to_thread(
            remove_cached_files, self.cache_dir, names
        )
        return PodcastCacheClearResponse(
            deleted_count=len(names), freed_bytes=freed
        )

    async def delete_selected(
        self, keys: list[PodcastCacheKey]
    ) -> PodcastCacheClearResponse:
        """Delete selected cached DB rows and remove their audio files."""
        async with self._bg.lock:
            return await self._delete_locked(keys)

    async def auto_delete_if_enabled(
        self, source_id: str, episode_guid: str
    ) -> bool:
        """Delete cached episode when auto_delete_played_episodes is ON."""
        if not await self._db.run(self._db.podcast_cache.get_auto_delete):
            return False
        res = await self.delete_selected(
            [PodcastCacheKey(source_id=source_id, episode_guid=episode_guid)]
        )
        return res.deleted_count > 0

    async def sweep_played(
        self, exclude_key: PodcastCacheKey | None = None
    ) -> PodcastCacheClearResponse:
        """Purge already-played cached episodes when auto-delete is ON."""
        async with self._bg.lock:
            if not await self._db.run(self._db.podcast_cache.get_auto_delete):
                return PodcastCacheClearResponse(deleted_count=0, freed_bytes=0)
            items = await self._db.run(self._db.podcast_cache.list_all)
            return await self._delete_locked(
                played_cache_keys(items, exclude_key)
            )

    async def delete_source_with_cache(self, source_id: str) -> int:
        """Delete source in DB and remove any cascaded cached audio files."""
        async with self._bg.lock:
            items = await self._db.run(self._db.podcast_cache.list_all)
            names = [i.file_name for i in items if i.source_id == source_id]
            await self._db.run(self._db.delete_source, source_id)
            if not names:
                return 0
            return await asyncio.to_thread(
                remove_cached_files, self.cache_dir, names
            )

    def start_periodic_sync(
        self,
        interval_sec: float = DEFAULT_PERIODIC_SYNC_SEC,
        active_key_fn: ActiveKeyFn | None = None,
    ) -> None:
        """Start periodic sweep and pre-cache sync loop in background."""
        self._bg.start_periodic(interval_sec, active_key_fn)

    async def run_sync_cycle(
        self, active_key_fn: ActiveKeyFn | None = None
    ) -> None:
        """Execute one sweep + sync pass across precache Podcast Contents."""
        await self._bg.run_cycle(active_key_fn)

    async def shutdown(self) -> None:
        """Cancel any active and periodic background download tasks."""
        await self._bg.shutdown()
