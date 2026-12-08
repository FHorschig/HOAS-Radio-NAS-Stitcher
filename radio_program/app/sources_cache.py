import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.media_roots import MediaRoots, ensure_media_roots
from app.sources_media import SourceResolveError

LOGGER = logging.getLogger(__name__)
NAS_CACHE_TTL_SEC = 300.0


@dataclass(frozen=True)
class _NasCacheEntry:
    """Cached NAS audio file list with monotonic expiration timestamp."""

    expires_at: float
    files: list[str]


def _log_bg_error(task: asyncio.Task[list[str]]) -> None:
    """Consume background scan exceptions so asyncio never logs unhandled."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        LOGGER.debug("Background NAS scan failed: %s", exc)


async def _cancel_scan(task: asyncio.Task[list[str]]) -> None:
    """Cancel and await an in-flight NAS scan task cleanly."""
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, SourceResolveError, OSError):
        pass


class NasScanCache:
    """Caches NAS directory scans with TTL, dedup, and background refresh."""

    def __init__(
        self,
        media_dir: Path | MediaRoots,
        mono_fn: Callable[[], float] = time.monotonic,
        ttl_sec: float = NAS_CACHE_TTL_SEC,
    ) -> None:
        """Initialize cache for media_dir with clock and TTL seconds."""
        self._roots = ensure_media_roots(media_dir)
        self._mono = mono_fn
        self._ttl = ttl_sec
        self._entries: dict[str, _NasCacheEntry] = {}
        self._inflight: dict[str, asyncio.Task[list[str]]] = {}
        self._folders_entry: _NasCacheEntry | None = None
        self._folders_task: asyncio.Task[list[str]] | None = None

    async def get_files(
        self,
        rel_path: str,
        bypass_cache: bool = False,
    ) -> list[str]:
        """Return relative audio files, caching hits and refreshing stale."""
        self._roots.validate_dir_path(rel_path)
        if not bypass_cache:
            cached = self._lookup_cached(rel_path)
            if cached is not None:
                return cached
        return list(await self._scan_or_join(rel_path, bypass_cache))

    def _lookup_cached(self, rel_path: str) -> list[str] | None:
        """Return non-empty cached list, scheduling refresh if expired."""
        entry = self._entries.get(rel_path)
        if entry is None or not entry.files:
            return None
        if self._mono() >= entry.expires_at:
            self._ensure_inflight(rel_path)
        return list(entry.files)

    async def _scan_or_join(
        self,
        rel_path: str,
        bypass_cache: bool,
    ) -> list[str]:
        """Force fresh scan on bypass or join shared in-flight scan."""
        if bypass_cache:
            return await self._execute_scan(rel_path)
        task = self._ensure_inflight(rel_path)
        return await asyncio.shield(task)

    def _ensure_inflight(self, rel_path: str) -> asyncio.Task[list[str]]:
        """Return existing active scan task or start a new background one."""
        task = self._inflight.get(rel_path)
        if task is not None and not task.done():
            return task
        task = asyncio.create_task(self._run_inflight(rel_path))
        task.add_done_callback(_log_bg_error)
        self._inflight[rel_path] = task
        return task

    async def _run_inflight(self, rel_path: str) -> list[str]:
        """Execute scan and remove inflight handle when done."""
        try:
            return await self._execute_scan(rel_path)
        finally:
            self._inflight.pop(rel_path, None)

    async def _execute_scan(self, rel_path: str) -> list[str]:
        """Run off-thread NAS walk and store updated cache entry."""
        files = await asyncio.to_thread(
            self._roots.scan_audio_files,
            rel_path,
        )
        self._entries[rel_path] = _NasCacheEntry(
            self._mono() + self._ttl,
            files,
        )
        return files

    def warm_paths(self, rel_paths: list[str]) -> None:
        """Trigger non-blocking background scans for configured folders."""
        for path in rel_paths:
            self._ensure_inflight(path)
        self._ensure_folders_inflight()

    def invalidate_folders(self) -> None:
        """Clear cached folder list so new subdirectories are discovered."""
        self._folders_entry = None

    async def get_folders(self) -> list[str]:
        """Return cached subdirectory list, refreshing expired cache async."""
        entry = self._folders_entry
        if entry is not None and len(entry.files) > 1:
            if self._mono() >= entry.expires_at:
                self._ensure_folders_inflight()
            return list(entry.files)
        return list(await asyncio.shield(self._ensure_folders_inflight()))

    def _ensure_folders_inflight(self) -> asyncio.Task[list[str]]:
        """Return existing active folder scan task or start a new one."""
        task = self._folders_task
        if task is not None and not task.done():
            return task
        task = asyncio.create_task(self._run_folders_inflight())
        task.add_done_callback(_log_bg_error)
        self._folders_task = task
        return task

    async def _run_folders_inflight(self) -> list[str]:
        """Run off-thread folder walk, store cache entry, clear handle."""
        try:
            folders = await asyncio.to_thread(
                self._roots.list_media_folders,
            )
            self._folders_entry = _NasCacheEntry(
                self._mono() + self._ttl,
                folders,
            )
            return folders
        finally:
            self._folders_task = None

    async def shutdown(self) -> None:
        """Cancel all in-flight background NAS scans cleanly."""
        tasks = list(self._inflight.values())
        self._inflight.clear()
        if self._folders_task is not None:
            tasks.append(self._folders_task)
            self._folders_task = None
        for task in tasks:
            await _cancel_scan(task)
