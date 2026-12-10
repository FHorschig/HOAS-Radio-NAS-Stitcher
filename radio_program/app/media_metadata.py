import asyncio
from dataclasses import dataclass
from pathlib import Path

from app.db_metadata import FileMetadataRow, FileMetadataStore
from app.media_roots import MediaRoots
from app.proc_utils import cancel_task
from app.sources_media import ProbeFn, SourceResolveError

DEFAULT_BATCH_WAIT_SEC = 1.5
MAX_CONCURRENT_PROBES = 4
PROBE_TIMEOUT_SEC = 3.0


@dataclass(frozen=True)
class _FileStat:
    """Resolved path and file stats for cache key validation."""

    rel_path: str
    full_path: Path
    mtime_ns: int
    file_size: int


def _stat_one(roots: MediaRoots, rel_path: str) -> _FileStat | None:
    """Resolve and stat a relative media file, returning None if missing."""
    try:
        full = roots.validate_file_path(rel_path)
        if not full.is_file():
            return None
        info = full.stat()
    except (SourceResolveError, OSError):
        return None
    return _FileStat(rel_path, full, info.st_mtime_ns, info.st_size)


def _stat_many(roots: MediaRoots, rel_paths: list[str]) -> list[_FileStat]:
    """Resolve and stat multiple relative media paths off event loop."""
    stats = [_stat_one(roots, path) for path in rel_paths]
    return [item for item in stats if item is not None]


def _matches_cached(row: FileMetadataRow | None, stat: _FileStat) -> bool:
    """Return True when cached mtime_ns and size match current file."""
    return (
        row is not None
        and row.mtime_ns == stat.mtime_ns
        and row.file_size == stat.file_size
        and row.duration_sec is not None
    )


def _harvest_done(
    tasks: dict[str, asyncio.Task[float | None]],
    done: set[asyncio.Task[float | None]],
    hits: dict[str, float | None],
) -> None:
    """Collect finished task durations without propagating probe errors."""
    for rel_path, task in tasks.items():
        if task not in done or task.cancelled():
            continue
        if task.exception() is None:
            hits[rel_path] = task.result()


def _split_mem_hits(
    mem: dict[str, FileMetadataRow],
    stats: list[_FileStat],
) -> tuple[dict[str, float | None], list[_FileStat]]:
    """Split file stats into in-memory hits and remaining misses."""
    hits: dict[str, float | None] = {}
    need_db: list[_FileStat] = []
    for stat in stats:
        row = mem.get(stat.rel_path)
        if _matches_cached(row, stat) and row is not None:
            hits[stat.rel_path] = row.duration_sec
        else:
            need_db.append(stat)
    return hits, need_db


def _merge_db_rows(
    mem: dict[str, FileMetadataRow],
    need_db: list[_FileStat],
    db_rows: dict[str, FileMetadataRow],
    hits: dict[str, float | None],
) -> list[_FileStat]:
    """Merge valid SQLite metadata hits into mem & hits, returning misses."""
    misses: list[_FileStat] = []
    for stat in need_db:
        row = db_rows.get(stat.rel_path)
        if _matches_cached(row, stat) and row is not None:
            mem[stat.rel_path] = row
            hits[stat.rel_path] = row.duration_sec
        else:
            misses.append(stat)
    return misses


class MediaMetadataCache:
    """Bounded async NAS duration prober backed by in-memory & SQLite cache."""

    def __init__(self, roots: MediaRoots, probe: ProbeFn) -> None:
        """Initialize metadata cache without DB store until attached."""
        self._roots = roots
        self._probe = probe
        self._store: FileMetadataStore | None = None
        self._mem: dict[str, FileMetadataRow] = {}
        self._inflight: dict[str, asyncio.Task[float | None]] = {}
        self._sem = asyncio.Semaphore(MAX_CONCURRENT_PROBES)

    def attach_store(self, store: FileMetadataStore) -> None:
        """Attach persistent SQLite FileMetadataStore."""
        self._store = store

    async def get_cached(self, rel_path: str) -> float | None:
        """Return cached duration without spawning ffprobe on a cache miss."""
        stat = await asyncio.to_thread(_stat_one, self._roots, rel_path)
        if stat is None:
            return None
        return await self._lookup_single(stat)

    async def get_or_probe(self, rel_path: str) -> float | None:
        """Return cached duration or probe the local file asynchronously."""
        stat = await asyncio.to_thread(_stat_one, self._roots, rel_path)
        if stat is None:
            return None
        cached = await self._lookup_single(stat)
        if cached is not None:
            return cached
        task = self._ensure_probe_task(stat)
        return await asyncio.shield(task)

    async def _lookup_single(self, stat: _FileStat) -> float | None:
        """Check in-memory cache and SQLite store for one stat."""
        mem_row = self._mem.get(stat.rel_path)
        if _matches_cached(mem_row, stat) and mem_row is not None:
            return mem_row.duration_sec
        if self._store is None:
            return None
        db_row = await asyncio.to_thread(self._store.get, stat.rel_path)
        if _matches_cached(db_row, stat) and db_row is not None:
            self._mem[stat.rel_path] = db_row
            return db_row.duration_sec
        return None

    async def resolve_durations(
        self,
        rel_paths: list[str],
        max_wait_sec: float = DEFAULT_BATCH_WAIT_SEC,
    ) -> tuple[dict[str, float | None], int]:
        """Resolve durations up to max_wait_sec; return (hits, pending)."""
        unique = list(dict.fromkeys(rel_paths))
        if not unique:
            return {}, 0
        hits, misses = await self._partition_cached(unique)
        if not misses:
            return hits, 0
        return await self._await_misses(hits, misses, max_wait_sec)

    async def _partition_cached(
        self,
        rel_paths: list[str],
    ) -> tuple[dict[str, float | None], list[_FileStat]]:
        """Separate cached durations from uncached file stats."""
        stats = await asyncio.to_thread(_stat_many, self._roots, rel_paths)
        hits, need_db = _split_mem_hits(self._mem, stats)
        misses = await self._check_db_rows(need_db, hits)
        return hits, misses

    async def _check_db_rows(
        self,
        need_db: list[_FileStat],
        hits: dict[str, float | None],
    ) -> list[_FileStat]:
        """Check SQLite store for stats absent or stale in memory."""
        if not need_db or self._store is None:
            return need_db
        paths = [s.rel_path for s in need_db]
        db_rows = await asyncio.to_thread(self._store.get_many, paths)
        return _merge_db_rows(self._mem, need_db, db_rows, hits)

    async def _await_misses(
        self,
        hits: dict[str, float | None],
        misses: list[_FileStat],
        max_wait_sec: float,
    ) -> tuple[dict[str, float | None], int]:
        """Start/reuse probe tasks and wait up to max_wait_sec."""
        tasks = {s.rel_path: self._ensure_probe_task(s) for s in misses}
        done, pending = await asyncio.wait(tasks.values(), timeout=max_wait_sec)
        _harvest_done(tasks, done, hits)
        return hits, len(pending)

    def _ensure_probe_task(self, stat: _FileStat) -> asyncio.Task[float | None]:
        """Return existing or newly scheduled probe task for stat."""
        existing = self._inflight.get(stat.rel_path)
        if existing is not None and not existing.done():
            return existing
        task = asyncio.create_task(self._probe_worker(stat))
        self._inflight[stat.rel_path] = task
        return task

    async def _probe_worker(self, stat: _FileStat) -> float | None:
        """Probe file duration under semaphore and clean up inflight entry."""
        try:
            return await self._probe_and_store(stat)
        finally:
            self._inflight.pop(stat.rel_path, None)

    async def _probe_and_store(self, stat: _FileStat) -> float | None:
        """Execute bounded ffprobe call and save measured duration."""
        async with self._sem:
            res = await self._probe(
                str(stat.full_path), PROBE_TIMEOUT_SEC, False
            )
        dur = res.duration_sec if res.ok else None
        if dur is not None:
            await self._save_hit(stat, dur)
        return dur

    async def _save_hit(self, stat: _FileStat, duration_sec: float) -> None:
        """Persist measured duration into memory cache and SQLite store."""
        row = FileMetadataRow(
            file_path=stat.rel_path,
            mtime_ns=stat.mtime_ns,
            file_size=stat.file_size,
            duration_sec=duration_sec,
        )
        self._mem[stat.rel_path] = row
        if self._store is not None:
            await asyncio.to_thread(self._store.upsert, row)

    async def shutdown(self) -> None:
        """Cancel all in-flight duration probe tasks cleanly."""
        tasks = list(self._inflight.values())
        self._inflight.clear()
        for task in tasks:
            await cancel_task(task)
