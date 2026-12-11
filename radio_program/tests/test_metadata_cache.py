import asyncio
from pathlib import Path

from app.db import Database
from app.media_metadata import MediaMetadataCache
from app.media_roots import MediaRoots
from app.sources_media import ProbeResult

DUR_INITIAL = 185.0
DUR_UPDATED = 240.0
PROBE_ONE = 1
PROBE_TWO = 2
SHORT_TIMEOUT_SEC = 0.02
POLL_STEP_SEC = 0.002
POLL_ITERS = 50
PENDING_THREE = 3
ZERO = 0


def _make_cache(
    tmp_path: Path,
    probe_fn: object,
) -> tuple[Database, Path, MediaMetadataCache]:
    """Create DB, media dir, and attached MediaMetadataCache."""
    db = Database(tmp_path / "radio.db")
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    cache = MediaMetadataCache(MediaRoots.from_path(media), probe_fn)  # type: ignore[arg-type]
    cache.attach_store(db.metadata)
    return db, media, cache


async def test_sqlite_cache_persists_across_cache_instances(
    tmp_path: Path,
) -> None:
    """First lookup probes once; fresh cache hits SQLite with 0 probes."""
    calls: list[str] = []

    async def fake_probe(t: str, _to: float, _http: bool) -> ProbeResult:
        calls.append(t)
        return ProbeResult(ok=True, duration_sec=DUR_INITIAL)

    db, media, c1 = _make_cache(tmp_path, fake_probe)
    (media / "song.mp3").write_bytes(b"abc")
    assert await c1.get_or_probe("song.mp3") == DUR_INITIAL
    assert len(calls) == PROBE_ONE
    assert db.metadata.get("song.mp3") is not None

    c2 = MediaMetadataCache(MediaRoots.from_path(media), fake_probe)
    c2.attach_store(db.metadata)
    assert await c2.get_or_probe("song.mp3") == DUR_INITIAL
    assert len(calls) == PROBE_ONE


async def test_file_size_change_invalidates_metadata_cache(
    tmp_path: Path,
) -> None:
    """Changing file size invalidates memory and SQLite duration cache."""
    calls: list[int] = []

    async def fake_probe(_t: str, _to: float, _http: bool) -> ProbeResult:
        calls.append(1)
        dur = DUR_INITIAL if len(calls) == PROBE_ONE else DUR_UPDATED
        return ProbeResult(ok=True, duration_sec=dur)

    _, media, cache = _make_cache(tmp_path, fake_probe)
    target = media / "track.mp3"
    target.write_bytes(b"short")
    assert await cache.get_or_probe("track.mp3") == DUR_INITIAL
    target.write_bytes(b"longer-audio-bytes")
    assert await cache.get_or_probe("track.mp3") == DUR_UPDATED
    assert len(calls) == PROBE_TWO


async def _poll_resolved_durations(
    cache: MediaMetadataCache,
    files: list[str],
) -> tuple[dict[str, float], int]:
    """Poll cache.resolve_durations until pending probes drain."""
    hits: dict[str, float] = {}
    pending = PENDING_THREE
    for _ in range(POLL_ITERS):
        hits, pending = await cache.resolve_durations(
            files, max_wait_sec=SHORT_TIMEOUT_SEC
        )
        if pending == ZERO:
            return hits, pending
        await asyncio.sleep(POLL_STEP_SEC)
    return hits, pending


async def test_resolve_durations_timeout_warming_and_shutdown(
    tmp_path: Path,
) -> None:
    """Partial timeout leaves background probes pending cleanly."""
    gate = asyncio.Event()

    async def slow_probe(_t: str, _to: float, _http: bool) -> ProbeResult:
        await gate.wait()
        return ProbeResult(ok=True, duration_sec=DUR_INITIAL)

    _, media, cache = _make_cache(tmp_path, slow_probe)
    files = ["a.mp3", "b.mp3", "c.mp3"]
    for name in files:
        (media / name).write_bytes(b"mp3")
    hits, pending = await cache.resolve_durations(
        files, max_wait_sec=SHORT_TIMEOUT_SEC
    )
    assert not hits and pending == PENDING_THREE
    gate.set()
    hits2, pending2 = await _poll_resolved_durations(cache, files)
    assert pending2 == ZERO
    assert all(hits2[name] == DUR_INITIAL for name in files)
    await cache.shutdown()
