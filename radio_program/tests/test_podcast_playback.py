import asyncio
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx

from app.db import Database
from app.db_schema import ARD_0630_URL
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.engine_plan_builder import TrackPlanBuilder
from app.engine_state import EngineConfig, RetryConfig
from app.models import ProgramUpdate, SourcePayload
from app.models_api import StatusResponse
from app.pcm import CHUNK_BYTES
from app.scheduler import SlotCandidate
from app.selector import TrackQueueManager
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import BERLIN_TZ, FakeProcess, berlin_dt, make_source

FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <item>
      <guid>g1</guid>
      <title>Ep One</title>
      <pubDate>Mon, 02 Mar 2026 06:00:00 +0100</pubDate>
      <itunes:duration>02:00</itunes:duration>
      <enclosure url="https://cdn.example.com/ep1.mp3" type="audio/mpeg" />
    </item>
    <item>
      <guid>g2</guid>
      <title>Ep Two</title>
      <pubDate>Mon, 02 Mar 2026 06:30:00 +0100</pubDate>
      <itunes:duration>02:00</itunes:duration>
      <enclosure url="https://cdn.example.com/ep2.mp3" type="audio/mpeg" />
    </item>
  </channel>
</rss>"""

EP1_URL = "https://cdn.example.com/ep1.mp3"
EP2_URL = "https://cdn.example.com/ep2.mp3"
CUSTOM_RSS_URL = "https://custom.example.com/feed.rss"
STDERR_MSG = "Invalid data found when processing input"
PCM_BYTES = b"\x02\x00\x01\x00" * (CHUNK_BYTES // 4)
EXIT_ERR = 1
FAST_ENGINE_CFG = EngineConfig(
    tick_sec=0.01,
    watchdog_sec=0.2,
    idle_shutdown_sec=0.05,
    retries=RetryConfig(fallback_retry_sec=0.5, silent_retry_sec=0.05),
)


class _TestClock:
    """Deterministic wall-clock + real monotonic timer for podcast tests."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def get_now(self) -> datetime:
        """Return fixed local datetime."""
        return self.now

    def get_mono(self) -> float:
        """Return current monotonic timestamp."""
        return time.monotonic()


async def _dummy_probe(_t: str, _to: float, _h: bool) -> ProbeResult:
    """Return fixed probe result."""
    return ProbeResult(ok=True, duration_sec=120.0)


def _set_program_defaults(
    db: Database,
    default_id: str,
    fallback_id: str,
) -> None:
    """Update active program default and fallback source IDs cleanly."""
    active = db.get_active_program()
    upd = ProgramUpdate(
        name=active.name,
        default_source_id=default_id,
        fallback_source_id=fallback_id,
    )
    db.update_program(active.id, upd)


def _setup_podcast_engine(
    tmp_path: Path,
    client: httpx.AsyncClient,
    cmds: list[list[str]],
    procs: list[FakeProcess],
) -> StreamEngine:
    """Configure DB with ard_0630 as default source and wire StreamEngine."""
    db = Database(tmp_path / "radio.db")
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    src = db.get_source("ard_0630")
    assert src is not None
    db.update_source(
        "ard_0630",
        SourcePayload(
            name=src.name,
            type="podcast",
            url=src.url,
            podcast_order="oldest_first",
            podcast_age_filter="all",
        ),
    )
    _set_program_defaults(db, "ard_0630", "br3_live")
    return _build_engine(db, media, client, (cmds, procs))


def _build_engine(
    db: Database,
    media: Path,
    client: httpx.AsyncClient,
    rec: tuple[list[list[str]], list[FakeProcess]],
) -> StreamEngine:
    """Assemble StreamEngine capturing FFmpeg commands and FakeProcesses."""
    cmds, procs = rec

    async def factory(cmd: list[str], need_stdin: bool) -> FakeProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            cmds.append(cmd)
            procs.append(proc)
            proc.push_pcm(PCM_BYTES)
        return proc

    clock = _TestClock(berlin_dt(2026, 3, 2, 10, 0))
    res = SourceResolver(media, BERLIN_TZ, client, probe_fn=_dummy_probe)
    opts = EngineOptions(
        FAST_ENGINE_CFG, factory, clock.get_now, clock.get_mono
    )
    deps = EngineDeps(
        db,
        res,
        BERLIN_TZ,
        "Europe/Berlin",
        "http://127.0.0.1:8000/stream.mp3",
        opts,
    )
    return StreamEngine(deps)


async def _wait_status(
    eng: StreamEngine,
    pred: Callable[[StatusResponse], bool],
    desc: str,
) -> StatusResponse:
    """Poll engine status until predicate holds or raise AssertionError."""
    for _ in range(100):
        st = await eng.get_status()
        if pred(st):
            return st
        await asyncio.sleep(0.005)
    raise AssertionError(f"Timed out waiting for status: {desc}")


async def test_default_podcast_resolves_enclosure_and_advances_to_fallback(
    tmp_path: Path,
) -> None:
    """Default podcast resolves enclosure URLs cleanly then falls back."""
    cmds: list[list[str]] = []
    procs: list[FakeProcess] = []
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=FEED_XML))
    async with httpx.AsyncClient(transport=tr) as client:
        eng = _setup_podcast_engine(tmp_path, client, cmds, procs)
        gen = eng.subscribe()
        try:
            assert await anext(gen) == b"ID3_FAKE_MP3"
            await _verify_episode_progression(eng, cmds, procs)
        finally:
            await gen.aclose()  # type: ignore[attr-defined]
            await eng.shutdown()


async def _verify_episode_progression(
    eng: StreamEngine,
    cmds: list[list[str]],
    procs: list[FakeProcess],
) -> None:
    """Assert Ep One -> Ep Two -> clean br3_live fallback without errors."""
    st1 = await _wait_status(
        eng, lambda s: s.current_title == "Ep One", "Ep One playing"
    )
    assert st1.last_error_code is None
    assert EP1_URL in cmds[-1] and ARD_0630_URL not in cmds[-1]
    procs[-1].finish(0)
    await _wait_status(
        eng, lambda s: s.current_title == "Ep Two", "Ep Two playing"
    )
    assert EP2_URL in cmds[-1]
    procs[-1].finish(0)
    st3 = await _wait_status(
        eng,
        lambda s: s.on_fallback and s.active_source_id == "br3_live",
        "br3_live fallback active",
    )
    assert st3.status_note_code == "no_eligible_episodes"
    assert st3.last_error_code is None


async def test_plan_builder_never_feeds_rss_url_to_radio_builder(
    tmp_path: Path,
) -> None:
    """TrackPlanBuilder guards against podcast candidate with episode=None."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as client:
        res = SourceResolver(tmp_path, BERLIN_TZ, client, probe_fn=_dummy_probe)
        builder = TrackPlanBuilder(res, TrackQueueManager())
        src = make_source("ard_0630", "podcast", url=ARD_0630_URL)
        plan, err = await builder.build(
            "prog", SlotCandidate(src, True, episode=None), None, False
        )
        assert plan is None
        assert err == ("no_eligible_episodes", src.name)


async def test_decode_failure_includes_ffmpeg_stderr_detail(
    tmp_path: Path,
) -> None:
    """Failed FFmpeg stderr lines propagate to StatusResponse detail."""
    db = Database(tmp_path / "radio.db")
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    _set_program_defaults(db, "br3_live", "antenne_bayern")
    eng = await _spawn_failing_then_ok_engine(db, media)
    gen = eng.subscribe()
    try:
        assert await anext(gen) == b"ID3_FAKE_MP3"
        st = await _wait_status(
            eng,
            lambda s: s.last_error_code == "decode_failed",
            "decode_failed error reported",
        )
        assert STDERR_MSG in (st.last_error_detail or "")
    finally:
        await gen.aclose()  # type: ignore[attr-defined]
        await eng.shutdown()


async def _spawn_failing_then_ok_engine(
    db: Database,
    media: Path,
) -> StreamEngine:
    """Build StreamEngine whose first input fails with stderr, second works."""
    inputs: list[int] = []

    async def factory(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            inputs.append(1)
            if len(inputs) == 1:
                proc.stderr.feed_data(f"{STDERR_MSG}\n".encode())
                proc.finish(EXIT_ERR)
            else:
                proc.push_pcm(PCM_BYTES)
        return proc

    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    client = httpx.AsyncClient(transport=tr)
    res = SourceResolver(media, BERLIN_TZ, client, probe_fn=_dummy_probe)
    opts = EngineOptions(config=FAST_ENGINE_CFG, subprocess_factory=factory)
    return StreamEngine(
        EngineDeps(
            db,
            res,
            BERLIN_TZ,
            "Europe/Berlin",
            "http://127.0.0.1:8000/stream.mp3",
            opts,
        )
    )


def test_existing_db_backfills_empty_ard_0630_url_and_preserves_custom(
    tmp_path: Path,
) -> None:
    """Startup backfills blank ard_0630 URL without overwriting custom URLs."""
    db_path = tmp_path / "radio.db"
    Database(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE sources SET url = '' WHERE id = 'ard_0630'")
        conn.commit()
    reloaded = Database(db_path)
    src = reloaded.get_source("ard_0630")
    assert src is not None and src.url == ARD_0630_URL
    reloaded.update_source(
        "ard_0630",
        SourcePayload(name=src.name, type="podcast", url=CUSTOM_RSS_URL),
    )
    again = Database(db_path).get_source("ard_0630")
    assert again is not None and again.url == CUSTOM_RSS_URL
