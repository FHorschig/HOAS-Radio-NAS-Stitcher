import asyncio
import sqlite3
import time
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import AppConfig, PortConfig
from app.content_helpers import ContentConfig
from app.db import Database
from app.db_history import PodcastPlayedRecord
from app.db_podcast_cache import CachedEpisodeUpsert
from app.engine_history import HistoryRecorder
from app.engine_plan_builder import TrackPlanBuilder
from app.engine_state import ActivePlayback, PlaybackTrackers
from app.engine_switch import spawn_worker
from app.main import AppServices, build_services, create_ingress_app
from app.models import ProgramCreate, Source, SourcePayload
from app.models_cache import PodcastCacheKey
from app.podcast_cache import PodcastCacheLimits, PodcastCacheManager
from app.scheduler import EpisodeInfo, SlotCandidate
from app.selector import TrackQueueManager
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import BERLIN_TZ, HTTP_OK, FakeProcess

AUDIO_TODAY = b"ID3TODAYAUDIO123"
AUDIO_OLD = b"ID3OLDAUDIO4567"
EXPECTED_TWO = 2
HTTP_ACCEPTED = 202
HTTP_BAD_REQUEST = 400
POLL_TIMEOUT_SEC = 0.5
CAP_ONE = 1
CAP_BYTES_TOTAL = 20
CAP_BYTES_EP = 16
CAP_LARGE = 100
BELOW_THRESHOLD_SEC = 100.0
AT_THRESHOLD_SEC = 590.0
EP_DURATION_SEC = 600.0


def _build_rss(today_rfc: str) -> str:
    """Build deterministic RSS feed XML with one old and one current episode."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0">'
        "<channel>"
        "<item>"
        "<guid>ep-old</guid><title>Archive Show</title>"
        "<pubDate>Thu, 01 Jan 2026 06:00:00 +0100</pubDate>"
        '<enclosure url="https://cdn.example.com/old.mp3" type="audio/mpeg"/>'
        "</item>"
        "<item>"
        "<guid>ep-today</guid><title>Today Show</title>"
        f"<pubDate>{today_rfc}</pubDate>"
        '<enclosure url="https://cdn.example.com/today.mp3"'
        ' type="audio/mpeg"/>'
        "</item>"
        "</channel></rss>"
    )


async def _dummy_probe(_t: str, _to: float, _h: bool) -> ProbeResult:
    """Return fixed probe duration without spawning ffprobe."""
    return ProbeResult(ok=True, duration_sec=EP_DURATION_SEC)


def _mock_transport(rss_xml: str | None = None) -> httpx.MockTransport:
    """Serve RSS feed and two deterministic MP3 payloads offline."""
    feed = rss_xml or _build_rss("Thu, 10 Dec 2026 06:30:00 +0100")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith(".rss"):
            return httpx.Response(200, text=feed)
        if url.endswith("today.mp3"):
            return httpx.Response(200, content=AUDIO_TODAY)
        if url.endswith("old.mp3"):
            return httpx.Response(200, content=AUDIO_OLD)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


class _MutableMono:
    """Deterministic monotonic clock helper for history threshold tests."""

    def __init__(self, start: float = 100.0) -> None:
        self.val = start

    def now(self) -> float:
        """Return current monotonic seconds."""
        return self.val


async def _fake_factory(
    cmds: list[list[str]], cmd: list[str], _stdin: bool
) -> FakeProcess:
    """Record ffmpeg command arguments and return empty fake process."""
    cmds.append(cmd)
    return FakeProcess(chunks=[b""])


def _seed_precache_sources(db: Database) -> tuple[Source, Source]:
    """Create parent podcast source and today-filtered precache content."""
    parent = db.create_source(
        SourcePayload(
            name="News Feed",
            type="podcast",
            url="https://feed.example.com/news.rss",
        )
    )
    content = db.create_source(
        SourcePayload(
            name="Today Window",
            type="podcast",
            parent_source_id=parent.id,
            podcast_age_filter="today",
            content_config=ContentConfig(
                podcast_mode="filter", precache_episodes=True
            ),
        )
    )
    return parent, content


def _make_precache_manager(
    tmp_path: Path, db: Database, client: httpx.AsyncClient
) -> tuple[SourceResolver, PodcastCacheManager]:
    """Wire resolver and cache manager for local cache tests."""
    resolver = SourceResolver(tmp_path, BERLIN_TZ, client, _dummy_probe)
    mgr = PodcastCacheManager(tmp_path / "podcast_cache", db, resolver, client)
    resolver.podcast_cache = mgr
    return resolver, mgr


async def _build_and_spawn(
    resolver: SourceResolver,
    db: Database,
    candidate: SlotCandidate,
    clock_now: float | None = None,
) -> tuple[ActivePlayback, list[list[str]]]:
    """Build track plan and spawn recording fake worker for playback tests."""
    builder = TrackPlanBuilder(resolver, TrackQueueManager(), db)
    plan, err = await builder.build("standardprogramm", candidate, None, False)
    assert err == (None, None) and plan is not None
    cmds: list[list[str]] = []
    worker = await spawn_worker(
        lambda c, s: _fake_factory(cmds, c, s), plan, lambda: clock_now or 0.0
    )
    tr = PlaybackTrackers(duration_sec=EP_DURATION_SEC)
    return (
        ActivePlayback("standardprogramm", plan, worker, clock_now or 0.0, tr),
        cmds,
    )


def _seed_cached_autodel_file(
    tmp_path: Path, db: Database
) -> tuple[Source, Path]:
    """Create parent source, cached audio file on disk, and DB metadata row."""
    db.podcast_cache.set_auto_delete(True)
    parent = db.create_source(
        SourcePayload(
            name="Feed", type="podcast", url="https://example.com/a.rss"
        )
    )
    cache_dir = tmp_path / "podcast_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    audio_file = cache_dir / "ep.mp3"
    audio_file.write_bytes(AUDIO_TODAY)
    db.podcast_cache.upsert(
        CachedEpisodeUpsert(
            parent.id,
            "ep.mp3",
            len(AUDIO_TODAY),
            EpisodeInfo(
                "g-del",
                "Ep Del",
                "https://cdn.example/today.mp3",
                None,
                EP_DURATION_SEC,
            ),
        )
    )
    return parent, audio_file


def _build_test_services(
    tmp_path: Path, client: httpx.AsyncClient
) -> AppServices:
    """Create isolated AppServices instance for FastAPI route tests."""
    media_dir = tmp_path / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    cfg = AppConfig(
        tmp_path / "data",
        media_dir,
        tmp_path / "opts.json",
        "Europe/Berlin",
        "127.0.0.1",
        None,
        PortConfig(8099, 8000),
    )
    return build_services(cfg, client)


async def _create_cache_content_via_api(
    api_client: httpx.AsyncClient,
) -> tuple[str, str]:
    """Create podcast source and manual episode precache content via API."""
    src = await api_client.post(
        "/api/sources",
        json={
            "name": "CastFeed",
            "type": "podcast",
            "url": "https://cdn.example.com/feed.rss",
        },
    )
    sid = src.json()["id"]
    cnt = await api_client.post(
        "/api/contents",
        json={
            "name": "Selected",
            "type": "podcast",
            "parent_source_id": sid,
            "content_config": {
                "podcast_mode": "episodes",
                "episode_guids": ["ep-old", "ep-today"],
                "precache_episodes": True,
            },
        },
    )
    return sid, cnt.json()["id"]


async def _poll_precache_done(
    api_client: httpx.AsyncClient, cid: str
) -> dict[str, Any]:
    """Yield until background precache job finishes cleanly."""
    deadline = time.monotonic() + POLL_TIMEOUT_SEC
    while time.monotonic() < deadline:
        res = (await api_client.get(f"/api/contents/{cid}/precache")).json()
        if res["status"] in {"done", "error"}:
            return dict(res)
        await asyncio.sleep(0.001)
    raise AssertionError("Precache job did not finish")


async def _verify_route_precache_and_clear(
    api_client: httpx.AsyncClient, sid: str, cid: str
) -> None:
    """Exercise 202 precache trigger, status poll, list, and selective clear."""
    pre = await api_client.post(f"/api/contents/{cid}/precache")
    assert pre.status_code == HTTP_ACCEPTED
    assert pre.json()["status"] in {"queued", "running", "done"}
    st = await _poll_precache_done(api_client, cid)
    assert st["status"] == "done"
    assert st["downloaded_count"] + st["cached_count"] == EXPECTED_TWO
    eps = (await api_client.get("/api/podcast-cache/episodes")).json()[
        "episodes"
    ]
    assert len(eps) == EXPECTED_TWO
    clr = await api_client.post(
        "/api/podcast-cache/clear",
        json={"episodes": [{"source_id": sid, "episode_guid": "ep-old"}]},
    )
    assert clr.status_code == HTTP_OK and clr.json()["deleted_count"] == 1
    after = (await api_client.get("/api/podcast-cache/episodes")).json()
    assert [e["episode_guid"] for e in after["episodes"]] == ["ep-today"]


def test_db_podcast_cache_crud_and_auto_delete_setting(
    tmp_path: Path,
) -> None:
    """Store toggles auto_delete, joins is_played, and deletes selectively."""
    db = Database(tmp_path / "cache.db")
    assert db.podcast_cache.get_auto_delete() is False
    assert db.podcast_cache.set_auto_delete(True) is True
    assert db.podcast_cache.get_auto_delete() is True
    db.podcast_cache.upsert(
        CachedEpisodeUpsert(
            "ard_0630",
            "g1.mp3",
            len(AUDIO_TODAY),
            EpisodeInfo(
                "g1", "Ep 1", "https://cdn.example/1.mp3", None, EP_DURATION_SEC
            ),
        )
    )
    db.podcast_cache.upsert(
        CachedEpisodeUpsert(
            "ard_0630",
            "g2.mp3",
            len(AUDIO_OLD),
            EpisodeInfo("g2", "Ep 2", "https://cdn.example/2.mp3", None, None),
        )
    )
    assert len(db.podcast_cache.list_all()) == EXPECTED_TWO
    key = PodcastCacheKey(source_id="ard_0630", episode_guid="g1")
    assert db.podcast_cache.delete_many([key]) == ["g1.mp3"]
    assert db.podcast_cache.get("ard_0630", "g1") is None
    assert db.podcast_cache.get("ard_0630", "g2") is not None


async def test_precache_downloads_selected_window_and_plays_locally(
    tmp_path: Path,
) -> None:
    """Content precache downloads matching window and plays local file."""
    db = Database(tmp_path / "precache.db")
    parent, content = _seed_precache_sources(db)
    now_rfc = datetime.now(BERLIN_TZ).strftime("%a, %d %b %Y %H:%M:%S %z")
    async with httpx.AsyncClient(
        transport=_mock_transport(_build_rss(now_rfc))
    ) as client:
        resolver, mgr = _make_precache_manager(tmp_path, db, client)
        res = await mgr.sync_content(content, bypass_cache=True)
        assert res.downloaded_count == 1 and res.failed_count == 0
        cached = await mgr.resolve_cached_path(parent.id, "ep-today")
        assert cached is not None and cached.read_bytes() == AUDIO_TODAY
        ep = EpisodeInfo("ep-today", "Today Show", "https://x/t.mp3", None)
        active, cmds = await _build_and_spawn(
            resolver, db, SlotCandidate(content, True, ep)
        )
        await active.worker.stop()
        assert not active.plan.is_http and active.plan.media_target == str(
            cached
        )
        assert "-reconnect" not in cmds[0] and str(cached) in cmds[0]


async def _setup_autodel_playback(
    tmp_path: Path, db: Database, client: httpx.AsyncClient, clock: _MutableMono
) -> tuple[Source, Path, HistoryRecorder, ActivePlayback]:
    """Prepare cached file, history recorder, and started playback handle."""
    parent, audio_file = _seed_cached_autodel_file(tmp_path, db)
    resolver, _ = _make_precache_manager(tmp_path, db, client)
    rec = HistoryRecorder(db, resolver, clock.now)
    ep = EpisodeInfo("g-del", "Ep Del", "https://cdn.example/today.mp3", None)
    active, _ = await _build_and_spawn(
        resolver, db, SlotCandidate(parent, True, ep), clock.val
    )
    return parent, audio_file, rec, active


async def test_auto_delete_follows_played_threshold(tmp_path: Path) -> None:
    """Cached file kept below threshold and auto-deleted once played."""
    db = Database(tmp_path / "autodel.db")
    clock = _MutableMono(100.0)
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        parent, audio_file, rec, active = await _setup_autodel_playback(
            tmp_path, db, client, clock
        )
        clock.val = 100.0 + BELOW_THRESHOLD_SEC
        await rec.on_playback_ended(active, False)
        assert (
            audio_file.exists()
            and db.podcast_cache.get(parent.id, "g-del") is not None
        )
        clock.val = 100.0 + AT_THRESHOLD_SEC
        await rec.on_playback_ended(active, False)
        assert (
            not audio_file.exists()
            and db.podcast_cache.get(parent.id, "g-del") is None
        )
        await active.worker.stop()


async def test_podcast_cache_routes_selective_clear_and_precache(
    tmp_path: Path,
) -> None:
    """Routes handle auto-delete setting, precache endpoint, selective clear."""
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        svc = _build_test_services(tmp_path, client)
        transport = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as api_client:
            r_put = await api_client.put(
                "/api/podcast-cache/settings",
                json={"auto_delete_played_episodes": True},
            )
            assert r_put.status_code == HTTP_OK
            assert r_put.json()["auto_delete_played_episodes"] is True
            sid, cid = await _create_cache_content_via_api(api_client)
            await _verify_route_precache_and_clear(api_client, sid, cid)
        await svc.resolver.shutdown()
        await svc.engine.shutdown()


async def _verify_202_while_locked(
    svc: AppServices, api_client: httpx.AsyncClient
) -> None:
    """Assert POST /precache returns 202 queued even while lock is held."""
    assert svc.podcast_cache is not None
    _, cid = await _create_cache_content_via_api(api_client)
    await svc.podcast_cache.lock.acquire()
    pre = await api_client.post(f"/api/contents/{cid}/precache")
    assert pre.status_code == HTTP_ACCEPTED
    assert pre.json()["status"] in {"queued", "running"}
    svc.podcast_cache.lock.release()
    done = await _poll_precache_done(api_client, cid)
    assert done["status"] == "done"


async def test_precache_route_returns_202_while_lock_held(
    tmp_path: Path,
) -> None:
    """POST /precache returns 202 immediately even when sync lock is held."""
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        svc = _build_test_services(tmp_path, client)
        transport = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as api_client:
            await _verify_202_while_locked(svc, api_client)
        await svc.resolver.shutdown()
        await svc.engine.shutdown()


def _seed_all_filter_content(db: Database) -> tuple[Source, Source]:
    """Create parent feed and 'all'-age precache podcast Content."""
    parent = db.create_source(
        SourcePayload(
            name="News", type="podcast", url="https://feed.example/all.rss"
        )
    )
    content = db.create_source(
        SourcePayload(
            name="All Eps",
            type="podcast",
            parent_source_id=parent.id,
            podcast_age_filter="all",
            content_config=ContentConfig(
                podcast_mode="filter", precache_episodes=True
            ),
        )
    )
    return parent, content


async def test_precache_enforces_count_and_byte_caps(tmp_path: Path) -> None:
    """Precache caps episode count and per-episode/total bytes cleanly."""
    db = Database(tmp_path / "caps.db")
    parent, content = _seed_all_filter_content(db)
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        _, mgr = _make_precache_manager(tmp_path, db, client)
        mgr.limits = PodcastCacheLimits(CAP_ONE, CAP_LARGE, CAP_LARGE)
        res1 = await mgr.sync_content(content, bypass_cache=True)
        assert res1.downloaded_count == 1 and res1.failed_count == 0
        await mgr.delete_selected(
            [PodcastCacheKey(source_id=parent.id, episode_guid="ep-today")]
        )
        mgr.limits = PodcastCacheLimits(
            EXPECTED_TWO, CAP_BYTES_TOTAL, CAP_BYTES_EP
        )
        res2 = await mgr.sync_content(content, bypass_cache=True)
        assert res2.downloaded_count == 1 and res2.failed_count == 1
        assert sum(e.file_size_bytes for e in db.podcast_cache.list_all()) <= (
            CAP_BYTES_TOTAL
        )


class _SlowCancelStream(httpx.AsyncByteStream):
    """Async stream yielding one chunk then suspending until cancelled."""

    def __init__(self, started: asyncio.Event, gate: asyncio.Event) -> None:
        self._started = started
        self._gate = gate

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"X" * 70_000
        self._started.set()
        await self._gate.wait()


def _cancel_transport(
    started: asyncio.Event, gate: asyncio.Event, today_rfc: str | None = None
) -> httpx.MockTransport:
    """Transport returning RSS feed and a cancellable slow audio stream."""
    feed = _build_rss(today_rfc or "Thu, 10 Dec 2026 06:30:00 +0100")

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith(".rss"):
            return httpx.Response(200, text=feed)
        return httpx.Response(200, stream=_SlowCancelStream(started, gate))

    return httpx.MockTransport(handler)


async def test_cancel_during_download_cleans_part_file(tmp_path: Path) -> None:
    """Cancelling an in-flight download removes temporary .part file."""
    db = Database(tmp_path / "cancel.db")
    _, content = _seed_all_filter_content(db)
    started, gate = asyncio.Event(), asyncio.Event()
    async with httpx.AsyncClient(
        transport=_cancel_transport(started, gate)
    ) as client:
        _, mgr = _make_precache_manager(tmp_path, db, client)
        task = asyncio.create_task(mgr.sync_content(content))
        await started.wait()
        assert len(list((tmp_path / "podcast_cache").glob("*.part"))) == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list((tmp_path / "podcast_cache").glob("*.part"))
        assert not db.podcast_cache.list_all()


async def _wait_bg_status(mgr: PodcastCacheManager, cid: str) -> str:
    """Yield until background sync finishes cleanly or errors."""
    deadline = time.monotonic() + POLL_TIMEOUT_SEC
    while time.monotonic() < deadline:
        st = mgr.get_precache_status(cid).status
        if st in {"done", "error"}:
            return st
        await asyncio.sleep(0.005)
    raise AssertionError("Background status did not settle")


async def test_bg_sync_records_error_status_on_sqlite_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQLite error during background sync logs & records error status."""
    db = Database(tmp_path / "bg_err.db")
    _, content = _seed_precache_sources(db)

    def _fail_played(_sid: str) -> set[str]:
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(db.podcast_cache, "list_played_guids", _fail_played)
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        _, mgr = _make_precache_manager(tmp_path, db, client)
        mgr.schedule_content_sync(content)
        assert await _wait_bg_status(mgr, content.id) == "error"
        await mgr.shutdown()


def _seed_played_cache_pair(db: Database, cache_dir: Path) -> Source:
    """Insert two cached+played episodes for catch-up sweep verification."""
    parent = db.create_source(
        SourcePayload(name="F", type="podcast", url="https://ex.com/a.rss")
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    for guid in ("g-done", "g-active"):
        (cache_dir / f"{guid}.mp3").write_bytes(AUDIO_TODAY)
        url = f"https://cdn.ex/{guid}.mp3"
        db.podcast_cache.upsert(
            CachedEpisodeUpsert(
                parent.id,
                f"{guid}.mp3",
                len(AUDIO_TODAY),
                EpisodeInfo(guid, guid, url, None),
            )
        )
        db.history.record_podcast(
            PodcastPlayedRecord(
                "standardprogramm", parent.id, guid, guid, url, None
            )
        )
    return parent


async def test_sweep_and_settings_toggle_purge_played_except_active(
    tmp_path: Path,
) -> None:
    """Enabling auto-delete immediately sweeps played cached episodes."""
    db = Database(tmp_path / "sweep.db")
    cache_dir = tmp_path / "podcast_cache"
    parent = _seed_played_cache_pair(db, cache_dir)
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        _, mgr = _make_precache_manager(tmp_path, db, client)
        off_res = await mgr.sweep_played()
        assert off_res.deleted_count == 0
        db.podcast_cache.set_auto_delete(True)
        excl = PodcastCacheKey(source_id=parent.id, episode_guid="g-active")
        res = await mgr.sweep_played(excl)
        assert res.deleted_count == 1
        assert db.podcast_cache.get(parent.id, "g-done") is None
        assert db.podcast_cache.get(parent.id, "g-active") is not None


async def test_enabling_auto_delete_route_sweeps_cached_played(
    tmp_path: Path,
) -> None:
    """PUT /api/podcast-cache/settings true purges already-played episodes."""
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        svc = _build_test_services(tmp_path, client)
        assert svc.podcast_cache is not None
        parent = _seed_played_cache_pair(
            svc.db, tmp_path / "data" / "podcast_cache"
        )
        transport = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as api_client:
            resp = await api_client.put(
                "/api/podcast-cache/settings",
                json={"auto_delete_played_episodes": True},
            )
            assert resp.status_code == HTTP_OK
            assert svc.db.podcast_cache.get(parent.id, "g-done") is None
        await svc.resolver.shutdown()
        await svc.engine.shutdown()


async def test_periodic_sync_cycle_downloads_new_episode(
    tmp_path: Path,
) -> None:
    """run_sync_cycle caches newly matching episode for precache Content."""
    db = Database(tmp_path / "periodic.db")
    parent, _ = _seed_precache_sources(db)
    now_rfc = datetime.now(BERLIN_TZ).strftime("%a, %d %b %Y %H:%M:%S %z")
    async with httpx.AsyncClient(
        transport=_mock_transport(_build_rss(now_rfc))
    ) as client:
        _, mgr = _make_precache_manager(tmp_path, db, client)
        await mgr.run_sync_cycle()
        assert await mgr.resolve_cached_path(parent.id, "ep-today") is not None


async def test_delete_source_cleans_cache_files_and_keeps_when_in_use(
    tmp_path: Path,
) -> None:
    """Deleting source removes cache files; 400 in-use preserves them."""
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        svc = _build_test_services(tmp_path, client)
        parent, audio = _seed_cached_autodel_file(tmp_path / "data", svc.db)
        prog = svc.db.create_program(
            ProgramCreate(name="Busy", source_ids=[parent.id])
        )
        tr = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(transport=tr, base_url="http://t") as api:
            assert (
                await api.delete(f"/api/sources/{parent.id}")
            ).status_code == (HTTP_BAD_REQUEST)
            assert audio.is_file()
            svc.db.delete_program(prog.id)
            assert (
                await api.delete(f"/api/sources/{parent.id}")
            ).status_code == (HTTP_OK)
            assert not audio.exists()
            assert svc.db.podcast_cache.get(parent.id, "g-del") is None
        await svc.resolver.shutdown()
        await svc.engine.shutdown()


async def _run_locked_delete_race(
    mgr: PodcastCacheManager,
    parent: Source,
    content: Source,
    started: asyncio.Event,
    gate: asyncio.Event,
) -> None:
    """Trigger delete_selected mid-download and verify serialized outcome."""
    sync_task = asyncio.create_task(mgr.sync_content(content))
    await started.wait()
    key = PodcastCacheKey(source_id=parent.id, episode_guid="ep-today")
    del_task = asyncio.create_task(mgr.delete_selected([key]))
    for _ in range(4):
        await asyncio.sleep(0)
    assert not del_task.done()
    gate.set()
    sync_res, del_res = await asyncio.gather(sync_task, del_task)
    assert sync_res.downloaded_count == 1 and del_res.deleted_count == 1


async def test_concurrent_delete_selected_waits_for_sync_lock(
    tmp_path: Path,
) -> None:
    """Concurrent delete_selected serializes behind active download lock."""
    db = Database(tmp_path / "lockrace.db")
    parent, content = _seed_precache_sources(db)
    started, gate = asyncio.Event(), asyncio.Event()
    now_rfc = datetime.now(BERLIN_TZ).strftime("%a, %d %b %Y %H:%M:%S %z")
    async with httpx.AsyncClient(
        transport=_cancel_transport(started, gate, now_rfc)
    ) as client:
        _, mgr = _make_precache_manager(tmp_path, db, client)
        await _run_locked_delete_race(mgr, parent, content, started, gate)
        assert not db.podcast_cache.list_all()
        assert not list((tmp_path / "podcast_cache").iterdir())


async def test_precache_route_rejects_root_podcast_source(
    tmp_path: Path,
) -> None:
    """POST /api/contents/{root_id}/precache rejects root podcast sources."""
    async with httpx.AsyncClient(transport=_mock_transport()) as client:
        svc = _build_test_services(tmp_path, client)
        parent, _ = _seed_precache_sources(svc.db)
        tr = httpx.ASGITransport(app=create_ingress_app(svc))
        async with httpx.AsyncClient(transport=tr, base_url="http://t") as api:
            res = await api.post(f"/api/contents/{parent.id}/precache")
            assert res.status_code == HTTP_BAD_REQUEST
            assert res.json()["code"] == "invalid_source_type"
        await svc.resolver.shutdown()
        await svc.engine.shutdown()
