import asyncio
import math
import struct
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app import sources_media
from app.cast import CastManager
from app.config import AppConfig
from app.db import Database
from app.engine import EngineDeps, EngineOptions, StreamEngine
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_encoder import OutputEncoder
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer, _outgoing_gain
from app.engine_prewarm import (
    BURST_RESERVE_BYTES,
    EOF_BURST_KEEP_BYTES,
    PumpContext,
    PumpCoordinator,
    can_burst_chunk,
    is_prewarm_parked,
    is_prewarm_satisfied,
    pump_and_burst,
)
from app.engine_proc import FILE_MAX_BUFFER_BYTES, InputWorker
from app.engine_resolve import PlaybackPlanner
from app.engine_state import (
    ActivePlayback,
    CrossfadeState,
    EngineConfig,
    ManualQueueItem,
    PrewarmConfig,
    TrackDetails,
    TrackPlan,
)
from app.engine_switch import EOF_PREROLL_MS, is_eof_ready
from app.engine_transitions import EngineRuntime
from app.engine_wiring import prepare_pump_tick, run_pump_tick
from app.main import create_ingress_app
from app.manual_catalog import enqueue_manual_upcoming, remove_manual_upcoming
from app.models import (
    ProgramCreate,
    ProgramSlotInput,
    SourcePayload,
)
from app.models_api import CastDevice, FadeSettingsPayload
from app.models_upcoming import QueueManualAddRequest, QueueManualRemoveRequest
from app.pcm import CHUNK_BYTES, TICK_FRAMES
from app.proc_utils import AsyncProcess, build_file_input_cmd, build_output_cmd
from app.routes.deps import AppServices
from app.slot_policy import eof_fade_ms_for_slot
from app.sources import SourceResolver
from app.sources_media import ProbeResult, ffprobe_media
from tests.helpers import (
    BERLIN_TZ,
    FakeProcess,
    berlin_dt,
    make_source,
    make_test_config,
    update_program_slots,
)

_SAMPLE_2000 = 2000
_PCM_VAL = b"\x01\x00" * (CHUNK_BYTES // 2)
_PCM_2000 = struct.pack("<h", _SAMPLE_2000) * (TICK_FRAMES * 2)
_MP3_SYNC_FRAME = b"\xff\xfb\x90\x00" + (b"a" * 413)
_RSS_ONE = (
    '<rss version="2.0"><channel><item>'
    "<guid>ep-1</guid><title>Ep 1</title>"
    "<pubDate>Mon, 02 Mar 2026 07:00:00 +0100</pubDate>"
    '<enclosure url="https://cdn.example.com/ep1.mp3" />'
    "</item></channel></rss>"
)
_HTTP_OK = 200
_DEF_ID = "standardprogramm"
_POD_SLOT_START = 600
_POD_SLOT_END = 630
_EXP_TWO = 2
_EXP_THREE = 3
_EXP_FIVE = 5
_EXP_SIX = 6
_EXP_SEVEN = 7
_EXP_TWELVE = 12
_EXP_TWENTY_FIVE = 25
_EXP_FORTY = 40
_EXP_NINETY = 90
_EXP_EOF_PREROLL_MS = 2500
_FADE_DEF = 500
_FADE_LONG = 1200
_FADE_SAME = 400
_BURST_TICKS_15 = 15
_FRAMES_100 = 100
_FRAMES_50 = 50
_MIN_TIMEOUT_SEC = 0.02
_MAX_TIMEOUT_SEC = 0.3
_EARLY_READY_SEC = 0.25


def _fast_cfg(
    burst: int = _BURST_TICKS_15, wait_sec: float = 0.05
) -> EngineConfig:
    """Return fast EngineConfig for deterministic startup tests."""
    return EngineConfig(
        tick_sec=0.01,
        watchdog_sec=0.3,
        idle_shutdown_sec=1.0,
        prewarm=PrewarmConfig(
            cold_start_burst_ticks=burst,
            ready_wait_sec=wait_sec,
        ),
    )


def _stalled_proc(n_chunks: int = _EXP_FORTY) -> FakeProcess:
    """Create open stalled FakeProcess preloaded with n_chunks PCM chunks."""
    proc = FakeProcess(stall=True)
    for _ in range(n_chunks):
        proc.push_pcm(_PCM_VAL)
    return proc


async def _make_fake_encoder() -> tuple[FakeProcess, OutputEncoder]:
    """Create started OutputEncoder backed by an open stalled FakeProcess."""
    enc_proc = FakeProcess(stall=True, is_encoder=True)

    async def _spawn(_cmd: list[str], _stdin: bool) -> AsyncProcess:
        return enc_proc

    encoder = OutputEncoder(_spawn)
    await encoder.ensure_started()
    return enc_proc, encoder


async def _wait_until(pred: Callable[[], bool], ticks: int = 80) -> None:
    """Poll synchronous predicate across async loop ticks with timeout."""
    for _ in range(ticks):
        if pred():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("Timed out waiting for condition")


async def _wait_async(
    pred: Callable[[], Awaitable[bool]], ticks: int = 80
) -> None:
    """Poll asynchronous predicate across loop ticks with bounded timeout."""
    for _ in range(ticks):
        if await pred():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("Timed out waiting for async condition")


def _setup_media_db(tmp_path: Path) -> tuple[Path, Database]:
    """Create media directory with two stub MP3s and initialized SQLite DB."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    (media / "a.mp3").write_bytes(b"mp3-a")
    (media / "b.mp3").write_bytes(b"mp3-b")
    return media, Database(tmp_path / "radio.db")


def _add_podcast_slot(db: Database) -> str:
    """Create pod1 podcast source and configure 10:00 active slot."""
    pod = db.create_source(
        SourcePayload(
            name="Pod 1",
            type="podcast",
            url="https://cdn.example.com/feed.xml",
        )
    )
    slot = ProgramSlotInput(
        name="pod-slot",
        start_minute=_POD_SLOT_START,
        end_minute=_POD_SLOT_END,
        source_ids=[pod.id],
    )
    update_program_slots(db, slot)
    return pod.id


@dataclass
class _Harness:
    """Container of engine test dependencies and recorded fake processes."""

    db: Database
    media: Path
    engine: StreamEngine
    client: httpx.AsyncClient
    spawns: list[tuple[list[str], FakeProcess]] = field(default_factory=list)
    encoders: list[FakeProcess] = field(default_factory=list)
    decoders: list[FakeProcess] = field(default_factory=list)


class _SpyCastBackend:
    """Stub Cast backend recording engine state when play() executes."""

    kind = "ha"

    def __init__(self) -> None:
        """Initialize empty play log."""
        self.played: list[tuple[str, str, str]] = []
        self.engine: StreamEngine | None = None

    async def list_devices(self, _url: str) -> list[CastDevice]:
        """Return one synthetic Nest device."""
        return [
            CastDevice(
                device_id="n1", name="Nest", state="idle", is_casting_us=False
            )
        ]

    async def discover(self, url: str) -> list[CastDevice]:
        """Return synthetic device list."""
        return await self.list_devices(url)

    async def play(self, device_id: str, url: str, _title: str) -> None:
        """Capture stream engine state at moment Cast playback launches."""
        assert self.engine is not None
        status = await self.engine.get_status()
        self.played.append((device_id, url, status.state))

    async def stop(self, _device_id: str) -> None:
        """Record no-op Cast stop."""

    async def shutdown(self) -> None:
        """No-op backend cleanup."""


def _build_engine_harness(
    media: Path,
    db: Database,
    client: httpx.AsyncClient,
    dec_fn: Callable[[list[str]], FakeProcess],
    cfg: EngineConfig,
) -> _Harness:
    """Build StreamEngine and spy lists for deterministic harness tests."""
    spawns: list[tuple[list[str], FakeProcess]] = []
    encoders: list[FakeProcess] = []
    decoders: list[FakeProcess] = []

    async def _probe(_t: str, _to: float, _h: bool) -> ProbeResult:
        return ProbeResult(ok=True, duration_sec=60.0)

    async def _spawn(cmd: list[str], need_stdin: bool) -> AsyncProcess:
        proc = (
            FakeProcess(stall=True, is_encoder=True)
            if need_stdin
            else dec_fn(cmd)
        )
        spawns.append((cmd, proc))
        (encoders if need_stdin else decoders).append(proc)
        return proc

    resolver = SourceResolver(media, BERLIN_TZ, client, probe_fn=_probe)
    opts = EngineOptions(
        config=cfg,
        subprocess_factory=_spawn,
        now_fn=lambda: berlin_dt(2026, 6, 1, 10, 5),
    )
    url = "http://x/stream.mp3"
    deps = EngineDeps(db, resolver, BERLIN_TZ, "Europe/Berlin", url, opts)
    return _Harness(
        db, media, StreamEngine(deps), client, spawns, encoders, decoders
    )


@asynccontextmanager
async def _engine_ctx(
    tmp_path: Path,
    dec_fn: Callable[[list[str]], FakeProcess],
    burst: int = _BURST_TICKS_15,
    wait_sec: float = 0.05,
) -> AsyncIterator[_Harness]:
    """Yield isolated StreamEngine harness with fake FFmpeg and RSS mocks."""
    media, db = _setup_media_db(tmp_path)
    cfg = _fast_cfg(burst, wait_sec)
    rss = httpx.MockTransport(
        lambda _r: httpx.Response(_HTTP_OK, text=_RSS_ONE)
    )
    async with httpx.AsyncClient(transport=rss) as client:
        harness = _build_engine_harness(media, db, client, dec_fn, cfg)
        try:
            yield harness
        finally:
            await harness.engine.shutdown()


def _build_route_services(
    tmp_path: Path,
    client: httpx.AsyncClient,
    spawns: list[list[str]],
) -> tuple[AppServices, _SpyCastBackend]:
    """Build isolated AppServices and spy Cast backend for route tests."""
    media, db = _setup_media_db(tmp_path)

    async def _spawn(cmd: list[str], need_stdin: bool) -> AsyncProcess:
        spawns.append(cmd)
        return (
            FakeProcess(stall=True, is_encoder=True)
            if need_stdin
            else _stalled_proc(_EXP_FORTY)
        )

    resolver = SourceResolver(media, BERLIN_TZ, client)
    cfg: AppConfig = make_test_config(tmp_path, media)
    opts = EngineOptions(config=_fast_cfg(), subprocess_factory=_spawn)
    url = "http://test/stream.mp3"
    deps = EngineDeps(db, resolver, BERLIN_TZ, cfg.timezone, url, opts)
    engine = StreamEngine(deps)
    backend = _SpyCastBackend()
    backend.engine = engine
    svc = AppServices(
        cfg, BERLIN_TZ, db, resolver, engine, CastManager(url, backend)
    )
    return svc, backend


@asynccontextmanager
async def _route_ctx(
    tmp_path: Path,
) -> AsyncIterator[
    tuple[AppServices, _SpyCastBackend, httpx.AsyncClient, list[list[str]]]
]:
    """Yield ASGI FastAPI app, services, spy Cast backend, and spawn list."""
    spawns: list[list[str]] = []
    ok_tp = httpx.MockTransport(lambda _r: httpx.Response(_HTTP_OK))
    async with httpx.AsyncClient(transport=ok_tp) as client:
        svc, backend = _build_route_services(tmp_path, client, spawns)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_ingress_app(svc)),
            base_url="http://test",
        ) as asgi:
            try:
                yield svc, backend, asgi, spawns
            finally:
                await svc.engine.shutdown()


@asynccontextmanager
async def _probe_ctx(
    tmp_path: Path,
) -> AsyncIterator[tuple[HistoryRecorder, list[str], TrackPlan]]:
    """Yield HistoryRecorder, probed-path spy list, and local file plan."""
    media, db = _setup_media_db(tmp_path)
    probed: list[str] = []

    async def _probe(target: str, _to: float, _h: bool) -> ProbeResult:
        probed.append(target)
        return ProbeResult(ok=True, duration_sec=33.0)

    ok_tp = httpx.MockTransport(lambda _r: httpx.Response(_HTTP_OK))
    async with httpx.AsyncClient(transport=ok_tp) as client:
        res = SourceResolver(media, BERLIN_TZ, client, probe_fn=_probe)
        rec = HistoryRecorder(db, res, lambda: 10.0)
        src = make_source("nas_default", "file", url=None, path="")
        det = TrackDetails(file_path="a.mp3")
        yield rec, probed, TrackPlan(src, str(media / "a.mp3"), False, "a", det)


async def _wait_probe_done(active: ActivePlayback) -> None:
    """Wait until deferred probe task completes or clears on active."""
    await _wait_until(
        lambda: (
            active.trackers.probe_task is None
            or active.trackers.probe_task.done()
        )
    )


def _build_pctx(
    worker: InputWorker | None,
    encoder: OutputEncoder,
    burst: int = _BURST_TICKS_15,
    prewarm: bool = False,
) -> tuple[PumpContext, PcmMixer, PumpCoordinator]:
    """Build lightweight PumpContext with PumpCoordinator and PcmMixer."""
    coord = PumpCoordinator()
    coord.reset_for_start(burst)
    mixer = PcmMixer()
    ctrl = SimpleNamespace(active=None, state="starting", prewarm_mode=prewarm)
    pctx = PumpContext(
        ctrl,  # type: ignore[arg-type]
        mixer,
        encoder,
        coord,
        _fast_cfg(burst=burst),
    )
    if worker is not None:
        ctrl.active = SimpleNamespace(worker=worker)
    return pctx, mixer, coord


async def _make_preroll_encoder() -> OutputEncoder:
    """Create OutputEncoder preloaded with valid MP3 sync pre-roll."""
    enc_proc, encoder = await _make_fake_encoder()
    encoder.set_preroll_enabled(True)
    enc_proc.push_pcm(_MP3_SYNC_FRAME * _EXP_TWO)
    await _wait_until(lambda: encoder.preroll_bytes > 0)
    return encoder


def _make_ctrl_deps(
    db: Database, media: Path, client: httpx.AsyncClient
) -> ControllerDeps:
    """Assemble lightweight ControllerDeps for is_eof_ready unit checks."""
    res = SourceResolver(media, BERLIN_TZ, client)
    clocks = ClockPair(lambda: berlin_dt(2026, 6, 1, 10, 5), lambda: 1.0)
    return ControllerDeps(
        db,
        PlaybackPlanner(db, res),
        HistoryRecorder(db, res, clocks.mono_fn),
        PcmMixer(),
        lambda _c, _s: asyncio.sleep(0, result=FakeProcess()),  # type: ignore[arg-type]
        _fast_cfg(),
        clocks,
    )


async def _stop_all(*objs: object) -> None:
    """Await .stop() on any passed workers or OutputEncoders."""
    for obj in objs:
        await obj.stop()  # type: ignore[attr-defined]


def test_ffmpeg_fast_probe_and_output_cbr_flags() -> None:
    """Local file input omits +nobuffer/131072; output enforces 160k CBR."""
    in_cmd = build_file_input_cmd("/media/song.mp3", seek_sec=12.5)
    in_idx = in_cmd.index("-i")
    assert "+nobuffer" not in in_cmd and "131072" not in in_cmd
    assert in_cmd.index("-ss") < in_idx
    out_cmd = build_output_cmd()
    assert "160k" in out_cmd and "128k" not in out_cmd
    assert out_cmd[out_cmd.index("-reservoir") + 1] == "0"


async def test_ffprobe_cmd_avoids_tight_probe_caps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ffprobe_media omits tiny probe caps and sets UA on HTTP only."""
    seen: list[tuple[str, ...]] = []

    async def _fake_exec(*cmd: str, **_kw: object) -> FakeProcess:
        seen.append(cmd)
        return FakeProcess(chunks=[b'{"format": {"duration": "42.5"}}'])

    monkeypatch.setattr(
        sources_media.asyncio, "create_subprocess_exec", _fake_exec
    )
    res_local = await ffprobe_media("/media/a.mp3", is_http=False)
    res_http = await ffprobe_media("https://example.com/ep.mp3", is_http=True)
    assert res_local.ok and res_http.ok and len(seen) == _EXP_TWO
    assert "-user_agent" not in seen[0] and "-user_agent" in seen[1]
    for cmd in seen:
        assert "-probesize" not in cmd and "-analyzeduration" not in cmd


async def test_deferred_probe_waits_for_pcm(tmp_path: Path) -> None:
    """Duration probing waits until worker receives its first PCM byte."""
    async with _probe_ctx(tmp_path) as (rec, probed, plan):
        slow_p = FakeProcess(chunks=[], stall=True)
        slow_a = ActivePlayback(_DEF_ID, plan, InputWorker(slow_p, False), 10.0)
        await rec.on_playback_started(slow_a)
        await asyncio.sleep(0.01)
        assert not probed
        slow_p.push_pcm(_PCM_VAL)
        await _wait_probe_done(slow_a)
        assert slow_a.worker.has_pcm and len(probed) == 1
        await slow_a.worker.stop()


async def test_deferred_probe_skips_dead_worker(tmp_path: Path) -> None:
    """Duration probing skips subprocesses that terminate with zero PCM."""
    async with _probe_ctx(tmp_path) as (rec, probed, plan):
        dead_w = InputWorker(FakeProcess([], exit_code=1), False)
        dead_a = ActivePlayback(_DEF_ID, plan, dead_w, 10.0)
        await rec.on_playback_started(dead_a)
        await _wait_probe_done(dead_a)
        assert not dead_w.has_pcm and not probed
        await dead_w.stop()


async def test_silent_outgoing_worker_no_fade() -> None:
    """Silent/unready outgoing worker retires immediately without fade."""
    outgoing = InputWorker(FakeProcess(chunks=[]), False, lambda: 1.0)
    await _wait_until(lambda: outgoing.eof)
    incoming = InputWorker(
        FakeProcess(chunks=[_PCM_2000] * _EXP_THREE), False, lambda: 1.0
    )
    await _wait_until(incoming.ready_for_tick)
    mixer = PcmMixer()
    mixer.begin_crossfade(outgoing, crossfade_ms=_FADE_DEF)
    assert mixer.crossfade is None
    tick = mixer.next_tick(incoming)
    assert struct.unpack_from("<h", tick, 0)[0] == _SAMPLE_2000
    await mixer.clear()
    await incoming.stop()


async def test_outgoing_gain_equal_power_cosine() -> None:
    """_outgoing_gain follows cosine curve across normalized crossfade."""
    worker = InputWorker(FakeProcess(chunks=[]), False, lambda: 1.0)
    start = _outgoing_gain(CrossfadeState(worker, _FRAMES_100, 0, False))
    mid = _outgoing_gain(CrossfadeState(worker, _FRAMES_100, _FRAMES_50, True))
    end = _outgoing_gain(CrossfadeState(worker, _FRAMES_100, _FRAMES_100, True))
    assert start == pytest.approx(1.0)
    assert mid == pytest.approx(math.cos(math.pi / 4.0), abs=1e-4)
    assert end == pytest.approx(0.0, abs=1e-6)
    await worker.stop()


async def test_prepare_pump_tick_keeps_preroll_during_crossfade() -> None:
    """Active crossfade keeps pre-roll even before incoming becomes ready."""
    encoder = await _make_preroll_encoder()
    out_w = InputWorker(FakeProcess(chunks=[_PCM_VAL] * _EXP_FIVE), False)
    in_w = InputWorker(FakeProcess(chunks=[], stall=True), False)
    await _wait_until(out_w.ready_for_tick)
    pctx, mixer, _ = _build_pctx(in_w, encoder)
    mixer.begin_crossfade(out_w, crossfade_ms=_FADE_DEF)
    pctx.ctrl.state = "playing"
    hold, _ = prepare_pump_tick(pctx.ctrl, mixer, encoder, 0.2, pctx.cfg)
    assert not hold and encoder.preroll_bytes == len(_MP3_SYNC_FRAME) * _EXP_TWO
    await mixer.clear()
    prepare_pump_tick(pctx.ctrl, mixer, encoder, 0.2, pctx.cfg)
    assert encoder.preroll_bytes == 0
    await _stop_all(in_w, encoder)


async def test_eof_preroll_constants_and_manual_lead_fade() -> None:
    """Verify 2500 ms EOF pre-roll, 9.0 s cap, and manual item lead fade."""
    assert EOF_PREROLL_MS == _EXP_EOF_PREROLL_MS
    assert FILE_MAX_BUFFER_BYTES == CHUNK_BYTES * _EXP_NINETY
    file_src = make_source("nas", "file", url=None, path="")
    rad_src = make_source("rad", "radio")
    worker = InputWorker(FakeProcess(chunks=[]), False, lambda: 1.0)
    fade = FadeSettingsPayload(
        crossfade_ms=_FADE_LONG, same_source_crossfade_ms=_FADE_SAME
    )
    man_det = TrackDetails(file_path="a.mp3", is_manual=True)
    act_man = ActivePlayback(
        _DEF_ID,
        TrackPlan(file_src, "/m/a.mp3", False, "a", man_det),
        worker,
        1.0,
    )
    act_n = ActivePlayback(
        _DEF_ID, TrackPlan(file_src, "/m/b.mp3", False, "b"), worker, 1.0
    )
    now = berlin_dt(2026, 3, 2, 10, 0)
    assert (
        eof_fade_ms_for_slot(
            act_n, [ManualQueueItem("m1", rad_src, "R")], fade, now
        )
        == _FADE_LONG
    )
    assert eof_fade_ms_for_slot(act_man, [], fade, now) == _FADE_LONG
    assert eof_fade_ms_for_slot(act_n, [], fade, now) == _FADE_SAME
    await worker.stop()


async def test_cold_start_burst_respects_reserve_and_eof_keep() -> None:
    """Cold burst drains surplus PCM while preserving reserve and EOF floor."""
    enc_proc, encoder = await _make_fake_encoder()
    worker = InputWorker(_stalled_proc(_EXP_TWELVE), False)
    await _wait_until(
        lambda: worker.buffered_bytes == _EXP_TWELVE * CHUNK_BYTES
    )
    pctx, mixer, _ = _build_pctx(worker, encoder)
    bursted = await pump_and_burst(pctx, worker)
    assert bursted == _EXP_SIX and worker.buffered_bytes == BURST_RESERVE_BYTES
    assert len(enc_proc.stdin.written) == _EXP_SEVEN * CHUNK_BYTES  # type: ignore[union-attr]
    eof_w = InputWorker(
        FakeProcess(chunks=[_PCM_VAL] * _EXP_TWENTY_FIVE), False
    )
    await _wait_until(lambda: eof_w.eof)
    assert eof_w.buffered_bytes == EOF_BURST_KEEP_BYTES
    assert not can_burst_chunk(eof_w, mixer, _EXP_FIVE)
    await worker.stop()
    await eof_w.stop()
    await encoder.stop()


async def test_slow_local_file_prewarm_parks_after_burst() -> None:
    """Slow local files spend credits per ready tick until burst parks."""
    enc_proc, encoder = await _make_fake_encoder()
    slow_p = FakeProcess(chunks=[], stall=True)
    slow_w = InputWorker(slow_p, False)
    src = make_source("nas", "file", url=None, path="")
    slow_a = ActivePlayback(
        _DEF_ID, TrackPlan(src, "/m/a.mp3", False, "a"), slow_w, 1.0
    )
    pctx, _, coord = _build_pctx(None, encoder, burst=_EXP_THREE, prewarm=True)
    pctx.ctrl.active = slow_a
    for _ in range(_EXP_THREE):
        slow_p.push_pcm(_PCM_VAL)
        await _wait_until(slow_w.ready_for_tick)
        await run_pump_tick(pctx, 0.2)
    assert coord.burst_remaining == 0 and is_prewarm_parked(True, slow_a, 0)
    assert not await run_pump_tick(pctx, 0.2)
    assert len(enc_proc.stdin.written) == _EXP_THREE * CHUNK_BYTES  # type: ignore[union-attr]
    await _stop_all(slow_w, encoder)


async def test_short_eof_local_file_parks_without_draining() -> None:
    """Short EOF local files park immediately inside EOF_BURST_KEEP_BYTES."""
    _, encoder = await _make_fake_encoder()
    plan = TrackPlan(
        make_source("nas", "file", url=None, path=""), "/m/a.mp3", False, "a"
    )
    short_w = InputWorker(FakeProcess(chunks=[_PCM_VAL] * _EXP_FIVE), False)
    await _wait_until(lambda: short_w.eof)
    short_a = ActivePlayback(_DEF_ID, plan, short_w, 1.0)
    assert short_w.buffered_bytes <= EOF_BURST_KEEP_BYTES
    assert is_prewarm_parked(True, short_a, _BURST_TICKS_15)
    assert is_prewarm_satisfied(True, short_a, encoder, _BURST_TICKS_15)
    await short_w.stop()
    await encoder.stop()


async def test_podcast_clean_eof_blocked_in_prewarm(tmp_path: Path) -> None:
    """is_eof_ready suppresses clean EOF switches while prewarm_mode holds."""
    media, db = _setup_media_db(tmp_path)
    pod_id = _add_podcast_slot(db)
    rss = httpx.MockTransport(
        lambda _r: httpx.Response(_HTTP_OK, text=_RSS_ONE)
    )
    async with httpx.AsyncClient(transport=rss) as client:
        deps = _make_ctrl_deps(db, media, client)
        worker = InputWorker(
            FakeProcess(chunks=[_PCM_VAL] * _EXP_FIVE, exit_code=0), True
        )
        await _wait_until(lambda: worker.eof)
        plan = TrackPlan(
            db.get_source(pod_id), "https://cdn/ep1.mp3", True, "ep"
        )
        act = ActivePlayback(_DEF_ID, plan, worker, 1.0)
        rt = EngineRuntime(prewarm_mode=True)
        assert not await is_eof_ready(deps, act, rt)
        rt.prewarm_mode = False
        assert await is_eof_ready(deps, act, rt)
        await worker.stop()


async def _wait_pod_playing(engine: StreamEngine, pod_id: str) -> None:
    """Wait until promoted podcast stream reports active_source_id."""

    async def _pred() -> bool:
        st = await engine.get_status()
        return st.active_source_id == pod_id

    await _wait_async(_pred)


async def test_podcast_prewarm_parks_and_promotes_cleanly(
    tmp_path: Path,
) -> None:
    """Prewarmed podcast pops 0 PCM, records no history, and resumes at 0."""

    def _dec(_cmd: list[str]) -> FakeProcess:
        return FakeProcess(chunks=[_PCM_VAL] * _EXP_FORTY, exit_code=0)

    async with _engine_ctx(tmp_path, _dec, burst=_EXP_THREE) as env:
        pod_id = _add_podcast_slot(env.db)
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: bool(env.decoders) and bool(env.encoders))
        await asyncio.sleep(0.05)
        assert len(env.encoders[0].stdin.written) == 0  # type: ignore[union-attr]
        assert (
            env.db.history.get_podcast_progress(_DEF_ID, pod_id, "ep-1") == 0.0
        )
        assert not env.db.history.get_program_history(_DEF_ID).podcasts
        sub = env.engine.subscribe()
        first = await anext(sub)
        await _wait_pod_playing(env.engine, pod_id)
        assert first and len(env.decoders) == 1
        await sub.aclose()


async def test_manual_queue_prewarm_peeks_when_unchanged(
    tmp_path: Path,
) -> None:
    """Prewarmed manual queue keeps item queued until a listener connects."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_EXP_THREE
    ) as env:
        req = QueueManualAddRequest(source_id="nas_default", file_path="a.mp3")
        await enqueue_manual_upcoming(env.engine.upcoming, req)
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: len(env.decoders) == 1)
        assert (await env.engine.upcoming.get_upcoming()).items[0].is_manual
        sub = env.engine.subscribe()
        await anext(sub)

        async def _manual_consumed() -> bool:
            up = await env.engine.upcoming.get_upcoming()
            return not any(it.is_manual for it in up.items)

        await _wait_async(_manual_consumed)
        assert len(env.decoders) == 1
        await sub.aclose()


async def _replace_manual_item(
    env: _Harness, old_id: str, new_file: str
) -> None:
    """Swap manual queue entry during parked prewarm mode."""
    await remove_manual_upcoming(
        env.engine.upcoming, QueueManualRemoveRequest(manual_id=old_id)
    )
    await enqueue_manual_upcoming(
        env.engine.upcoming,
        QueueManualAddRequest(source_id="nas_default", file_path=new_file),
    )


async def test_manual_queue_mutation_triggers_stale_prewarm_replace(
    tmp_path: Path,
) -> None:
    """Mutating manual queue while parked swaps cleanly on listener connect."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_EXP_THREE
    ) as env:
        up_a = await enqueue_manual_upcoming(
            env.engine.upcoming,
            QueueManualAddRequest(source_id="nas_default", file_path="a.mp3"),
        )
        mid = next(it.manual_id for it in up_a.items if it.manual_id)
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: bool(env.decoders) and bool(env.encoders))
        env.encoders[0].push_pcm(_MP3_SYNC_FRAME * _EXP_TWO)
        # pylint: disable-next=protected-access
        await _wait_until(lambda: env.engine._encoder.preroll_bytes > 0)
        await _replace_manual_item(env, mid, "b.mp3")
        sub = env.engine.subscribe()
        await anext(sub)

        async def _promoted_b() -> bool:
            st = await env.engine.get_status()
            return st.state == "playing" and st.current_file_path == "b.mp3"

        await _wait_async(_promoted_b)
        assert len(env.decoders) == _EXP_TWO
        await sub.aclose()


async def test_music_prewarm_parks_masks_status_and_program_change_cuts(
    tmp_path: Path,
) -> None:
    """Prewarmed music bursts then parks, masks status, and cuts on switch."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_EXP_THREE
    ) as env:
        alt = env.db.create_program(
            ProgramCreate(
                name="Alternativ",
                default_source_id="nas_default",
                fallback_source_id="antenne_bayern",
                crossfade_ms=_FADE_DEF,
            )
        )
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(
            lambda: (
                bool(env.encoders)
                and len(env.encoders[0].stdin.written)
                >= _EXP_THREE * CHUNK_BYTES
            )  # type: ignore[union-attr]
        )
        parked = len(env.encoders[0].stdin.written)  # type: ignore[union-attr]
        await asyncio.sleep(0.05)
        assert len(env.encoders[0].stdin.written) == parked  # type: ignore[union-attr]
        st = await env.engine.get_status()
        assert st.active_source_id is None and not st.can_vote
        assert not env.db.history.get_program_history(_DEF_ID).music
        await env.db.run(env.db.set_active_program_id, alt.id)
        await env.engine.on_program_changed()
        await _wait_until(
            lambda: len(env.decoders) == _EXP_TWO and env.decoders[0].terminated
        )


async def test_prewarm_wait_ready_unblocks_early_and_times_out_cleanly(
    tmp_path: Path,
) -> None:
    """prewarm(wait_ready_sec) returns early on ready and bounds dead stall."""
    loop = asyncio.get_running_loop()
    async with _engine_ctx(
        tmp_path, lambda _c: FakeProcess([], stall=True), wait_sec=0.05
    ) as env:
        t0 = loop.time()
        await env.engine.prewarm(wait_ready_sec=0.04)
        assert _MIN_TIMEOUT_SEC <= (loop.time() - t0) < _MAX_TIMEOUT_SEC
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(10), wait_sec=0.5
    ) as env:
        t0 = loop.time()
        await env.engine.prewarm(wait_ready_sec=0.5)
        assert (loop.time() - t0) < _EARLY_READY_SEC


async def test_routes_cast_prewarm_triggers(tmp_path: Path) -> None:
    """GET /api/cast/devices?prewarm=true and /api/cast/play wake engine."""
    async with _route_ctx(tmp_path) as (svc, backend, asgi, spawns):
        assert (await asgi.get("./api/cast/devices")).status_code == _HTTP_OK
        assert not spawns
        r_pre = await asgi.get("./api/cast/devices?prewarm=true")
        assert r_pre.status_code == _HTTP_OK
        assert (await svc.engine.get_status()).state != "dormant" and spawns
        await svc.engine.shutdown()
        spawns.clear()
        res_play = await asgi.post("./api/cast/play", json={"device_id": "n1"})
        assert res_play.status_code == _HTTP_OK
        assert backend.played and backend.played[0][2] != "dormant"


async def test_routes_program_activate_vs_update_prewarm(
    tmp_path: Path,
) -> None:
    """Program activate prewarms dormant engine; PUT leaves dormant."""
    async with _route_ctx(tmp_path) as (svc, _backend, asgi, spawns):
        alt = svc.db.create_program(
            ProgramCreate(
                name="Alt",
                default_source_id="nas_default",
                fallback_source_id="antenne_bayern",
                crossfade_ms=_FADE_DEF,
            )
        )
        put_body = {
            "name": "Alt2",
            "default_source_id": "nas_default",
            "fallback_source_id": "antenne_bayern",
            "slots": [],
        }
        assert (
            await asgi.put(f"./api/programs/{alt.id}", json=put_body)
        ).status_code == _HTTP_OK
        assert not spawns
        res_act = await asgi.post(f"./api/programs/{alt.id}/activate")
        assert res_act.status_code == _HTTP_OK
        assert (await svc.engine.get_status()).state != "dormant" and spawns
