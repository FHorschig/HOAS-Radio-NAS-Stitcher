import asyncio
import hashlib
import logging
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.content_helpers import history_source_id
from app.db import Database
from app.db_podcast_cache import CachedEpisodeUpsert
from app.models import Source
from app.models_cache import (
    ContentPrecacheResponse,
    PodcastCacheClearResponse,
    PodcastCacheKey,
    PodcastCacheListResponse,
)
from app.proc_utils import USER_AGENT, cancel_task
from app.scheduler import EpisodeInfo
from app.sources import SourceResolver
from app.sources_rss import RssFetchError

LOGGER = logging.getLogger(__name__)
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac"}


def _safe_audio_ext(url: str) -> str:
    """Return a validated lowercase audio extension from URL or .mp3."""
    ext = Path(urlparse(url).path).suffix.lower()
    return ext if ext in AUDIO_EXTS else ".mp3"


def cache_file_name(source_id: str, guid: str, url: str) -> str:
    """Build collision-free deterministic filename for a cached episode."""
    digest = hashlib.sha256(f"{source_id}\n{guid}".encode()).hexdigest()[:24]
    return f"{digest}{_safe_audio_ext(url)}"


async def _stream_to_tmp(http: httpx.AsyncClient, url: str, tmp: Path) -> int:
    """Stream HTTP body into temporary file and return written byte count."""
    size = 0
    async with http.stream(
        "GET",
        url,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=60.0,
    ) as resp:
        resp.raise_for_status()
        with tmp.open("wb") as handle:
            async for chunk in resp.aiter_bytes():
                handle.write(chunk)
                size += len(chunk)
    return size


async def _download_audio_file(
    http: httpx.AsyncClient, url: str, dest: Path
) -> int:
    """Stream podcast audio from url into dest atomically; return bytes."""
    tmp = dest.with_suffix(f"{dest.suffix}.part")
    try:
        size = await _stream_to_tmp(http, url, tmp)
        os.replace(tmp, dest)
        return size
    except (httpx.HTTPError, OSError):
        tmp.unlink(missing_ok=True)
        raise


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
        self._tasks: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()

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

    async def _download_missing(
        self, hist_sid: str, episodes: list[EpisodeInfo]
    ) -> ContentPrecacheResponse:
        """Download any episode not yet stored locally under lock."""
        async with self._lock:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            stats = [0, 0, 0]
            for ep in episodes:
                await self._ensure_one(hist_sid, ep, stats)
        return ContentPrecacheResponse(
            downloaded_count=stats[0],
            cached_count=stats[1],
            failed_count=stats[2],
        )

    async def _ensure_one(
        self, hist_sid: str, ep: EpisodeInfo, stats: list[int]
    ) -> None:
        """Download and persist one episode if not already cached on disk."""
        if await self.resolve_cached_path(hist_sid, ep.guid) is not None:
            stats[1] += 1
            return
        fname = cache_file_name(hist_sid, ep.guid, ep.url)
        await self._download_and_record(hist_sid, ep, fname, stats)

    async def _download_and_record(
        self, hist_sid: str, ep: EpisodeInfo, fname: str, stats: list[int]
    ) -> None:
        """Download episode file and persist DB row or increment failure."""
        try:
            size = await _download_audio_file(
                self._http, ep.url, self.cache_dir / fname
            )
        except (httpx.HTTPError, OSError) as exc:
            LOGGER.warning("Failed downloading '%s': %s", ep.title, exc)
            stats[2] += 1
            return
        await self._save_entry(hist_sid, ep, fname, size)
        stats[0] += 1

    async def _save_entry(
        self, hist_sid: str, ep: EpisodeInfo, fname: str, size: int
    ) -> None:
        """Persist metadata for a newly downloaded episode."""
        rec = CachedEpisodeUpsert(
            source_id=hist_sid,
            file_name=fname,
            file_size_bytes=size,
            episode=ep,
        )
        await self._db.run(self._db.podcast_cache.upsert, rec)

    def schedule_content_sync(self, content: Source) -> None:
        """Launch non-blocking background pre-cache task for a Content."""
        task: asyncio.Task[None] = asyncio.create_task(
            self._run_bg_sync(content)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_bg_sync(self, content: Source) -> None:
        """Execute background pre-caching logging unexpected errors."""
        try:
            await self.sync_content(content)
        except (OSError, httpx.HTTPError) as exc:
            LOGGER.warning("Background podcast precache failed: %s", exc)

    async def list_state(self) -> PodcastCacheListResponse:
        """Return all cached episodes, total byte size, and auto-delete."""
        items = await self._db.run(self._db.podcast_cache.list_all)
        auto_del = await self._db.run(self._db.podcast_cache.get_auto_delete)
        total = sum(max(0, item.file_size_bytes) for item in items)
        return PodcastCacheListResponse(
            episodes=items,
            total_bytes=total,
            auto_delete_played_episodes=auto_del,
        )

    async def delete_selected(
        self, keys: list[PodcastCacheKey]
    ) -> PodcastCacheClearResponse:
        """Delete selected cached DB rows and remove their audio files."""
        names = await self._db.run(self._db.podcast_cache.delete_many, keys)
        freed = 0
        for name in names:
            target = self.cache_dir / name
            if target.is_file():
                freed += target.stat().st_size
                target.unlink(missing_ok=True)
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

    async def shutdown(self) -> None:
        """Cancel any active background download tasks cleanly."""
        for task in list(self._tasks):
            await cancel_task(task)
        self._tasks.clear()
