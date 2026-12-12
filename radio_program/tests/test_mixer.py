import asyncio
from array import array
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_controller import PlaybackController
from app.engine_encoder import OutputEncoder
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_proc import (
    FILE_MAX_BUFFER_BYTES,
    LIVE_MAX_BUFFER_BYTES,
    InputWorker,
)
from app.engine_resolve import PlaybackPlanner
from app.engine_state import ActivePlayback, EngineConfig, TrackPlan
from app.engine_switch import (
    EOF_PREROLL_MS,
    HTTP_INITIAL_READY_BYTES,
    HTTP_MIN_READY_BYTES,
    LIVE_INITIAL_READY_BYTES,
    LIVE_MIN_READY_BYTES,
    eof_ready_for_switch,
    is_eof_ready,
    spawn_worker,
)
from app.engine_wiring import prepare_pump_tick
from app.models_api import FadeSettingsPayload
from app.pcm import (
    CHUNK_BYTES,
    FRAME_BYTES,
    RAMP_DOWN_FRAMES,
    TICK_FRAMES,
    mix_ramp_down,
    silence_chunk,
)
from app.sources import SourceResolver
from tests.helpers import (
    BERLIN_TZ,
    FakeProcess,
    berlin_dt,
    make_source,
    spy_db_reads,
    spy_sqlite_opens,
)

SAMPLE_OLD = 1000
SAMPLE_NEW = 2000
SAMPLE_MID = 500
RAMP_TAIL_MAX = 5
FADE_5000_MS = 5000
FADE_200_MS = 200
PREROLL_CHUNKS = EOF_PREROLL_MS // 100
FIVE_SEC_CHUNKS = FADE_5000_MS // 100


def _pcm(val: int, size: int = CHUNK_BYTES) -> bytes:
    """Build constant s16le stereo PCM bytes of given sample value."""
    return array("h", [val] * (size // 2)).tobytes()


async def _wait_buffered(worker: InputWorker, min_bytes: int) -> None:
    """Yield event loop turns until worker buffered min_bytes or EOF."""
    while worker.buffered_bytes < min_bytes and not worker.eof:
        await asyncio.sleep(0)


async def _wait_eof(worker: InputWorker) -> None:
    """Yield event loop turns until worker reaches EOF."""
    while not worker.eof:
        await asyncio.sleep(0)


async def _eof_worker(chunks: list[bytes], exit_code: int = 0) -> InputWorker:
    """Create a non-live InputWorker pre-filled to EOF."""
    worker = InputWorker(
        FakeProcess(chunks=chunks, exit_code=exit_code), is_live=False
    )
    await _wait_eof(worker)
    return worker


async def _make_deps(tmp_path: Path) -> ControllerDeps:
    """Create minimal offline ControllerDeps for unit-testing switch helpers."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    db = Database(tmp_path / "m.db")
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, text=""))
    client = httpx.AsyncClient(transport=transport)
    resolver = SourceResolver(media, BERLIN_TZ, client)
    clocks = ClockPair(lambda: berlin_dt(2026, 3, 2, 10, 0), lambda: 100.0)
    return ControllerDeps(
        db,
        PlaybackPlanner(db, resolver),
        HistoryRecorder(db, resolver, clocks.mono_fn),
        PcmMixer(),
        lambda _c, _s: asyncio.sleep(0, result=FakeProcess(stall=True)),
        EngineConfig(),
        clocks,
    )


async def test_eof_ready_for_switch_preroll_and_dirty_eof() -> None:
    """Separate preroll from fade and switch immediately on dirty EOF."""
    dirty_w = await _eof_worker([], exit_code=1)
    assert eof_ready_for_switch(dirty_w, FADE_5000_MS)

    file_w = await _eof_worker([_pcm(SAMPLE_OLD)] * (PREROLL_CHUNKS + 3))
    assert not eof_ready_for_switch(file_w, 0)
    assert not eof_ready_for_switch(file_w, FADE_200_MS)
    for _ in range(3):
        file_w.pop_pcm(CHUNK_BYTES)
    assert eof_ready_for_switch(file_w, 0)
    await asyncio.gather(dirty_w.stop(), file_w.stop())


async def test_is_eof_ready_uses_same_source_or_zero_for_podcast(
    tmp_path: Path,
) -> None:
    """Use same_source_crossfade_ms for files and 0 for podcasts/radio."""
    deps = await _make_deps(tmp_path)
    deps.db.set_fade_settings(
        FadeSettingsPayload(crossfade_ms=2000, same_source_crossfade_ms=500)
    )
    chunks = [_pcm(SAMPLE_OLD)] * (PREROLL_CHUNKS + 2)
    w_file, w_pod = await _eof_worker(chunks), await _eof_worker(chunks)
    file_act = ActivePlayback(
        "p",
        TrackPlan(make_source("nas", "file", path="."), "a.mp3", False, "a"),
        w_file,
        0.0,
    )
    pod_act = ActivePlayback(
        "p",
        TrackPlan(make_source("pod", "podcast"), "e.mp3", True, "e"),
        w_pod,
        0.0,
    )
    assert await is_eof_ready(deps, file_act)
    assert not await is_eof_ready(deps, pod_act)
    await asyncio.gather(w_file.stop(), w_pod.stop())


async def test_m3_is_eof_ready_zero_sqlite_opens_and_live_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Warm is_eof_ready runs 0 SQLite queries and sees live fade updates."""
    deps = await _make_deps(tmp_path)
    deps.db.set_fade_settings(
        FadeSettingsPayload(crossfade_ms=1000, same_source_crossfade_ms=500)
    )
    worker = await _eof_worker([_pcm(SAMPLE_OLD)] * (PREROLL_CHUNKS + 2))
    active = ActivePlayback(
        "p",
        TrackPlan(make_source("nas", "file", path="."), "a.mp3", False, "a"),
        worker,
        0.0,
    )
    assert await is_eof_ready(deps, active)
    opens = spy_sqlite_opens(monkeypatch)
    reads = spy_db_reads(monkeypatch, deps.db)
    assert await is_eof_ready(deps, active) and not opens and not reads
    deps.db.set_fade_settings(
        FadeSettingsPayload(crossfade_ms=1000, same_source_crossfade_ms=0)
    )
    assert not await is_eof_ready(deps, active)
    await worker.stop()


async def test_h2_eof_zero_fade_slow_incoming_preserves_full_tail() -> None:
    """EOF with fade=0 holds all outgoing tail bytes then hard-cuts cleanly."""
    mixer = PcmMixer()
    half = CHUNK_BYTES // 2
    old_w = await _eof_worker([_pcm(SAMPLE_OLD)] * 3 + [_pcm(SAMPLE_OLD, half)])
    new_proc = FakeProcess(stall=True)
    new_w = InputWorker(new_proc, is_live=True)
    mixer.begin_crossfade(old_w, 0, preserve_eof_tail=True)
    new_proc.push_pcm(_pcm(SAMPLE_NEW) * 4)
    await _wait_buffered(new_w, CHUNK_BYTES * 4)
    ticks = [mixer.next_tick(new_w) for _ in range(5)]
    assert ticks[:3] == [_pcm(SAMPLE_OLD)] * 3
    assert ticks[3][:half] == _pcm(SAMPLE_OLD, half)
    assert ticks[3][half:] == b"\x00" * (CHUNK_BYTES - half)
    assert ticks[4] == _pcm(SAMPLE_NEW) and mixer.crossfade is None
    await asyncio.gather(mixer.clear(), new_w.stop())


async def test_h2_eof_fade_holds_full_gain_until_fade_window() -> None:
    """EOF with fade>0 plays full gain until buffered_bytes <= fade_bytes."""
    mixer = PcmMixer()
    old_w = await _eof_worker([_pcm(SAMPLE_OLD)] * 4)
    new_w = await _eof_worker([_pcm(SAMPLE_NEW)] * 4)
    mixer.begin_crossfade(old_w, FADE_200_MS, preserve_eof_tail=True)
    assert mixer.next_tick(new_w) == _pcm(SAMPLE_OLD)
    assert mixer.next_tick(new_w) == _pcm(SAMPLE_OLD)
    t3 = array("h", mixer.next_tick(new_w))
    t4 = array("h", mixer.next_tick(new_w))
    assert t3[0] == SAMPLE_OLD and t3[-1] > SAMPLE_OLD
    assert SAMPLE_NEW == t4[-1] < t4[0]
    assert mixer.crossfade is None
    await asyncio.gather(mixer.clear(), new_w.stop())


async def test_m1_5000ms_eof_fade_not_shortened() -> None:
    """Verify 5000 ms file EOF crossfade keeps full 220500-frame duration."""
    assert FILE_MAX_BUFFER_BYTES >= CHUNK_BYTES * 90
    mixer = PcmMixer()
    old_w = await _eof_worker([_pcm(SAMPLE_OLD)] * (FIVE_SEC_CHUNKS + 2))
    new_w = await _eof_worker([_pcm(SAMPLE_NEW)] * 4)
    mixer.begin_crossfade(old_w, FADE_5000_MS, preserve_eof_tail=True)
    assert mixer.next_tick(new_w) == _pcm(SAMPLE_OLD)
    assert mixer.next_tick(new_w) == _pcm(SAMPLE_OLD)
    blended = array("h", mixer.next_tick(new_w))
    assert mixer.crossfade is not None
    assert mixer.crossfade.total_frames == TICK_FRAMES * FIVE_SEC_CHUNKS
    assert blended[0] == SAMPLE_OLD
    await asyncio.gather(mixer.clear(), new_w.stop())


async def _assert_http_rebuffer_hysteresis(
    proc: FakeProcess, worker: InputWorker
) -> None:
    """Drain initial HTTP audio, trigger underrun, then assert 5-chunk ready."""
    assert worker.pop_tick() and worker.pop_tick()
    assert worker.pop_tick() == b"" and worker.status.buffering
    await _push_and_wait(proc, worker, _pcm(SAMPLE_NEW) * 2, CHUNK_BYTES * 2)
    assert not worker.ready_for_tick()
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_NEW) * 3, HTTP_MIN_READY_BYTES
    )
    assert worker.ready_for_tick()


async def test_m5_http_min_ready_bytes_and_short_eof_clip() -> None:
    """HTTP workers use 2-chunk initial threshold, 5-chunk rebuffer."""
    plan = TrackPlan(
        make_source("pod", "podcast"), "https://x/ep.mp3", True, "e"
    )
    http_proc = FakeProcess(stall=True)

    async def _factory(_cmd: list[str], _stdin: bool) -> FakeProcess:
        return http_proc

    http_w = await spawn_worker(_factory, plan, lambda: 100.0)
    assert http_w.status.min_ready_bytes == HTTP_MIN_READY_BYTES
    await _push_and_wait(http_proc, http_w, _pcm(SAMPLE_NEW), CHUNK_BYTES)
    assert not http_w.ready_for_tick()
    await _push_and_wait(
        http_proc, http_w, _pcm(SAMPLE_NEW), HTTP_INITIAL_READY_BYTES
    )
    assert http_w.ready_for_tick()
    await _assert_http_rebuffer_hysteresis(http_proc, http_w)
    short_w = InputWorker(
        FakeProcess(chunks=[_pcm(SAMPLE_NEW)]),
        is_live=False,
        min_ready_bytes=HTTP_MIN_READY_BYTES,
    )
    await _wait_eof(short_w)
    assert short_w.ready_for_tick()
    await asyncio.gather(http_w.stop(), short_w.stop())


def test_mix_ramp_down_linear_decay_and_bounds() -> None:
    """Verify mix_ramp_down decays tail linearly to 0 over ramp frames."""
    base = _pcm(0, CHUNK_BYTES)
    tail = _pcm(SAMPLE_OLD, RAMP_DOWN_FRAMES * FRAME_BYTES)
    out = array("h", mix_ramp_down(base, tail, start_gain=0.5))
    assert out[0] == SAMPLE_MID
    mid_idx = (RAMP_DOWN_FRAMES // 2) * 2
    assert 0 < out[mid_idx] < SAMPLE_MID
    last_ramp_idx = (RAMP_DOWN_FRAMES - 1) * 2
    assert 0 <= out[last_ramp_idx] < RAMP_TAIL_MAX
    assert out[RAMP_DOWN_FRAMES * 2] == 0


async def test_l4_superseded_outgoing_ramps_down_over_50ms() -> None:
    """Superseded outgoing worker ramps down 50 ms; no-PCM swap ignored."""
    mixer = PcmMixer()
    w1 = await _eof_worker([_pcm(SAMPLE_OLD)] * 4)
    w2 = await _eof_worker([_pcm(SAMPLE_MID)] * 4)
    w_empty = InputWorker(FakeProcess(stall=True), is_live=True)
    w_cur = await _eof_worker([_pcm(0)] * 4)
    mixer.begin_crossfade(w1, FADE_200_MS)
    mixer.begin_crossfade(w_empty, FADE_200_MS)
    assert mixer.crossfade is not None and mixer.crossfade.outgoing is w1
    mixer.begin_crossfade(w2, 0)
    samples = array("h", mixer.next_tick(w_cur))
    assert samples[0] == SAMPLE_OLD
    assert samples[RAMP_DOWN_FRAMES * 2 - 2] < RAMP_TAIL_MAX
    assert samples[RAMP_DOWN_FRAMES * 2] == 0 and w1.eof
    await asyncio.gather(mixer.clear(), w_cur.stop())


async def _push_and_wait(
    proc: FakeProcess, worker: InputWorker, data: bytes, target: int
) -> None:
    """Push PCM bytes into fake process and wait until worker buffers target."""
    proc.push_pcm(data)
    await _wait_buffered(worker, target)


def _const_factory(
    proc: FakeProcess,
) -> Callable[[list[str], bool], Awaitable[FakeProcess]]:
    """Build subprocess factory returning a fixed FakeProcess."""

    async def _spawn(_cmd: list[str], _stdin: bool) -> FakeProcess:
        return proc

    return _spawn


async def test_live_radio_prebuffer_and_hls_burst_capacity() -> None:
    """Live radio starts at 300 ms, holds 8 s HLS bursts, rebuffers 1.0 s."""
    proc = FakeProcess(stall=True)
    worker = await spawn_worker(
        _const_factory(proc),
        TrackPlan(
            make_source("ts", "radio"), "https://x/master.m3u8", True, "TS"
        ),
        lambda: 100.0,
    )
    assert (
        worker.status.min_ready_bytes == LIVE_MIN_READY_BYTES
        and LIVE_MAX_BUFFER_BYTES >= CHUNK_BYTES * 100
    )
    await _push_and_wait(proc, worker, _pcm(SAMPLE_NEW) * 2, CHUNK_BYTES * 2)
    assert not worker.ready_for_tick()
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_NEW), LIVE_INITIAL_READY_BYTES
    )
    assert worker.ready_for_tick()
    hls_burst = CHUNK_BYTES * 80
    await _push_and_wait(
        proc,
        worker,
        _pcm(SAMPLE_NEW, hls_burst - LIVE_INITIAL_READY_BYTES),
        hls_burst,
    )
    assert worker.buffered_bytes == hls_burst
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_OLD, CHUNK_BYTES * 60), LIVE_MAX_BUFFER_BYTES
    )
    assert (
        worker.buffered_bytes == LIVE_MAX_BUFFER_BYTES
        and worker.buffered_bytes % FRAME_BYTES == 0
    )
    await worker.stop()


async def test_live_worker_rebuffer_hysteresis_avoids_partial_padding() -> None:
    """Underrun preserves partial bytes and rebuffers instead of zero-pad."""
    mixer, half = PcmMixer(), CHUNK_BYTES // 2
    proc = FakeProcess(stall=True)
    worker = InputWorker(proc, is_live=True, min_ready_bytes=CHUNK_BYTES * 3)
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_OLD, CHUNK_BYTES + half), CHUNK_BYTES + half
    )
    assert mixer.next_tick(worker) == silence_chunk()
    assert worker.buffered_bytes == CHUNK_BYTES + half
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_OLD, CHUNK_BYTES * 2), CHUNK_BYTES * 3 + half
    )
    assert [mixer.next_tick(worker) for _ in range(3)] == [_pcm(SAMPLE_OLD)] * 3
    assert mixer.next_tick(worker) == silence_chunk()
    assert worker.status.buffering and worker.buffered_bytes == half
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_NEW, CHUNK_BYTES * 3), CHUNK_BYTES * 3 + half
    )
    assert mixer.next_tick(worker) == _pcm(SAMPLE_OLD, half) + _pcm(
        SAMPLE_NEW, half
    )
    await worker.stop()


async def test_cold_start_prepare_pump_tick_holds_until_ready(
    tmp_path: Path,
) -> None:
    """prepare_pump_tick holds cold-start silence until min_ready_bytes."""
    deps = await _make_deps(tmp_path)
    ctrl, enc = PlaybackController(deps), OutputEncoder(deps.subprocess_factory)
    ctrl.state, proc = "starting", FakeProcess(stall=True)
    worker = InputWorker(proc, is_live=True, min_ready_bytes=CHUNK_BYTES * 3)
    plan = TrackPlan(make_source("br3", "radio"), "https://x/r", True, "BR3")
    ctrl.active = ActivePlayback("p", plan, worker, 0.0)
    await _push_and_wait(proc, worker, _pcm(SAMPLE_NEW), CHUNK_BYTES)
    assert prepare_pump_tick(ctrl, deps.mixer, enc, 0.2, EngineConfig()) == (
        True,
        None,
    )
    await _push_and_wait(
        proc, worker, _pcm(SAMPLE_NEW, CHUNK_BYTES * 2), CHUNK_BYTES * 3
    )
    assert prepare_pump_tick(ctrl, deps.mixer, enc, 0.3, EngineConfig()) == (
        False,
        worker,
    )
    await worker.stop()
