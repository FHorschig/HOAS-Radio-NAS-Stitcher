import asyncio
import sqlite3
from array import array
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_controller import PlaybackController
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_proc import SubprocessFactory
from app.engine_resolve import PlaybackPlanner
from app.models import ProgramCreate, ProgramUpdate, SourcePayload
from app.models_api import FadeSettingsPayload
from app.pcm import CHUNK_BYTES
from app.proc_utils import AsyncProcess
from app.sources import SourceResolver
from app.sources_cache import NasScanCache
from app.sources_media import ProbeResult
from tests.helpers import BERLIN_TZ, FakeProcess, berlin_dt
from tests.test_engine import (
    FAST_CFG,
    FrozenClock,
    spy_crossfade_ms,
    wait_playing,
)

SAMPLE_POD = 1100
SAMPLE_NAS = 2200
SAMPLE_NAS2 = 3300
CROSSFADE_200 = 200
SAME_FADE_400 = 400
POD_CHUNKS = 18
DRAIN_PRE_TICKS = 3
EXPECTED_INPUTS = 2
RSS_ONE_EP = """<rss version="2.0"
 xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
 <channel>
  <item><guid>ep-h2</guid><title>H2 Ep</title>
   <pubDate>Mon, 02 Mar 2026 07:00:00 +0100</pubDate>
   <itunes:duration>00:10</itunes:duration>
   <enclosure url="https://cdn.example.com/h2.mp3" /></item>
 </channel></rss>"""


def _pcm(val: int, count: int = 1) -> bytes:
    """Build count * CHUNK_BYTES of constant s16le stereo PCM."""
    return array("h", [val] * (CHUNK_BYTES // 2)).tobytes() * count


async def _probe_ok(_t: str, _to: float, _h: bool) -> ProbeResult:
    """Fake ffprobe returning 60s duration."""
    return ProbeResult(ok=True, duration_sec=60.0)


def _seed_files(media: Path, names: list[str]) -> None:
    """Create dummy audio files in media directory."""
    media.mkdir(exist_ok=True)
    for name in names:
        (media / name).write_bytes(b"mp3")


def _make_controller(
    tmp_path: Path,
    client: httpx.AsyncClient,
    factory: SubprocessFactory,
    clock: FrozenClock,
) -> tuple[Database, PcmMixer, PlaybackController, SourceResolver]:
    """Build Database, PcmMixer, Controller, and Resolver for tests."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    db = Database(tmp_path / "ctrl.db")
    resolver = SourceResolver(media, BERLIN_TZ, client, probe_fn=_probe_ok)
    mixer = PcmMixer()
    deps = ControllerDeps(
        db,
        PlaybackPlanner(db, resolver),
        HistoryRecorder(db, resolver, clock.get_mono),
        mixer,
        factory,
        FAST_CFG,
        ClockPair(clock.get_now, clock.get_mono),
    )
    return db, mixer, PlaybackController(deps), resolver


def _build_frozen_engine(
    db: Database,
    media: Path,
    client: httpx.AsyncClient,
    factory: SubprocessFactory,
    clock: FrozenClock,
) -> StreamEngine:
    """Construct StreamEngine backed by FrozenClock and fake subprocesses."""
    res = SourceResolver(media, BERLIN_TZ, client, probe_fn=_probe_ok)
    opts = EngineOptions(FAST_CFG, factory, clock.get_now, clock.get_mono)
    deps = EngineDeps(db, res, BERLIN_TZ, "Europe/Berlin", "http://x/s", opts)
    return StreamEngine(deps)


def _set_default_sources(
    db: Database, default_id: str, fallback_id: str = "nas_default"
) -> None:
    """Update active program default and fallback sources."""
    prog = db.get_active_program()
    upd = ProgramUpdate(
        name=prog.name,
        default_source_id=default_id,
        fallback_source_id=fallback_id,
    )
    db.update_program(prog.id, upd)


async def _yield_turns(turns: int = 4) -> None:
    """Yield control across event-loop turns without wall-clock sleep."""
    for _ in range(turns):
        await asyncio.sleep(0)


async def _run_fade_edge_sequence(
    db: Database, mixer: PcmMixer, ctrl: PlaybackController
) -> None:
    """Execute initial boot, cross-source file, and podcast->file switches."""
    s2 = db.create_source(SourcePayload(name="S2", type="file", path="sub"))
    db.set_fade_settings(
        FadeSettingsPayload(
            crossfade_ms=CROSSFADE_200,
            same_source_crossfade_ms=SAME_FADE_400,
        )
    )
    p1 = db.get_active_program()
    p2 = db.create_program(ProgramCreate(name="P2", source_ids=[s2.id]))
    p3 = db.create_program(ProgramCreate(name="Pod", source_ids=["ard_0630"]))
    await ctrl.switch_to_planned(p1, crossfade=True)
    await ctrl.switch_to_planned(p2, crossfade=True)
    await _yield_turns()
    await ctrl.switch_to_planned(p3, crossfade=True)
    await _yield_turns()
    await mixer.clear()
    await ctrl.switch_to_planned(p1, crossfade=True)
    await _yield_turns()


async def test_engine_fade_policy_edge_cases_and_zero_fade_pcm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify old=None->0, cross-source file->file, and podcast->file 0 PCM."""
    _seed_files(tmp_path / "media", ["a.mp3"])
    _seed_files(tmp_path / "media" / "sub", ["b.mp3"])
    clock = FrozenClock(berlin_dt(2026, 3, 2, 10, 0))
    samples = [SAMPLE_NAS, SAMPLE_NAS2, SAMPLE_POD, SAMPLE_NAS]

    async def factory(_cmd: list[str], _stdin: bool) -> AsyncProcess:
        return FakeProcess(chunks=[_pcm(samples.pop(0))] * 4, exit_code=0)

    recorded = spy_crossfade_ms(monkeypatch)
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=RSS_ONE_EP))
    async with httpx.AsyncClient(transport=tr) as client:
        db, mixer, ctrl, _res = _make_controller(
            tmp_path, client, factory, clock
        )
        await _run_fade_edge_sequence(db, mixer, ctrl)
        assert recorded == [CROSSFADE_200, 0, 0]
        assert ctrl.active is not None
        out = [mixer.next_tick(ctrl.active.worker) for _ in range(2)]
        assert out == [_pcm(SAMPLE_NAS), _pcm(SAMPLE_NAS)]
        await ctrl.teardown(clean_eof=False)


def _extract_chunks(raw: bytes) -> list[bytes]:
    """Slice raw PCM byte buffer into full CHUNK_BYTES ticks."""
    limit = len(raw) - (len(raw) % CHUNK_BYTES)
    return [raw[i : i + CHUNK_BYTES] for i in range(0, limit, CHUNK_BYTES)]


def _stdin_written(proc: FakeProcess) -> bytes:
    """Return bytes written to FakeProcess stdin."""
    assert proc.stdin is not None
    return bytes(proc.stdin.written)


def _podcast_eof_factory(
    encoders: list[FakeProcess], inputs: list[FakeProcess]
) -> SubprocessFactory:
    """Create factory emitting 18-chunk EOF podcast then slow NAS input."""

    async def factory(_cmd: list[str], need_stdin: bool) -> AsyncProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if need_stdin:
            encoders.append(proc)
        else:
            inputs.append(proc)
            if len(inputs) == 1:
                proc.push_pcm(_pcm(SAMPLE_POD, POD_CHUNKS))
                proc.finish(0)
        return proc

    return factory


async def _drive_slow_nas_after_podcast(
    eng: StreamEngine,
    encoders: list[FakeProcess],
    inputs: list[FakeProcess],
    clock: FrozenClock,
) -> list[bytes]:
    """Wait for podcast EOF switch, feed slow NAS, return written chunks."""
    await wait_playing(eng)
    while len(inputs) < EXPECTED_INPUTS:
        clock.advance(FAST_CFG.tick_sec)
        await asyncio.sleep(FAST_CFG.tick_sec)
    for _ in range(3):
        clock.advance(FAST_CFG.tick_sec)
        await asyncio.sleep(FAST_CFG.tick_sec)
    inputs[1].push_pcm(_pcm(SAMPLE_NAS, 10))
    nas_chunk = _pcm(SAMPLE_NAS)
    while nas_chunk not in _stdin_written(encoders[0]):
        clock.advance(FAST_CFG.tick_sec)
        await asyncio.sleep(FAST_CFG.tick_sec)
    return _extract_chunks(_stdin_written(encoders[0]))


async def _subscribe_and_drive(
    eng: StreamEngine,
    encoders: list[FakeProcess],
    inputs: list[FakeProcess],
    clock: FrozenClock,
) -> list[bytes]:
    """Subscribe one listener, drive podcast->NAS switch, close cleanly."""
    gen = eng.subscribe()
    assert await anext(gen) == b"ID3_FAKE_MP3"
    chunks = await _drive_slow_nas_after_podcast(eng, encoders, inputs, clock)
    await gen.aclose()
    await eng.shutdown()
    return chunks


async def test_engine_h2_podcast_eof_slow_incoming_preserves_full_tail(
    tmp_path: Path,
) -> None:
    """Podcast EOF with slow incoming NAS preserves all tail PCM chunks."""
    _seed_files(tmp_path / "media", ["next.mp3"])
    clock = FrozenClock(berlin_dt(2026, 3, 2, 10, 0))
    encoders, inputs = [], []
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=RSS_ONE_EP))
    async with httpx.AsyncClient(transport=tr) as client:
        db = Database(tmp_path / "h2.db")
        _set_default_sources(db, "ard_0630", "nas_default")
        eng = _build_frozen_engine(
            db,
            tmp_path / "media",
            client,
            _podcast_eof_factory(encoders, inputs),
            clock,
        )
        chunks = await _subscribe_and_drive(eng, encoders, inputs, clock)
        first_pod = chunks.index(_pcm(SAMPLE_POD))
        first_nas = chunks.index(_pcm(SAMPLE_NAS))
        assert chunks[first_pod:first_nas] == [_pcm(SAMPLE_POD)] * POD_CHUNKS
        assert b"\x00" * CHUNK_BYTES not in chunks[first_pod:]


def _recording_factory(spawned: list[FakeProcess]) -> SubprocessFactory:
    """Return SubprocessFactory recording non-encoder FakeProcesses."""

    async def factory(_cmd: list[str], need_stdin: bool) -> AsyncProcess:
        proc = FakeProcess(stall=True, is_encoder=need_stdin)
        if not need_stdin:
            proc.push_pcm(_pcm(SAMPLE_NAS, 10))
            spawned.append(proc)
        return proc

    return factory


async def _assert_fade_error_spawns_nothing(
    ctrl: PlaybackController, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify sqlite3.Error in get_fade_settings aborts before spawn."""
    prog = db.get_active_program()
    with monkeypatch.context() as patch:
        patch.setattr(
            db,
            "get_fade_settings",
            lambda: (_ for _ in ()).throw(sqlite3.OperationalError("busy")),
        )
        with pytest.raises(sqlite3.OperationalError):
            await ctrl.switch_to_planned(prog, crossfade=True)


async def test_m2_sqlite_error_mid_transition_no_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQLite error before/during transition leaks 0 spawned workers."""
    _seed_files(tmp_path / "media", ["a.mp3", "b.mp3"])
    clock = FrozenClock(berlin_dt(2026, 3, 2, 10, 0))
    spawned: list[FakeProcess] = []
    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    async with httpx.AsyncClient(transport=tr) as client:
        factory = _recording_factory(spawned)
        db, mixer, ctrl, _res = _make_controller(
            tmp_path, client, factory, clock
        )
        await _assert_fade_error_spawns_nothing(ctrl, db, monkeypatch)
        assert not spawned
        monkeypatch.setattr(
            PlaybackController,
            "_activate_new_worker",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        with pytest.raises(RuntimeError):
            await ctrl.switch_to_planned(
                db.get_active_program(), crossfade=True
            )
        assert len(spawned) == 1 and spawned[0].terminated
        await mixer.clear()


def _patch_flaky_db(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make first 2 get_active_program calls fail and start_radio fail."""
    orig_prog = db.get_active_program
    fails = [2]
    monkeypatch.setattr(
        db,
        "get_active_program",
        lambda: (
            (_ for _ in ()).throw(sqlite3.OperationalError("busy"))
            if fails.__setitem__(0, fails[0] - 1) or fails[0] >= 0
            else orig_prog()
        ),
    )
    monkeypatch.setattr(
        db.history,
        "start_radio",
        lambda *_a, **_k: (_ for _ in ()).throw(
            sqlite3.OperationalError("hist busy")
        ),
    )


async def _step_and_wait_playing(eng: StreamEngine, clock: FrozenClock) -> None:
    """Subscribe, advance 4 ctrl ticks past flaky DB errors, wait playing."""
    gen = eng.subscribe()
    assert await anext(gen) == b"ID3_FAKE_MP3"
    for _ in range(4):
        clock.advance(FAST_CFG.tick_sec)
        await asyncio.sleep(FAST_CFG.tick_sec)
    await wait_playing(eng)
    await gen.aclose()
    await eng.shutdown()


async def test_m2_ctrl_loop_and_history_survive_sqlite_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_ctrl_loop and transition history log sqlite3.Error without crashing."""
    clock = FrozenClock(berlin_dt(2026, 3, 2, 10, 0))
    spawned: list[FakeProcess] = []
    tr = httpx.MockTransport(
        lambda _r: httpx.Response(200, text="https://br.de/live.mp3\n")
    )
    async with httpx.AsyncClient(transport=tr) as client:
        db = Database(tmp_path / "loop.db")
        _set_default_sources(db, "br3_live")
        _patch_flaky_db(db, monkeypatch)
        eng = _build_frozen_engine(
            db,
            tmp_path / "media",
            client,
            _recording_factory(spawned),
            clock,
        )
        await _step_and_wait_playing(eng, clock)


async def _start_zero_fade_eof_track(
    ctrl: PlaybackController, db: Database
) -> None:
    """Boot a 0-fade file worker and wait until its stdout reaches EOF."""
    db.set_fade_settings(
        FadeSettingsPayload(crossfade_ms=0, same_source_crossfade_ms=0)
    )
    await ctrl.switch_to_planned(db.get_active_program(), crossfade=False)
    assert ctrl.active is not None
    while not ctrl.active.worker.eof:
        await asyncio.sleep(0)


async def _verify_l2_drain(
    ctrl: PlaybackController,
    mixer: PcmMixer,
    clock: FrozenClock,
    res: SourceResolver,
) -> None:
    """Unlink file, refresh NAS cache, trigger EOF error, drain all tail."""
    assert ctrl.active is not None
    (res.media_dir / "only.mp3").unlink()
    res.nas_cache = NasScanCache(res.media_roots)
    played = [
        mixer.next_tick(ctrl.active.worker) for _ in range(DRAIN_PRE_TICKS)
    ]
    await ctrl.step()
    assert ctrl.state == "error" and ctrl.active is None
    clock.advance(1.0)
    await ctrl.step()
    played.extend(
        mixer.next_tick(None) for _ in range(POD_CHUNKS - DRAIN_PRE_TICKS)
    )
    assert played == [_pcm(SAMPLE_NAS)] * POD_CHUNKS
    assert mixer.next_tick(None) == b"\x00" * CHUNK_BYTES


async def test_l2_early_eof_no_next_plan_drains_tail_before_error(
    tmp_path: Path,
) -> None:
    """Clean EOF with plan=None drains buffered tail before silent error."""
    media = tmp_path / "media"
    _seed_files(media, ["only.mp3"])
    clock = FrozenClock(berlin_dt(2026, 3, 2, 10, 0))

    async def factory(_cmd: list[str], _stdin: bool) -> AsyncProcess:
        return FakeProcess(chunks=[_pcm(SAMPLE_NAS)] * POD_CHUNKS, exit_code=0)

    tr = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    async with httpx.AsyncClient(transport=tr) as client:
        db, mixer, ctrl, res = _make_controller(
            tmp_path, client, factory, clock
        )
        await _start_zero_fade_eof_track(ctrl, db)
        await _verify_l2_drain(ctrl, mixer, clock, res)
        await mixer.clear()
