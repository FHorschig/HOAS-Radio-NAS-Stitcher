import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime

from app.db import Database
from app.engine_controller import ClockPair, ControllerDeps, PlaybackController
from app.engine_encoder import OutputEncoder
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_prewarm import PumpContext
from app.engine_promote import teardown_engine_locked
from app.engine_resolve import PlaybackPlanner
from app.engine_state import EngineDeps
from app.engine_wiring import EngineTasks, should_wait_early
from app.models import ProgramDetail
from app.proc_utils import cancel_task
from app.upcoming import EngineHooks, UpcomingContext, UpcomingService

IdleCoroFn = Callable[[], Coroutine[object, object, None]]


def build_controller(
    deps: EngineDeps,
    mixer: PcmMixer,
    now_fn: Callable[[], datetime],
) -> PlaybackController:
    """Assemble PlaybackController and its collaborators."""
    deps.resolver.metadata.attach_store(deps.db.metadata)
    opts = deps.options
    planner = PlaybackPlanner(deps.db, deps.resolver, opts.rng, now_fn)
    history = HistoryRecorder(
        deps.db,
        deps.resolver,
        opts.mono_fn,
        opts.config.retries.radio_flush_sec,
    )
    ctrl_deps = ControllerDeps(
        deps.db,
        planner,
        history,
        mixer,
        opts.subprocess_factory,
        opts.config,
        ClockPair(now_fn, opts.mono_fn),
    )
    return PlaybackController(ctrl_deps)


def _sync_pump_after_preempt(pctx: PumpContext) -> None:
    """Clear stale radio preroll and re-arm or wake pump after preempt."""
    pctx.encoder.clear_preroll()
    if pctx.ctrl.prewarm_mode:
        pctx.coord.reset_for_start(pctx.cfg.prewarm.cold_start_burst_ticks)
    elif should_wait_early(pctx):
        pctx.coord.wake()


async def _preempt_radio(pctx: PumpContext, prog: ProgramDetail) -> None:
    """Preempt live or prewarmed radio immediately for manual queue."""
    act = pctx.ctrl.active
    if act is None or act.plan.source.type != "radio":
        return
    await pctx.ctrl.switch_to_planned(prog, not pctx.ctrl.prewarm_mode)
    _sync_pump_after_preempt(pctx)


def build_upcoming(
    deps: EngineDeps,
    pctx: PumpContext,
    lock: asyncio.Lock,
    skip_slot_fn: Callable[[], Awaitable[None]],
) -> UpcomingService:
    """Assemble UpcomingService bound to engine runtime, lock, and hooks."""
    ctrl = pctx.ctrl

    async def _on_preempt_radio(prog: ProgramDetail) -> None:
        await _preempt_radio(pctx, prog)

    hooks = EngineHooks(
        active_fn=lambda: None if ctrl.prewarm_mode else ctrl.active,
        state_fn=lambda: "dormant" if ctrl.prewarm_mode else ctrl.state,
        skip_active_slot_fn=skip_slot_fn,
        preempt_radio_fn=_on_preempt_radio,
        overrun_cap_sec=deps.options.config.retries.overrun_cap_sec,
    )
    ctx = UpcomingContext(
        db=deps.db,
        resolver=deps.resolver,
        planner=ctrl.planner,
        runtime=ctrl.runtime,
        lock=lock,
        clocks=ctrl.clocks,
        hooks=hooks,
    )
    return UpcomingService(ctx)


def cancel_idle_locked(tasks: EngineTasks) -> None:
    """Cancel pending idle shutdown timer under engine lock."""
    if tasks.idle is not None:
        tasks.idle.cancel()
        tasks.idle = None


def arm_idle_locked(
    tasks: EngineTasks,
    encoder: OutputEncoder,
    idle_fn: IdleCoroFn,
) -> None:
    """Arm idle shutdown timer when no HTTP listener is attached."""
    if encoder.listener_count == 0 and tasks.idle is None:
        tasks.idle = asyncio.create_task(idle_fn())


async def _reset_to_prewarm_locked(pctx: PumpContext) -> None:
    """Tear down post-disconnect live track and park fresh prewarm."""
    await pctx.ctrl.teardown(clean_eof=False)
    pctx.ctrl.prewarm_mode = True
    pctx.ctrl.state = "starting"
    pctx.ctrl.runtime.next_retry_mono = 0.0
    pctx.encoder.clear_preroll()
    pctx.coord.reset_for_start(pctx.cfg.prewarm.cold_start_burst_ticks)


async def prepare_prewarm_entry_locked(pctx: PumpContext) -> None:
    """Enter parked prewarm from dormant or 0-listener post-disconnect."""
    if pctx.ctrl.state == "dormant":
        pctx.ctrl.prewarm_mode = True
    elif not pctx.ctrl.prewarm_mode:
        await _reset_to_prewarm_locked(pctx)


async def promote_prewarm_locked(pctx: PumpContext) -> None:
    """Promote parked track, clearing stale pre-roll if switched."""
    if await pctx.ctrl.promote_from_prewarm():
        pctx.encoder.clear_preroll()
        pctx.coord.reset_for_start(pctx.cfg.prewarm.cold_start_burst_ticks)


async def switch_program_change(
    pctx: PumpContext, db: Database, has_clients: bool
) -> None:
    """Switch active or parked worker when active program changes."""
    if pctx.ctrl.state == "dormant":
        return
    if not has_clients and not pctx.ctrl.prewarm_mode:
        await _reset_to_prewarm_locked(pctx)
    prog = await db.run(db.get_active_program)
    await pctx.ctrl.switch_to_planned(prog, crossfade=has_clients)
    if not has_clients:
        pctx.coord.reset_for_start(pctx.cfg.prewarm.cold_start_burst_ticks)


async def _pop_loop_tasks_locked(
    pctx: PumpContext,
    tasks: EngineTasks,
    require_idle: bool,
) -> tuple[int, asyncio.Task[None] | None, asyncio.Task[None] | None] | None:
    """Pop running loop tasks under lock, or None if listener attached."""
    async with tasks.lock:
        if require_idle and pctx.encoder.listener_count > 0:
            return None
        ctrl, tasks.ctrl = tasks.ctrl, None
        pump, tasks.pump = tasks.pump, None
        return tasks.lifecycle_gen, ctrl, pump


def _should_abort_teardown(
    pctx: PumpContext, tasks: EngineTasks, stop_gen: int
) -> bool:
    """Return True if a listener or new prewarm superseded this shutdown."""
    return (
        pctx.encoder.listener_count > 0
        or tasks.lifecycle_gen != stop_gen
        or tasks.ctrl is not None
        or tasks.pump is not None
    )


async def _teardown_if_current(
    pctx: PumpContext,
    tasks: EngineTasks,
    require_idle: bool,
    stop_gen: int,
) -> None:
    """Finish teardown under lock unless an idle shutdown was superseded."""
    async with tasks.lock:
        if require_idle and _should_abort_teardown(pctx, tasks, stop_gen):
            return
        await teardown_engine_locked(pctx)


async def stop_streaming(
    pctx: PumpContext, tasks: EngineTasks, require_idle: bool = False
) -> None:
    """Stop ctrl/pump loops and tear down if no newer session took over."""
    popped = await _pop_loop_tasks_locked(pctx, tasks, require_idle)
    if popped is None:
        return
    stop_gen, ctrl, pump = popped
    await cancel_task(ctrl)
    await cancel_task(pump)
    await _teardown_if_current(pctx, tasks, require_idle, stop_gen)


async def idle_shutdown(pctx: PumpContext, tasks: EngineTasks) -> None:
    """Wait idle_shutdown_sec and stop FFmpeg processes if still empty."""
    try:
        await asyncio.sleep(pctx.cfg.idle_shutdown_sec)
    except asyncio.CancelledError:
        return
    if tasks.idle is asyncio.current_task():
        tasks.idle = None
    if pctx.encoder.listener_count == 0:
        await stop_streaming(pctx, tasks, require_idle=True)
