import asyncio
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.engine_encoder import (
    PREROLL_MAX_BYTES,
    OutputEncoder,
    extract_mp3_preroll,
)
from app.engine_mixer import PcmMixer
from app.engine_proc import InputWorker
from app.engine_state import EngineConfig, RetryConfig
from app.engine_wiring import sync_encoder_preroll
from app.errors import ApiError
from app.models import (
    ProgramCreate,
    ProgramSlotInput,
    ProgramUpdate,
    SourcePayload,
)
from app.models_api import FadeSettingsPayload
from app.pcm import CHUNK_BYTES
from app.proc_utils import build_http_input_cmd
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from app.sources_rss import RssFeedClient
from tests.helpers import BERLIN_TZ, HTTP_CONFLICT, FakeProcess, berlin_dt

RSS_EMPTY = "<rss><channel></channel></rss>"
RSS_TWO_EPS = """<rss version="2.0"
 xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
 <channel>
  <item><guid>e1</guid><title>Ep One</title>
   <pubDate>Mon, 02 Mar 2026 07:00:00 +0100</pubDate>
   <itunes:duration>01:00</itunes:duration>
   <enclosure url="https://cdn.example.com/e1.mp3" /></item>
  <item><guid>e2</guid><title>Ep Two</title>
   <pubDate>Mon, 02 Mar 2026 07:30:00 +0100</pubDate>
   <itunes:duration>01:00</itunes:duration>
   <enclosure url="https://cdn.example.com/e2.mp3" /></item>
 </channel></rss>"""

PCM_BLOCK = b"\x01\x00\x02\x00" * (CHUNK_BYTES // 4)
FAST_CFG = EngineConfig(
    tick_sec=0.005,
    watchdog_sec=0.4,
    idle_shutdown_sec=0.015,
    retries=RetryConfig(fallback_retry_sec=0.2, silent_retry_sec=0.02),
)
SLOT_START = 8 * 60
SLOT_END = 8 * 60 + 15
PROBE_WAIT_TRIES = 40
FAKE_MP3_BODY_LEN = 413
PREROLL_GARBAGE_LEN = 100
EXTRA_PREROLL_FRAMES = 4


class _Clock:
    """Mutable test wall-clock and monotonic offset clock."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.offset = 0.0

    def get_now(self) -> datetime:
        """Return current test wall-clock datetime."""
        return self.now

    def get_mono(self) -> float:
        """Return real monotonic time plus test jump offset."""
        return time.monotonic() + self.offset


class FrozenClock:
    """Deterministic manual wall and monotonic test clock."""

    def __init__(self, now: datetime, mono: float = 100.0) -> None:
        self.now = now
        self.mono = mono

    def get_now(self) -> datetime:
        """Return current test wall-clock datetime."""
        return self.now

    def get_mono(self) -> float:
        """Return current frozen monotonic timestamp."""
        return self.mono

    def advance(self, sec: float) -> None:
        """Advance frozen monotonic timestamp by sec seconds."""
        self.mono += sec


async def _probe_60s(_t: str, _to: float, _h: bool) -> ProbeResult:
    """Fake ffprobe returning a 60-second duration."""
    return ProbeResult(ok=True, duration_sec=60.0)


def _make_pcm_factory(
    spawned: list[FakeProcess],
    stall_first_input: bool = False,
) -> object:
    """Build fake subprocess factory emitting PCM on inputs."""
    input_seen: list[int] = []

    async def factory(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            if not (stall_first_input and not input_seen):
                proc.push_pcm(PCM_BLOCK * 10)
            input_seen.append(1)
        spawned.append(proc)
        return proc

    return factory


def _make_engine(
    tmp_path: Path,
    client: httpx.AsyncClient,
    factory: object,
    clock: _Clock,
    rss_ttl_sec: float = 120.0,
) -> tuple[Database, StreamEngine]:
    """Build Database + StreamEngine wired to fake subprocesses and clock."""
    db = Database(tmp_path / "radio.db")
    media_dir = tmp_path / "media"
    media_dir.mkdir(exist_ok=True)
    resolver = SourceResolver(media_dir, BERLIN_TZ, client, probe_fn=_probe_60s)
    resolver.rss = RssFeedClient(
        client, BERLIN_TZ, mono_fn=clock.get_mono, ttl_sec=rss_ttl_sec
    )
    opts = EngineOptions(
        config=FAST_CFG,
        subprocess_factory=factory,  # type: ignore[arg-type]
        now_fn=clock.get_now,
        mono_fn=clock.get_mono,
    )
    deps = EngineDeps(
        db,
        resolver,
        BERLIN_TZ,
        "Europe/Berlin",
        "http://10.0.0.2:8000/stream.mp3",
        opts,
    )
    return db, StreamEngine(deps)


def _seed_nas(tmp_path: Path, names: list[str]) -> None:
    """Create dummy audio files under tmp_path/media."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    for name in names:
        (media / name).write_bytes(b"mp3")


def _configure_podcast_slot(db: Database) -> str:
    """Create empty + active podcast sources and attach queue slot."""
    pod = db.create_source(
        SourcePayload(
            name="Pod",
            type="podcast",
            url="https://feeds.example.com/news",
            podcast_order="oldest_first",
            podcast_age_filter="today",
        )
    )
    empty = db.create_source(
        SourcePayload(
            name="Empty",
            type="podcast",
            url="https://feeds.example.com/empty",
        )
    )
    prog = db.get_active_program()
    slot = ProgramSlotInput(
        id="slot-pod",
        name="News",
        start_minute=SLOT_START,
        end_minute=SLOT_END,
        source_ids=[empty.id, pod.id],
        soft_end=True,
        source_fill_modes={
            empty.id: "next_source",
            pod.id: "end_early",
        },
    )
    db.update_program(
        prog.id,
        ProgramUpdate(
            name=prog.name,
            default_source_id="nas_default",
            fallback_source_id="br3_live",
            slots=[slot],
        ),
    )
    return pod.id


async def _wait_dormant(engine: StreamEngine) -> None:
    """Poll briefly until engine finishes idle shutdown to dormant."""
    for _ in range(150):
        if (await engine.get_status()).state == "dormant":
            return
        await asyncio.sleep(0.002)
    raise AssertionError("Engine did not reach dormant state")


async def test_dormancy_startup_and_idle_shutdown(tmp_path: Path) -> None:
    """0 listeners spawns nothing; 0->1 streams MP3; 1->0 shuts down cleanly."""
    spawned: list[FakeProcess] = []
    _seed_nas(tmp_path, ["track1.mp3"])
    clock = _Clock(berlin_dt(2026, 3, 2, 10, 0))
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    async with httpx.AsyncClient(transport=transport) as client:
        _, engine = _make_engine(
            tmp_path, client, _make_pcm_factory(spawned), clock
        )
        assert not spawned and (await engine.get_status()).state == "dormant"
        gen = engine.subscribe()
        assert await anext(gen) == b"ID3_FAKE_MP3"
        await gen.aclose()
        await _wait_dormant(engine)
        assert (await engine.get_status()).state == "dormant"
        assert all(p.terminated for p in spawned)


async def _start_stream(engine: StreamEngine) -> object:
    """Subscribe one listener, wait for first MP3 chunk + worker boot."""
    gen = engine.subscribe()
    assert await anext(gen) == b"ID3_FAKE_MP3"
    for _ in range(150):
        if (await engine.get_status()).active_source_id is not None:
            return gen
        await asyncio.sleep(0.002)
    raise AssertionError("Worker did not start after subscription")


async def _close_stream(engine: StreamEngine, gen: object) -> None:
    """Close listener generator and shut down engine."""
    await gen.aclose()  # type: ignore[attr-defined]
    await engine.shutdown()


async def test_skip_song_first_third_rule_and_conflict(tmp_path: Path) -> None:
    """Skip song < 1/3 does not count; >= 1/3 counts; skip_slot raises 409."""
    _seed_nas(tmp_path, ["a.mp3", "b.mp3"])
    clock = _Clock(berlin_dt(2026, 3, 2, 10, 0))
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    async with httpx.AsyncClient(transport=transport) as client:
        db, engine = _make_engine(
            tmp_path, client, _make_pcm_factory([]), clock
        )
        gen = await _start_stream(engine)
        with pytest.raises(ApiError) as exc_info:
            await engine.skip_slot()
        assert exc_info.value.status_code == HTTP_CONFLICT
        await _verify_skip_song_thresholds(db, engine, clock)
        await _close_stream(engine, gen)


async def _wait_duration_cached(db: Database, engine: StreamEngine) -> None:
    """Wait briefly until async file duration probe populates db metadata."""
    for _ in range(150):
        path = (await engine.get_status()).current_file_path
        if path and db.metadata.get_many([path]):
            await asyncio.sleep(0)
            return
        await asyncio.sleep(0.002)


async def _verify_skip_song_thresholds(
    db: Database,
    engine: StreamEngine,
    clock: _Clock,
) -> None:
    """Verify skip_song respects 1/3 duration threshold for play_count."""
    prog_id = db.get_active_program().id
    clock.offset += 5.0
    await engine.skip_song()
    assert db.history.get_program_history(prog_id).music == []
    await _wait_duration_cached(db, engine)
    clock.offset += 25.0
    await engine.skip_song()
    assert len(db.history.get_program_history(prog_id).music) == 1


async def test_stall_watchdog_triggers_fallback(tmp_path: Path) -> None:
    """No-PCM stall on primary switches to fallback_source_id."""
    clock = _Clock(berlin_dt(2026, 3, 2, 10, 0))
    transport = httpx.MockTransport(
        lambda _r: httpx.Response(200, text="https://br.de/live.mp3\n")
    )
    async with httpx.AsyncClient(transport=transport) as client:
        db, engine = _make_engine(
            tmp_path, client, _make_pcm_factory([], True), clock
        )
        prog = db.get_active_program()
        db.update_program(
            prog.id,
            ProgramUpdate(
                name=prog.name,
                default_source_id="antenne_bayern",
                fallback_source_id="br3_live",
            ),
        )
        gen = await _start_stream(engine)
        clock.offset += 0.45
        await _wait_source(engine, "br3_live")
        st = await engine.get_status()
        assert st.on_fallback is True and st.active_source_id == "br3_live"
        await _close_stream(engine, gen)


async def test_podcast_queue_overrun_and_completion(tmp_path: Path) -> None:
    """Queue skips empty podcast; soft_end=True overruns cleanly."""
    spawned: list[FakeProcess] = []
    _seed_nas(tmp_path, ["bg.mp3"])
    clock = _Clock(berlin_dt(2026, 3, 2, 8, 5))
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200, text=RSS_EMPTY if "empty" in str(req.url) else RSS_TWO_EPS
        )
    )
    async with httpx.AsyncClient(transport=transport) as client:
        db, engine = _make_engine(
            tmp_path, client, _make_pcm_factory(spawned), clock
        )
        pod_id = _configure_podcast_slot(db)
        gen = await _start_stream(engine)
        await _verify_overrun_then_eof(db, engine, clock, spawned, pod_id)
        await _close_stream(engine, gen)


async def _wait_source(engine: StreamEngine, source_id: str) -> None:
    """Wait until active_source_id matches source_id."""
    max_steps = 150
    for _ in range(max_steps):
        if (await engine.get_status()).active_source_id == source_id:
            return
        await asyncio.sleep(0.002)
    raise AssertionError(f"Engine did not switch to {source_id}")


async def _verify_overrun_then_eof(
    db: Database,
    engine: StreamEngine,
    clock: _Clock,
    spawned: list[FakeProcess],
    pod_id: str,
) -> None:
    """Assert podcast overruns end_minute and returns to NAS on clean EOF."""
    await wait_playing(engine)
    assert (await engine.get_status()).current_title == "Ep One"
    spawned[-1].push_pcm(PCM_BLOCK)
    clock.now = berlin_dt(2026, 3, 2, 8, 20)
    await asyncio.sleep(0.012)
    assert (await engine.get_status()).current_title == "Ep One"
    spawned[-1].finish(0)
    await _wait_source(engine, "nas_default")
    assert (await engine.get_status()).active_source_id == "nas_default"
    prog_id = db.get_active_program().id
    assert db.history.get_played_guids(prog_id, pod_id) == {"e1"}


async def test_empty_default_podcast_fallback_does_not_restart_worker(
    tmp_path: Path,
) -> None:
    """Fallback stream stays uninterrupted across empty-primary retries."""
    spawned: list[FakeProcess] = []
    feed_xml = [RSS_EMPTY]
    clock = _Clock(berlin_dt(2026, 3, 2, 10, 0))
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=feed_xml[0]))
    async with httpx.AsyncClient(transport=tr) as client:
        db, engine = _make_engine(
            tmp_path,
            client,
            _make_pcm_factory(spawned),
            clock,
            rss_ttl_sec=0.25,
        )
        prog = db.get_active_program()
        db.update_program(
            prog.id,
            ProgramUpdate(
                name=prog.name,
                default_source_id="ard_0630",
                fallback_source_id="br3_live",
            ),
        )
        gen = await _start_stream(engine)
        await _verify_stable_fallback_then_recovery(
            engine, clock, spawned, feed_xml
        )
        await _close_stream(engine, gen)


async def _advance_healthy(
    clock: _Clock, spawned: list[FakeProcess], steps: int
) -> None:
    """Advance monotonic clock in healthy PCM-fed steps below watchdog."""
    for _ in range(steps):
        spawned[-1].push_pcm(PCM_BLOCK)
        await asyncio.sleep(0.002)
        clock.offset += 0.08
        await asyncio.sleep(0.002)


async def _verify_stable_fallback_then_recovery(
    engine: StreamEngine,
    clock: _Clock,
    spawned: list[FakeProcess],
    feed_xml: list[str],
) -> None:
    """Assert retries do not respawn fallback worker, then recover on new ep."""
    st = await engine.get_status()
    assert st.on_fallback is True and st.active_source_id == "br3_live"
    initial_spawns = len(spawned)
    await _advance_healthy(clock, spawned, 4)
    assert len(spawned) == initial_spawns
    assert (await engine.get_status()).active_source_id == "br3_live"
    feed_xml[0] = RSS_TWO_EPS
    for _ in range(15):
        await _advance_healthy(clock, spawned, 1)
        rec = await engine.get_status()
        if not rec.on_fallback and rec.active_source_id == "ard_0630":
            assert rec.current_title in ("Ep One", "Ep Two")
            return
    raise AssertionError("Primary podcast source did not recover")


async def test_three_source_fallback_cascade(tmp_path: Path) -> None:
    """Stalling S0 then S1 cascades through to S2 cleanly."""
    clock = _Clock(berlin_dt(2026, 3, 2, 10, 0))
    tr = httpx.MockTransport(
        lambda _r: httpx.Response(200, text="https://br.de/live.mp3\n")
    )
    async with httpx.AsyncClient(transport=tr) as client:
        db, engine = _make_engine(
            tmp_path, client, _make_pcm_factory([], True), clock
        )
        db.update_program(
            "standardprogramm",
            ProgramUpdate(
                name="Standardprogramm",
                source_ids=["antenne_bayern", "br24_live", "br3_live"],
            ),
        )
        gen = await _start_stream(engine)
        clock.offset += 0.45
        await _wait_source(engine, "br24_live")
        assert (await engine.get_status()).active_source_id == "br24_live"
        clock.offset += 0.45
        await _wait_source(engine, "br3_live")
        st = await engine.get_status()
        assert st.on_fallback is True and st.active_source_id == "br3_live"
        await _close_stream(engine, gen)


async def _setup_slow_switch_engine(
    tmp_path: Path, client: httpx.AsyncClient
) -> tuple[
    Database, StreamEngine, str, tuple[list[FakeProcess], list[FakeProcess]]
]:
    """Create engine playing standardprogramm first, then p2 with slow input."""
    spawned: list[FakeProcess] = []
    inputs: list[FakeProcess] = []
    _seed_nas(tmp_path, ["track1.mp3"])
    clock = _Clock(berlin_dt(2026, 3, 2, 10, 0))

    async def factory(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            inputs.append(proc)
            if len(inputs) == 1:
                proc.push_pcm(PCM_BLOCK * 20)
        spawned.append(proc)
        return proc

    db, engine = _make_engine(tmp_path, client, factory, clock)
    p2 = db.create_program(
        ProgramCreate(
            name="P2",
            source_ids=["br3_live", "nas_default"],
            crossfade_ms=200,
        )
    )
    return db, engine, p2.id, (spawned, inputs)


def _assert_no_silent_ticks(proc: FakeProcess, offset: int) -> None:
    """Assert every complete PCM tick after offset is non-silent."""
    assert proc.stdin is not None
    written = bytes(proc.stdin.written[offset:])
    silent = b"\x00" * CHUNK_BYTES
    ticks = [
        written[i : i + CHUNK_BYTES]
        for i in range(0, len(written) - CHUNK_BYTES, CHUNK_BYTES)
    ]
    min_switch_ticks = 2
    assert len(ticks) >= min_switch_ticks and all(t != silent for t in ticks)


async def wait_playing(engine: StreamEngine) -> None:
    """Wait until stream engine reaches playing state with active PCM."""
    max_steps = 150
    for _ in range(max_steps):
        if (await engine.get_status()).state == "playing":
            return
        await asyncio.sleep(0.002)
    raise AssertionError("Engine did not reach playing state")


async def _wait_written_growth(enc: FakeProcess, min_bytes: int) -> None:
    """Poll until encoder stdin buffer grows by at least min_bytes."""
    assert enc.stdin is not None
    start = len(enc.stdin.written)
    for _ in range(150):
        if len(enc.stdin.written) - start >= min_bytes:
            return
        await asyncio.sleep(0.002)
    raise AssertionError("Encoder stdin did not grow")


async def test_source_switch_slow_incoming_has_no_silent_gap(
    tmp_path: Path,
) -> None:
    """Hold outgoing PCM continuously while slow incoming stream connects."""
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    async with httpx.AsyncClient(transport=tr) as client:
        db, eng, p2_id, (spawned, inputs) = await _setup_slow_switch_engine(
            tmp_path, client
        )
        gen = await _start_stream(eng)
        await wait_playing(eng)
        pre_len = len(spawned[0].stdin.written)  # type: ignore[union-attr]
        db.set_active_program_id(p2_id)
        await eng.on_program_changed()
        await _wait_written_growth(spawned[0], CHUNK_BYTES * 2)
        inputs[-1].push_pcm(PCM_BLOCK * 20)
        await _wait_written_growth(spawned[0], CHUNK_BYTES * 2)
        _assert_no_silent_ticks(spawned[0], pre_len)
        assert (await eng.get_status()).active_source_id == "br3_live"
        await _close_stream(eng, gen)


TEST_GLOB_FADE_MS = 1200
TEST_SONG_FADE_MS = 300


async def _setup_fade_policy_engine(
    tmp_path: Path, client: httpx.AsyncClient
) -> tuple[Database, StreamEngine, str, str]:
    """Build DB + StreamEngine seeded for global/same-source/podcast fades."""
    _seed_nas(tmp_path, ["a.mp3", "b.mp3"])
    clock = FrozenClock(berlin_dt(2026, 3, 2, 10, 0))

    async def factory(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            proc.push_pcm(PCM_BLOCK * 8)
        return proc

    db = Database(tmp_path / "radio.db")
    resolver = SourceResolver(
        tmp_path / "media", BERLIN_TZ, client, probe_fn=_probe_60s
    )
    opts = EngineOptions(
        config=EngineConfig(
            tick_sec=0.05, watchdog_sec=0.4, idle_shutdown_sec=0.015
        ),
        subprocess_factory=factory,  # type: ignore[arg-type]
        now_fn=clock.get_now,
        mono_fn=clock.get_mono,
    )
    engine = StreamEngine(
        EngineDeps(db, resolver, BERLIN_TZ, "Europe/Berlin", "http://x/s", opts)
    )
    db.set_fade_settings(
        FadeSettingsPayload(
            crossfade_ms=TEST_GLOB_FADE_MS,
            same_source_crossfade_ms=TEST_SONG_FADE_MS,
        )
    )
    p_rad = db.create_program(
        ProgramCreate(name="Radio", source_ids=["br3_live", "nas_default"])
    )
    p_pod = db.create_program(
        ProgramCreate(name="Pod", source_ids=["ard_0630", "br3_live"])
    )
    return db, engine, p_rad.id, p_pod.id


async def _run_fade_transitions(
    db: Database,
    eng: StreamEngine,
    rad_id: str,
    pod_id: str,
) -> None:
    """Trigger same-source song skip, cross-source switch, and podcast cut."""
    await eng.skip_song()
    db.set_active_program_id(rad_id)
    await eng.on_program_changed()
    db.set_active_program_id(pod_id)
    await eng.on_program_changed()


def spy_crossfade_ms(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Monkeypatch PcmMixer.begin_crossfade to record crossfade_ms values."""
    recorded: list[int] = []
    orig_begin = PcmMixer.begin_crossfade

    def spy_begin(
        self: PcmMixer,
        outgoing: InputWorker,
        ms: int,
        preserve_eof_tail: bool = False,
    ) -> None:
        recorded.append(ms)
        orig_begin(self, outgoing, ms, preserve_eof_tail)

    monkeypatch.setattr(PcmMixer, "begin_crossfade", spy_begin)
    return recorded


async def test_fade_settings_global_same_source_and_podcast_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply same-source/global fade durations and disable fade on podcasts."""
    recorded = spy_crossfade_ms(monkeypatch)
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=RSS_TWO_EPS))
    async with httpx.AsyncClient(transport=tr) as client:
        db, eng, rad_id, pod_id = await _setup_fade_policy_engine(
            tmp_path, client
        )
        gen = eng.subscribe()
        assert await anext(gen) == b"ID3_FAKE_MP3"
        await wait_playing(eng)
        await _run_fade_transitions(db, eng, rad_id, pod_id)
        assert recorded == [TEST_SONG_FADE_MS, TEST_GLOB_FADE_MS, 0]
        await _close_stream(eng, gen)


def test_http_input_cmd_and_mp3_preroll_frame_alignment() -> None:
    """HTTP decoder uses fast-probe flags and pre-roll validates MP3 sync."""
    cmd = build_http_input_cmd("https://stream.example.com/live.mp3")
    for flag in ("+nobuffer", "131072", "1000000"):
        assert flag in cmd
    assert extract_mp3_preroll(b"\xff\xff\x00\x00\x00\x00") == b""
    assert extract_mp3_preroll(b"\xff\xe0\x00\x00\x00\x00") == b""
    valid = b"\xff\xfb\x90\x00" + b"a" * FAKE_MP3_BODY_LEN
    false_sync = b"\xff\xfb\x90\x00" + b"\x11" * PREROLL_GARBAGE_LEN
    assert extract_mp3_preroll(false_sync + valid * 2) == valid * 2


def _fake_enc_spawn(procs: list[FakeProcess]) -> object:
    """Return a fake encoder spawner appending created FakeProcess objects."""

    async def spawn(_cmd: list[str], need_stdin: bool) -> FakeProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        procs.append(proc)
        return proc

    return spawn


def _drain_bytes(queue: asyncio.Queue[bytes]) -> bytes:
    """Drain all queued chunks synchronously into one byte string."""
    chunks: list[bytes] = []
    while not queue.empty():
        chunks.append(queue.get_nowait())
    return b"".join(chunks)


async def test_output_encoder_preroll_seeding_and_clear() -> None:
    """OutputEncoder seeds late subscribers with bounded MP3 pre-roll."""
    enc_procs: list[FakeProcess] = []
    enc = OutputEncoder(_fake_enc_spawn(enc_procs))  # type: ignore[arg-type]
    await enc.ensure_started()
    enc.set_preroll_enabled(True)
    frame = b"\xff\xfb\x90\x00" + b"a" * FAKE_MP3_BODY_LEN
    payload = b"\x00\x01" + frame * (
        (PREROLL_MAX_BYTES // len(frame)) + EXTRA_PREROLL_FRAMES
    )
    assert enc_procs[0].stdout is not None
    enc_procs[0].stdout.feed_data(payload)
    for _ in range(4):
        await asyncio.sleep(0)
    joined = _drain_bytes(enc.register_client())
    assert joined.startswith(b"\xff\xfb") and len(joined) <= PREROLL_MAX_BYTES
    enc.clear_preroll()
    assert enc.register_client().empty()
    await enc.stop()


async def test_stream_engine_prewarm_and_idle_shutdown(
    tmp_path: Path,
) -> None:
    """prewarm() starts encoder/worker without listeners then idles down."""
    spawned: list[FakeProcess] = []
    clock = _Clock(berlin_dt(2026, 3, 2, 12, 0))
    _seed_nas(tmp_path, ["song.mp3"])
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=RSS_EMPTY))
    async with httpx.AsyncClient(transport=tr) as client:
        _, eng = _make_engine(
            tmp_path, client, _make_pcm_factory(spawned), clock
        )
        await eng.prewarm()
        assert len(spawned) >= 1
        await _wait_dormant(eng)
        snap = await eng.get_status()
        assert snap.state == "dormant"
        await eng.shutdown()


def _raise_busy(calls: list[str], tag: str) -> Callable[..., None]:
    """Return a stub that records tag then raises sqlite3.OperationalError."""

    def _fail(*_args: object, **_kwargs: object) -> None:
        calls.append(tag)
        raise sqlite3.OperationalError("busy")

    return _fail


async def _wait_until(pred: Callable[[], bool]) -> None:
    """Poll predicate until true inside test timeout."""
    for _ in range(150):
        if pred():
            return
        await asyncio.sleep(0.002)


def _patch_sqlite_busy(
    monkeypatch: pytest.MonkeyPatch, db: Database, calls: list[str]
) -> None:
    """Stub probe upsert and music history increment to raise busy errors."""
    monkeypatch.setattr(db.metadata, "upsert", _raise_busy(calls, "upsert"))
    monkeypatch.setattr(
        db.history, "increment_music", _raise_busy(calls, "history")
    )


def _make_watchdog_free_engine(
    tmp_path: Path,
    client: httpx.AsyncClient,
    factory: object,
    clock: _Clock,
) -> tuple[Database, StreamEngine]:
    """Build StreamEngine with high watchdog for teardown clock jumps."""
    db = Database(tmp_path / "radio.db")
    media_dir = tmp_path / "media"
    media_dir.mkdir(exist_ok=True)
    resolver = SourceResolver(media_dir, BERLIN_TZ, client, probe_fn=_probe_60s)
    cfg = EngineConfig(
        tick_sec=0.005, watchdog_sec=200.0, idle_shutdown_sec=0.015
    )
    opts = EngineOptions(
        cfg,
        factory,
        clock.get_now,
        clock.get_mono,  # type: ignore[arg-type]
    )
    deps = EngineDeps(
        db, resolver, BERLIN_TZ, "Europe/Berlin", "http://x/s", opts
    )
    return db, StreamEngine(deps)


async def test_probe_sqlite_error_does_not_leak_worker_on_teardown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SQLite failures in probe and teardown still stop FFmpeg workers."""
    spawned: list[FakeProcess] = []
    calls: list[str] = []
    clock = _Clock(berlin_dt(2026, 3, 2, 12, 0))
    _seed_nas(tmp_path, ["song.mp3"])
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=RSS_EMPTY))
    async with httpx.AsyncClient(transport=tr) as client:
        db, eng = _make_watchdog_free_engine(
            tmp_path, client, _make_pcm_factory(spawned), clock
        )
        _patch_sqlite_busy(monkeypatch, db, calls)
        gen = await _start_stream(eng)
        await wait_playing(eng)
        await _wait_until(lambda: "upsert" in calls)
        clock.offset += 120.0
        await _close_stream(eng, gen)
        assert (
            any(p.stdin is None for p in spawned)
            and "upsert" in calls
            and "history" in calls
            and all(p.terminated for p in spawned)
        )


def test_mp3_preroll_padding_mpeg2_and_short_buffer() -> None:
    """Pre-roll sync handles short buffers, padding bit, MPEG-2, and tails."""
    short = b"\xff\xfb\x90\x00" + b"\x11" * PREROLL_GARBAGE_LEN
    assert extract_mp3_preroll(short) == b""
    padded = b"\xff\xfb\x92\x00" + b"p" * (FAKE_MP3_BODY_LEN + 1)
    assert extract_mp3_preroll(b"\x00\x01" + padded * 2) == padded * 2
    mpeg2 = b"\xff\xf3\xc0\x00" + b"m" * FAKE_MP3_BODY_LEN
    assert extract_mp3_preroll(b"\xaa" + mpeg2 * 2) == mpeg2 * 2
    valid = b"\xff\xfb\x90\x00" + b"a" * FAKE_MP3_BODY_LEN
    assert extract_mp3_preroll(b"\x00" + valid + b"\xff\xfb") == (
        valid + b"\xff\xfb"
    )


async def _feed_preroll(
    enc: OutputEncoder, proc: FakeProcess, payload: bytes
) -> None:
    """Feed encoded MP3 bytes while pre-roll recording is active."""
    sync_encoder_preroll("playing", True, enc)
    assert proc.stdout is not None
    proc.stdout.feed_data(payload)
    for _ in range(4):
        await asyncio.sleep(0)


async def test_sync_encoder_preroll_clears_on_crossfade_and_error() -> None:
    """sync_encoder_preroll clears buffer on crossfade disable and error."""
    enc_procs: list[FakeProcess] = []
    enc = OutputEncoder(_fake_enc_spawn(enc_procs))  # type: ignore[arg-type]
    valid = b"\xff\xfb\x90\x00" + b"a" * FAKE_MP3_BODY_LEN
    await enc.ensure_started()
    await _feed_preroll(enc, enc_procs[0], valid * 2)
    assert not enc.register_client().empty()
    sync_encoder_preroll("playing", False, enc)
    assert enc.register_client().empty()
    await _feed_preroll(enc, enc_procs[0], valid * 2)
    sync_encoder_preroll("error", False, enc)
    assert enc.register_client().empty()
    await enc.stop()
