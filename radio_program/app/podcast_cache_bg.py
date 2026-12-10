import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from app.models import Source
from app.models_cache import (
    ContentPrecacheResponse,
    ContentPrecacheStatusResponse,
    PodcastCacheClearResponse,
    PodcastCacheKey,
)
from app.podcast_cache_io import (
    PodcastCacheLimits,
    done_precache_status,
    precache_contents,
)
from app.proc_utils import cancel_task

LOGGER = logging.getLogger(__name__)
DEFAULT_PERIODIC_SYNC_SEC = 1800.0
_BG_SYNC_ERRORS = (
    OSError,
    httpx.HTTPError,
    sqlite3.Error,
    ValueError,
    RuntimeError,
)
ActiveKeyFn = Callable[[], PodcastCacheKey | None]


@dataclass(frozen=True)
class SyncCallbacks:
    """Async callbacks linking PodcastCacheBg back to manager & DB."""

    list_contents: Callable[[], Awaitable[list[Source]]]
    sync_content: Callable[[Source, bool], Awaitable[ContentPrecacheResponse]]
    sweep_played: Callable[
        [PodcastCacheKey | None], Awaitable[PodcastCacheClearResponse]
    ]


@dataclass
class _BgTaskState:
    """Mutable asyncio task registry and precache status map."""

    tasks: set[asyncio.Task[None]] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    statuses: dict[str, ContentPrecacheStatusResponse] = field(
        default_factory=dict
    )
    periodic_task: asyncio.Task[None] | None = None
    limits: PodcastCacheLimits = field(default_factory=PodcastCacheLimits)


class PodcastCacheBg:
    """Manages non-blocking pre-cache jobs, periodic sync, and status."""

    def __init__(self, callbacks: SyncCallbacks) -> None:
        """Bind async callbacks and initialize task/lock state."""
        self._cb = callbacks
        self._st = _BgTaskState()

    @property
    def lock(self) -> asyncio.Lock:
        """Return shared asyncio download lock."""
        return self._st.lock

    @property
    def limits(self) -> PodcastCacheLimits:
        """Return configured episode count and storage byte caps."""
        return self._st.limits

    @limits.setter
    def limits(self, value: PodcastCacheLimits) -> None:
        """Override episode count and storage byte caps."""
        self._st.limits = value

    def get_status(self, content_id: str) -> ContentPrecacheStatusResponse:
        """Return latest background pre-cache status for content_id."""
        return self._st.statuses.get(
            content_id,
            ContentPrecacheStatusResponse(content_id=content_id, status="idle"),
        )

    def schedule(
        self, content: Source, bypass_cache: bool = False
    ) -> ContentPrecacheStatusResponse:
        """Schedule non-blocking background pre-cache task for content."""
        existing = self._st.active.get(content.id)
        if existing is not None and not existing.done():
            return self.get_status(content.id)
        status = ContentPrecacheStatusResponse(
            content_id=content.id, status="queued"
        )
        self._st.statuses[content.id] = status
        self._launch(content, bypass_cache)
        return status

    def _launch(self, content: Source, bypass_cache: bool) -> None:
        """Create and track one background pre-cache task."""
        task: asyncio.Task[None] = asyncio.create_task(
            self._run_bg_sync(content, bypass_cache)
        )
        self._st.tasks.add(task)
        self._st.active[content.id] = task
        task.add_done_callback(lambda t: self._on_done(content.id, t))

    def _on_done(self, content_id: str, task: asyncio.Task[None]) -> None:
        """Clean up finished task handles."""
        self._st.tasks.discard(task)
        if self._st.active.get(content_id) is task:
            self._st.active.pop(content_id, None)

    async def _run_bg_sync(self, content: Source, bypass_cache: bool) -> None:
        """Execute background pre-caching logging errors cleanly."""
        self._st.statuses[content.id] = ContentPrecacheStatusResponse(
            content_id=content.id, status="running"
        )
        try:
            res = await self._cb.sync_content(content, bypass_cache)
            self._st.statuses[content.id] = done_precache_status(
                content.id, res
            )
        except _BG_SYNC_ERRORS as exc:
            LOGGER.warning("Background podcast precache failed: %s", exc)
            self._st.statuses[content.id] = ContentPrecacheStatusResponse(
                content_id=content.id, status="error"
            )

    def start_periodic(
        self,
        interval_sec: float = DEFAULT_PERIODIC_SYNC_SEC,
        active_key_fn: ActiveKeyFn | None = None,
    ) -> None:
        """Start periodic sweep and pre-cache sync loop in background."""
        if self._st.periodic_task is not None:
            self._st.periodic_task.cancel()
        task: asyncio.Task[None] = asyncio.create_task(
            self._periodic_loop(interval_sec, active_key_fn)
        )
        self._st.periodic_task = task
        self._st.tasks.add(task)
        task.add_done_callback(self._st.tasks.discard)

    async def _periodic_loop(
        self,
        interval_sec: float,
        active_key_fn: ActiveKeyFn | None,
    ) -> None:
        """Run periodic sweep and precache sync until cancelled."""
        while True:
            await self.run_cycle(active_key_fn)
            await asyncio.sleep(interval_sec)

    async def run_cycle(self, active_key_fn: ActiveKeyFn | None = None) -> None:
        """Execute one sweep + sync pass across precache Podcast Contents."""
        try:
            exclude = active_key_fn() if active_key_fn is not None else None
            await self._cb.sweep_played(exclude)
            for item in precache_contents(await self._cb.list_contents()):
                await self._cb.sync_content(item, False)
        except _BG_SYNC_ERRORS as exc:
            LOGGER.warning("Periodic podcast precache cycle failed: %s", exc)

    async def shutdown(self) -> None:
        """Cancel all active and periodic background download tasks."""
        self._st.periodic_task = None
        for task in list(self._st.tasks):
            await cancel_task(task)
        self._st.tasks.clear()
        self._st.active.clear()
