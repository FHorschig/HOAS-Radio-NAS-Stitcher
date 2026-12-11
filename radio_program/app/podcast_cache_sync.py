import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx

from app.content_helpers import history_source_id
from app.db import Database
from app.models import Source
from app.models_cache import ContentPrecacheResponse
from app.podcast_cache_bg import PodcastCacheBg
from app.podcast_cache_io import (
    CachedTarget,
    build_cache_upsert,
    cache_file_name,
    calc_download_cap,
    download_audio_file,
    stats_to_response,
)
from app.scheduler import EpisodeInfo
from app.sources import SourceResolver
from app.sources_rss import RssFetchError

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncDeps:
    """Shared dependencies for PodcastCacheSync worker operations."""

    cache_dir: Path
    db: Database
    resolver: SourceResolver
    http: httpx.AsyncClient
    bg: PodcastCacheBg


class PodcastCacheSync:
    """Resolves and downloads unplayed podcast episodes under cache caps."""

    def __init__(self, deps: SyncDeps) -> None:
        """Bind storage, database, RSS resolver, HTTP client, and bg lock."""
        self._d = deps

    async def resolve_cached_path(
        self, source_id: str, guid: str
    ) -> Path | None:
        """Return existing non-empty local audio Path or None."""
        row = await self._d.db.run(
            self._d.db.podcast_cache.get, source_id, guid
        )
        if row is None:
            return None
        candidate = self._d.cache_dir / row.file_name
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
        played = await self._d.db.run(
            self._d.db.podcast_cache.list_played_guids, hist_sid
        )
        now = datetime.now(self._d.resolver.local_tz)
        try:
            return await self._d.resolver.get_eligible_episodes(
                content, played, now, bypass_cache=bypass_cache
            )
        except RssFetchError as exc:
            LOGGER.warning("Podcast precache RSS error: %s", exc)
            return []

    async def _current_total_bytes(self) -> int:
        """Compute current stored podcast cache size in bytes."""
        items = await self._d.db.run(self._d.db.podcast_cache.list_all)
        return sum(max(0, item.file_size_bytes) for item in items)

    async def _download_missing(
        self, hist_sid: str, episodes: list[EpisodeInfo]
    ) -> ContentPrecacheResponse:
        """Download uncached episodes under lock within configured caps."""
        capped = episodes[: self._d.bg.limits.max_episodes_per_content]
        stats = [0, 0, 0]
        async with self._d.bg.lock:
            await self._download_locked(hist_sid, capped, stats)
        return stats_to_response(stats)

    async def _download_locked(
        self, hist_sid: str, capped: list[EpisodeInfo], stats: list[int]
    ) -> None:
        """Verify source exists and download missing episodes while locked."""
        if await self._d.db.run(self._d.db.get_source, hist_sid) is None:
            return
        self._d.cache_dir.mkdir(parents=True, exist_ok=True)
        used = await self._current_total_bytes()
        for ep in capped:
            used = await self._ensure_one(hist_sid, ep, stats, used)

    async def _ensure_one(
        self, hist_sid: str, ep: EpisodeInfo, stats: list[int], used: int
    ) -> int:
        """Download and store one episode if uncached and within byte cap."""
        if await self.resolve_cached_path(hist_sid, ep.guid) is not None:
            stats[1] += 1
            return used
        cap = calc_download_cap(self._d.bg.limits, used)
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
        dest = self._d.cache_dir / target.file_name
        try:
            return await download_audio_file(
                self._d.http, target.episode.url, dest, cap
            )
        except (httpx.HTTPError, OSError) as exc:
            LOGGER.warning("Failed '%s': %s", target.episode.title, exc)
            return None

    async def _persist_cached_row(
        self, target: CachedTarget, size: int
    ) -> bool:
        """Upsert cache metadata or delete orphan file if source vanished."""
        upsert = build_cache_upsert(target, size)
        try:
            await self._d.db.run(self._d.db.podcast_cache.upsert, upsert)
            return True
        except sqlite3.IntegrityError as exc:
            LOGGER.warning("Orphaned download discarded: %s", exc)
            await asyncio.to_thread(
                (self._d.cache_dir / target.file_name).unlink, missing_ok=True
            )
            return False

    async def _download_and_record(
        self, target: CachedTarget, stats: list[int], bounds: tuple[int, int]
    ) -> int:
        """Download episode file and persist DB row or increment failure."""
        used, cap = bounds
        size = await self._safe_download(target, cap)
        if size is None or not await self._persist_cached_row(target, size):
            stats[2] += 1
            return used
        stats[0] += 1
        return used + size
