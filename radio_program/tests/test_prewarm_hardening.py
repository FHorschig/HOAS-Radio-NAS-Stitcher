# pylint: disable=protected-access
import asyncio
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app import proc_utils
from app.engine import StreamEngine
from app.engine_lifecycle import stop_streaming
from app.engine_mixer import PcmMixer
from app.engine_prewarm import PumpContext, PumpCoordinator, flush_burst
from app.engine_proc import InputWorker
from app.engine_promote import (
    promote_controller_from_prewarm,
    teardown_engine_locked,
)
from app.engine_state import (
    ActivePlayback,
    EngineConfig,
    PlanOutcome,
    PrewarmConfig,
    TrackDetails,
    TrackPlan,
)
from app.engine_wiring import (
    _notify_pump_after_ctrl,
    prepare_pump_tick,
    should_wait_early,
    sleep_next_tick,
)
from app.errors import ApiError
from app.manual_catalog import enqueue_manual_upcoming
from app.models import (
    ProgramCreate,
    ProgramDetail,
    ProgramSlotInput,
    ProgramUpdate,
    SourcePayload,
)
from app.models_upcoming import (
    QueueManualAddRequest,
    QueueMoveRequest,
    QueueSkipSlotRequest,
)
from app.pcm import CHUNK_BYTES, ReadyThresholds
from app.scheduler import SlotMatch
from app.vote_bridge import TrackVote
from tests.helpers import (
    FakeProcess,
    berlin_dt,
    make_source,
    update_program_slots,
)
from tests.test_startup_prewarm import (
    _add_podcast_slot,
    _engine_ctx,
    _make_ctrl_deps,
    _make_fake_encoder,
    _make_preroll_encoder,
    _setup_media_db,
    _stalled_proc,
    _wait_async,
    _wait_until,
)

_PCM_VAL = b"\x01\x00" * (CHUNK_BYTES // 2)
_DEF_ID = "standardprogramm"
_EXP_TWO = 2
_EXP_THREE = 3
_EXP_FOUR = 4
_EXP_FORTY = 40
_ERR_CONFLICT = 409
_FAST_BURST = 3


def _poll_status(
    engine: StreamEngine, pred: Callable[[object], bool]
) -> object:
    """Return awaitable predicate polling engine.get_status()."""

    async def _check() -> bool:
        return pred(await engine.get_status())

    return _wait_async(_check)


async def _subscribe_until_playing(engine: StreamEngine) -> object:
    """Subscribe a client and wait until stream reports state='playing'."""
    sub = engine.subscribe()
    await anext(sub)
    await _poll_status(engine, lambda s: s.state == "playing")  # type: ignore[attr-defined]
    return sub


async def test_c1_idle_shutdown_aborts_on_concurrent_prewarm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent prewarm during idle teardown prevents orphan teardown."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: bool(env.engine._tasks.ctrl))
        orig_cancel = proc_utils.cancel_task
        raced = False

        async def _slow_cancel(task: object) -> None:
            nonlocal raced
            await orig_cancel(task)  # type: ignore[arg-type]
            if not raced:
                raced = True
                await env.engine.prewarm(wait_ready_sec=0.05)

        monkeypatch.setattr("app.engine_lifecycle.cancel_task", _slow_cancel)
        await stop_streaming(
            env.engine._pctx, env.engine._tasks, require_idle=True
        )
        assert env.engine._ctrl.prewarm_mode and env.engine._tasks.ctrl
        assert env.engine._ctrl.state != "dormant"


async def test_c1_concurrent_prewarm_subscribe_leaves_no_idle_timer(
    tmp_path: Path,
) -> None:
    """Concurrent prewarm and subscribe cleans up idle timer on listen."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        sub = env.engine.subscribe()
        pre_t = asyncio.create_task(env.engine.prewarm())
        chunk_t = asyncio.create_task(anext(sub))
        await pre_t
        await chunk_t
        assert env.engine._tasks.idle is None
        assert env.engine._encoder.listener_count == 1
        await sub.aclose()


async def test_h1_manual_failure_in_prewarm_backs_off_no_spin(
    tmp_path: Path,
) -> None:
    """Failing manual item in prewarm backs off without 10 Hz respawns."""
    spawns = 0

    def _dec(_cmd: list[str]) -> FakeProcess:
        nonlocal spawns
        spawns += 1
        return (
            FakeProcess([], exit_code=1)
            if spawns == 1
            else _stalled_proc(_EXP_FORTY)
        )

    async with _engine_ctx(tmp_path, _dec, burst=_FAST_BURST) as env:
        req = QueueManualAddRequest(source_id="nas_default", file_path="a.mp3")
        await enqueue_manual_upcoming(env.engine.upcoming, req)
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: env.engine._ctrl.state == "error")
        await asyncio.sleep(0.05)
        assert spawns == 1 and env.engine._ctrl.runtime.manual_queue_for(
            _DEF_ID
        )
        sub = await _subscribe_until_playing(env.engine)
        assert spawns == _EXP_TWO
        await sub.aclose()  # type: ignore[attr-defined]


async def test_h2_skip_rejected_409_during_prewarm_mode(
    tmp_path: Path,
) -> None:
    """skip_slot and skip_song reject with 409 during parked prewarm mode."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        _add_podcast_slot(env.db)
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: env.engine._ctrl.active is not None)
        with pytest.raises(ApiError) as exc1:
            await env.engine.skip_slot()
        with pytest.raises(ApiError) as exc2:
            await env.engine.skip_song()
        assert exc1.value.status_code == _ERR_CONFLICT
        assert exc2.value.status_code == _ERR_CONFLICT
        assert not env.engine._ctrl.runtime.skipped_for(_DEF_ID)
        assert not env.db.history.get_program_history(_DEF_ID).podcasts


async def test_h3_prewarm_and_activate_in_post_disconnect_window(
    tmp_path: Path,
) -> None:
    """Activate and prewarm at 0 listeners re-enter prewarm without play."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        sub = await _subscribe_until_playing(env.engine)
        await sub.aclose()  # type: ignore[attr-defined]
        alt = env.db.create_program(
            ProgramCreate(
                name="PodAlt",
                default_source_id="nas_default",
                fallback_source_id="antenne_bayern",
            )
        )
        pod = env.db.create_source(
            SourcePayload(
                name="P",
                type="podcast",
                url="https://cdn.example.com/feed.xml",
            )
        )
        slot = ProgramSlotInput(
            name="S", start_minute=600, end_minute=630, source_ids=[pod.id]
        )
        env.db.update_program(
            alt.id,
            ProgramUpdate(
                name=alt.name, source_ids=alt.source_ids, slots=[slot]
            ),
        )
        await env.db.run(env.db.set_active_program_id, alt.id)
        await env.engine.on_program_changed()
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(
            lambda: (
                env.engine._ctrl.active is not None
                and env.engine._ctrl.active.program_id == alt.id
            )
        )
        assert env.engine._ctrl.prewarm_mode
        assert not env.db.history.get_program_history(alt.id).podcasts


async def test_h3_direct_prewarm_in_post_disconnect_window(
    tmp_path: Path,
) -> None:
    """Calling prewarm() during post-disconnect idle window parks prewarm."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        sub = await _subscribe_until_playing(env.engine)
        await sub.aclose()  # type: ignore[attr-defined]
        assert not env.engine._ctrl.prewarm_mode
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(
            lambda: (
                env.engine._ctrl.prewarm_mode
                and env.engine._ctrl.active is not None
            )
        )
        assert env.engine._ctrl.state != "dormant"


async def test_h4_skip_parked_slot_drops_on_promote(tmp_path: Path) -> None:
    """Skipping parked slot via Next 30 drops it cleanly on promote."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        other = env.db.create_source(
            SourcePayload(name="O", type="file", path="")
        )
        slot = ProgramSlotInput(
            name="SlotA",
            start_minute=600,
            end_minute=630,
            source_ids=[other.id],
        )
        update_program_slots(env.db, slot)
        prog = env.db.get_active_program()
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: env.engine._ctrl.active is not None)
        ws: datetime = (
            env.engine._ctrl.active.plan.details.slot_match.window_start  # type: ignore[union-attr]
        )
        req = QueueSkipSlotRequest(
            slot_id=prog.slots[0].id, slot_window_start=ws.isoformat()
        )
        await env.engine.upcoming.skip_slot_occurrence(req)
        sub = await _subscribe_until_playing(env.engine)
        assert (await env.engine.get_status()).active_slot_id is None
        await sub.aclose()  # type: ignore[attr-defined]


async def test_h5_prewarm_swap_clears_preroll_and_recovery_no_fade(
    tmp_path: Path,
) -> None:
    """Worker swap in prewarm clears preroll and recovery skips fade."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        pctx = env.engine._pctx
        pctx.ctrl.prewarm_mode = True
        pctx.encoder._preroll.extend(b"stale")
        pctx.coord.burst_remaining = 0
        pctx.ctrl.active = SimpleNamespace(worker=None)  # type: ignore[assignment]
        _notify_pump_after_ctrl(pctx, object(), "starting")
        assert (
            pctx.encoder.preroll_bytes == 0
            and pctx.coord.burst_remaining == _FAST_BURST
        )
        pctx.ctrl.active = None
        prog = env.db.get_active_program()
        await pctx.ctrl.switch_to_planned(prog, crossfade=False)
        await _wait_until(pctx.ctrl.active.worker.ready_for_tick)  # type: ignore[union-attr]
        await pctx.ctrl._retry_recovery(prog, 999.0)
        assert pctx.mixer.crossfade is None


async def test_m1_wait_wake_or_tick_cancels_children_on_cancel() -> None:
    """Cancelling wait_wake_or_tick cleans up child timeout/wake tasks."""
    coord = PumpCoordinator()
    before = len(asyncio.all_tasks())
    task = asyncio.create_task(coord.wait_wake_or_tick(5.0, None))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert len(asyncio.all_tasks()) == before


def _build_swap_pctx(encoder: object, w1: InputWorker) -> PumpContext:
    """Build PumpContext whose ctrl.active swaps away from w1."""
    coord = PumpCoordinator()
    coord.reset_for_start(_FAST_BURST)
    ctrl = SimpleNamespace(
        active=SimpleNamespace(worker=w1), state="starting", prewarm_mode=False
    )
    return PumpContext(
        ctrl,  # type: ignore[arg-type]
        PcmMixer(),
        encoder,  # type: ignore[arg-type]
        coord,
        EngineConfig(prewarm=PrewarmConfig(_FAST_BURST, 0.05)),
    )


async def test_m2_flush_burst_aborts_on_active_swap() -> None:
    """flush_burst halts immediately if active worker swaps mid-flush."""
    enc_p, encoder = await _make_fake_encoder()
    w1, w2 = (
        InputWorker(_stalled_proc(10), False),
        InputWorker(_stalled_proc(10), False),
    )
    await _wait_until(lambda: w1.buffered_bytes == 10 * CHUNK_BYTES)
    pctx = _build_swap_pctx(encoder, w1)
    orig_write = enc_p.stdin.write  # type: ignore[union-attr]

    def _swap(data: bytes) -> None:
        orig_write(data)
        pctx.ctrl.active = SimpleNamespace(worker=w2)  # type: ignore[assignment]

    enc_p.stdin.write = _swap  # type: ignore[union-attr,method-assign]
    assert await flush_burst(pctx, w1) == 1
    await w1.stop()
    await w2.stop()
    await encoder.stop()


async def test_m3_promote_clears_error_and_handles_sqlite_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Promote clears error on healthy track and recovers from SQLite error."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY)
    ) as env:
        ctrl = env.engine._ctrl
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: ctrl.active is not None)
        ctrl.runtime.set_error("stream_stalled", "stale")
        assert not await promote_controller_from_prewarm(ctrl, ctrl._deps)
        assert ctrl.runtime.feedback.last_error_code is None
        ctrl.prewarm_mode = True
        monkeypatch.setattr(
            ctrl._deps.db,
            "get_active_program",
            lambda: (_ for _ in ()).throw(sqlite3.OperationalError("busy")),
        )
        assert await promote_controller_from_prewarm(ctrl, ctrl._deps)
        assert not ctrl.prewarm_mode and ctrl.active is None
        await teardown_engine_locked(env.engine._pctx)


async def _make_pod_pctx() -> tuple[PumpContext, InputWorker]:
    """Create PumpContext parked on a ready podcast track with pre-roll."""
    encoder = await _make_preroll_encoder()
    pod = make_source("pod", "podcast", url="https://e.com/f.xml")
    w = InputWorker(_stalled_proc(5), True)
    await _wait_until(w.ready_for_tick)
    ctrl = SimpleNamespace(
        active=ActivePlayback(_DEF_ID, TrackPlan(pod, "u", True, "p"), w, 1.0),
        state="playing",
        prewarm_mode=True,
    )
    pctx = PumpContext(
        ctrl,  # type: ignore[arg-type]
        PcmMixer(),
        encoder,
        PumpCoordinator(),
        EngineConfig(tick_sec=0.1),
    )
    return pctx, w


async def test_m6_steady_clock_and_m7_podcast_preroll() -> None:
    """Cover M6 live clock stability and M7 podcast preroll disable."""
    pctx, w = await _make_pod_pctx()
    prepare_pump_tick(pctx.ctrl, pctx.mixer, pctx.encoder, 0.2, pctx.cfg)
    assert pctx.encoder.preroll_bytes == 0
    assert not pctx.encoder._preroll_enabled
    pctx.ctrl.prewarm_mode = False
    assert not should_wait_early(pctx)
    pctx.coord.wake()
    assert await sleep_next_tick(
        pctx, lambda: 10.0, 10.0, wait_ctrl=True
    ) == pytest.approx(10.1)
    await w.stop()
    await pctx.encoder.stop()


async def test_m4_error_recovery_in_prewarm_resets_error_state(
    tmp_path: Path,
) -> None:
    """Activating new worker from error state resets ctrl.state to starting."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(10), burst=_FAST_BURST
    ) as env:
        ctrl = env.engine._ctrl
        ctrl.prewarm_mode = True
        ctrl.state = "error"
        await ctrl.switch_to_planned(env.db.get_active_program(), False)
        assert ctrl.state == "starting" and ctrl.active is not None


async def test_l1_deck_mutation_invalidates_parked_nas_track(
    tmp_path: Path,
) -> None:
    """Next 30 reorder or dislike during prewarm invalidates parked NAS."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        await env.engine.prewarm(wait_ready_sec=0.05)
        await _wait_until(lambda: env.engine._ctrl.active is not None)
        first = env.engine._ctrl.active.plan.details.file_path  # type: ignore[union-attr]
        other = "b.mp3" if first == "a.mp3" else "a.mp3"
        await env.engine.upcoming.move_item(
            QueueMoveRequest(
                source_id="nas_default",
                file_path=other,
                from_index=0,
                to_index=0,
            )
        )
        assert (
            env.engine._ctrl.runtime.deck_gen
            != env.engine._ctrl.runtime.parked_deck_gen
        )
        await env.engine.apply_vote(TrackVote(file_path=other, vote=-1))
        sub = env.engine.subscribe()
        await anext(sub)
        assert len(env.decoders) == _EXP_TWO
        await sub.aclose()


def _make_overrun_pod_active(
    env: SimpleNamespace,
) -> tuple[ProgramDetail, ActivePlayback]:
    """Create ended 9:00-10:00 podcast slot and ActivePlayback at overrun."""
    pod = env.db.create_source(
        SourcePayload(
            name="Pod Over",
            type="podcast",
            url="https://cdn.example.com/feed.xml",
        )
    )
    slot = ProgramSlotInput(
        name="pod-over",
        start_minute=540,
        end_minute=600,
        source_ids=[pod.id],
        end_on_episode_conclude=True,
    )
    update_program_slots(env.db, slot)
    prog = env.db.get_active_program()
    sm = SlotMatch(
        prog.slots[0],
        berlin_dt(2026, 6, 1, 9, 0),
        berlin_dt(2026, 6, 1, 10, 0),
        False,
    )
    plan = TrackPlan(
        pod,
        "https://e/1.mp3",
        True,
        "ep",
        TrackDetails(slot_match=sm),
    )
    return prog, ActivePlayback(
        prog.id, plan, InputWorker(_stalled_proc(5), True), 1.0
    )


async def test_l2_prewarm_controller_switches_past_overrun_podcast(
    tmp_path: Path,
) -> None:
    """PlaybackController ignores podcast overrun hold during prewarm_mode."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(_EXP_FORTY), burst=_FAST_BURST
    ) as env:
        _, active = _make_overrun_pod_active(env)
        env.engine._ctrl.prewarm_mode = True
        env.engine._ctrl.active = active
        await env.engine._ctrl.step()
        assert env.engine._ctrl.active.plan.source.id == "nas_default"


async def test_l3_single_chunk_threshold_sets_started_once() -> None:
    """Initial threshold <= CHUNK_BYTES initializes started_once=True."""
    thr = ReadyThresholds(CHUNK_BYTES, CHUNK_BYTES * _EXP_THREE)
    w_one = InputWorker(_stalled_proc(1), True, lambda: 1.0, thr)
    assert w_one._sync.started_once
    await w_one.stop()


async def test_l3_two_stage_ready_thresholds_and_rebuffer() -> None:
    """Two-stage ReadyThresholds transitions initial -> rebuffer cleanly."""
    p = FakeProcess([], stall=True)
    thr = ReadyThresholds(CHUNK_BYTES * _EXP_TWO, CHUNK_BYTES * _EXP_FOUR)
    w_two = InputWorker(p, True, lambda: 1.0, thr)
    p.push_pcm(_PCM_VAL)
    await _wait_until(lambda: w_two.buffered_bytes == CHUNK_BYTES)
    assert not w_two.ready_for_tick()
    p.push_pcm(_PCM_VAL)
    await _wait_until(w_two.ready_for_tick)
    assert w_two.pop_tick() == _PCM_VAL and w_two.pop_tick() == _PCM_VAL
    assert w_two.pop_tick() == b"" and not w_two.ready_for_tick()
    for _ in range(_EXP_FOUR):
        p.push_pcm(_PCM_VAL)
    await _wait_until(w_two.ready_for_tick)
    await w_two.stop()


async def _resolve_at_ten_five(
    engine: StreamEngine, prog: ProgramDetail
) -> PlanOutcome:
    """Resolve active program schedule at 2026-06-01 10:05."""
    rt = engine._ctrl.runtime
    return await engine._ctrl.planner.resolve_next(
        prog,
        berlin_dt(2026, 6, 1, 10, 5),
        rt.skipped_for(prog.id),
        set(),
    )


def _seed_empty_slot(env: SimpleNamespace) -> tuple[Path, ProgramDetail, str]:
    """Create an empty-dir file source and active slot for recovery tests."""
    empty_dir = env.media / "slot_empty"
    empty_dir.mkdir()
    src = env.db.create_source(
        SourcePayload(name="EmptyDir", type="file", path="slot_empty")
    )
    slot = ProgramSlotInput(
        name="S", start_minute=600, end_minute=630, source_ids=[src.id]
    )
    update_program_slots(env.db, slot)
    return empty_dir, env.db.get_active_program(), src.id


async def test_empty_file_slot_recovers_without_blacklisting(
    tmp_path: Path,
) -> None:
    """Empty file slot returns folder_empty instead of permanent blacklist."""
    async with _engine_ctx(
        tmp_path, lambda _c: _stalled_proc(10), burst=_FAST_BURST
    ) as env:
        empty_dir, prog, src_id = _seed_empty_slot(env)
        out1 = await _resolve_at_ten_five(env.engine, prog)
        assert out1.completed_slot_key is None
        assert out1.error_code == "folder_empty"
        assert not env.engine._ctrl.runtime.skipped_for(prog.id)
        (empty_dir / "track.mp3").write_bytes(b"mp3")
        env.engine._deps.resolver.nas_cache._entries.clear()
        out2 = await _resolve_at_ten_five(env.engine, prog)
        assert out2.plan is not None
        assert out2.plan.source.id == src_id


async def test_controller_deps_fixture_smoke(tmp_path: Path) -> None:
    """Verify helper _make_ctrl_deps builds valid empty deps cleanly."""
    media, db = _setup_media_db(tmp_path)
    async with httpx.AsyncClient() as client:
        assert _make_ctrl_deps(db, media, client) is not None
