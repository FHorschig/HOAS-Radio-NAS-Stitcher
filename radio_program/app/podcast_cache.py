import asyncio
import logging
from datetime import datetime
from pathlib import Path

import httpx

from app.content_helpers import history_source_id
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
    CachedTarget,
    PodcastCacheLimits,
    build_cache_list_response,
    build_cache_upsert,
    cache_file_name,
    calc_download_cap,
    download_audio_file,
    played_cache_keys,
    remove_cached_files,
    stats_to_response,
)
from app.scheduler import EpisodeInfo
from app.sources import SourceResolver
from app.sources_rss import RssFetchError

__all__ = ["PodcastCacheLimits", "PodcastCacheManager", "cache_file_name"]
LOGGER = logging.getLogger(__name__)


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
        self._resolver = resolver
        self._http = http_client
        cb = SyncCallbacks(
            self._list_contents, self.sync_content, self.sweep_played
        )
        self._bg = PodcastCacheBg(cb)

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
        row = await self._db.run(self._db.podcast_cache.get, source_id, guid)
        if row is None:
            return None
        candidate = self.cache_dir / row.file_name
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
        return None

    async def sync_content(
        self, content: Source, bypass_cache: bool = False
    ) -> ContentPrecacheResponse:
        """Download unplayed episodes matching a podcast Content subset."""
        if content.type != "podcast":
            return ContentPrecacheResponse(
                downloaded_count=0, cached_count=0, failed_count=0
            )
        hist_sid = history_source_id(content)
        eps = await self._fetch_eligible_eps(content, hist_sid, bypass_cache)
        return await self._download_missing(hist_sid, eps)

    async def _fetch_eligible_eps(
        self, content: Source, hist_sid: str, bypass_cache: bool
    ) -> list[EpisodeInfo]:
        """Fetch RSS episodes filtered by content window & played GUIDs."""
        played = await self._db.run(
            self._db.podcast_cache.list_played_guids, hist_sid
        )
        now = datetime.now(self._resolver.local_tz)
        try:
            return await self._resolver.get_eligible_episodes(
                content, played, now, bypass_cache=bypass_cache
            )
        except RssFetchError as exc:
            LOGGER.warning("Podcast precache RSS error: %s", exc)
            return []

    async def _current_total_bytes(self) -> int:
        """Compute current stored podcast cache size in bytes."""
        items = await self._db.run(self._db.podcast_cache.list_all)
        return sum(max(0, item.file_size_bytes) for item in items)

    async def _download_missing(
        self, hist_sid: str, episodes: list[EpisodeInfo]
    ) -> ContentPrecacheResponse:
        """Download uncached episodes under lock within configured caps."""
        capped = episodes[: self.limits.max_episodes_per_content]
        stats = [0, 0, 0]
        async with self._bg.lock:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            used = await self._current_total_bytes()
            for ep in capped:
                used = await self._ensure_one(hist_sid, ep, stats, used)
        return stats_to_response(stats)

    async def _ensure_one(
        self, hist_sid: str, ep: EpisodeInfo, stats: list[int], used: int
    ) -> int:
        """Download and store one episode if uncached and within byte cap."""
        if await self.resolve_cached_path(hist_sid, ep.guid) is not None:
            stats[1] += 1
            return used
        cap = calc_download_cap(self.limits, used)
        if cap <= 0:
            LOGGER.warning("Podcast cache byte limit reached; skip %s", ep.guid)
            return used
        fname = cache_file_name(hist_sid, ep.guid, ep.url)
        return await self._download_and_record(
            CachedTarget(hist_sid, ep, fname), stats, (used, cap)
        )

    async def _safe_download(
        self, target: CachedTarget, cap: int
    ) -> int | None:
        """Download episode to cache dir, logging & returning None on error."""
        dest = self.cache_dir / target.file_name
        try:
            return await download_audio_file(
                self._http, target.episode.url, dest, cap
            )
        except (httpx.HTTPError, OSError) as exc:
            LOGGER.warning("Failed '%s': %s", target.episode.title, exc)
            return None

    async def _download_and_record(
        self, target: CachedTarget, stats: list[int], bounds: tuple[int, int]
    ) -> int:
        """Download episode file and persist DB row or increment failure."""
        used, cap = bounds
        size = await self._safe_download(target, cap)
        if size is None:
            stats[2] += 1
            return used
        upsert = build_cache_upsert(target, size)
        await self._db.run(self._db.podcast_cache.upsert, upsert)
        stats[0] += 1
        return used + size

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

    async def delete_selected(
        self, keys: list[PodcastCacheKey]
    ) -> PodcastCacheClearResponse:
        """Delete selected cached DB rows and remove their audio files."""
        names = await self._db.run(self._db.podcast_cache.delete_many, keys)
        freed = await asyncio.to_thread(
            remove_cached_files, self.cache_dir, names
        )
        return PodcastCacheClearResponse(
            deleted_count=len(names), freed_bytes=freed
        )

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
        if not await self._db.run(self._db.podcast_cache.get_auto_delete):
            return PodcastCacheClearResponse(deleted_count=0, freed_bytes=0)
        items = await self._db.run(self._db.podcast_cache.list_all)
        return await self.delete_selected(played_cache_keys(items, exclude_key))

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
