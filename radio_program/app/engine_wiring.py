import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime

from app.db import Database
from app.engine_controller import ClockPair, ControllerDeps, PlaybackController
from app.engine_encoder import OutputEncoder
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_prewarm import (
    PumpContext,
    is_prewarm_parked,
    is_prewarm_satisfied,
    pump_and_burst,
    sync_steady_state,
)
from app.engine_proc import InputWorker
from app.engine_resolve import PlaybackPlanner
from app.engine_state import EngineConfig, EngineDeps
from app.models import ProgramDetail, StreamState
from app.upcoming import EngineHooks, UpcomingContext, UpcomingService

LOGGER = logging.getLogger(__name__)
STARTUP_GRACE_RATIO = 0.25


@dataclass
class EngineTasks:
    """Background asyncio tasks and shared lock owned by StreamEngine."""

    pump: asyncio.Task[None] | None = None
    ctrl: asyncio.Task[None] | None = None
    idle: asyncio.Task[None] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def sync_encoder_preroll(
    state: StreamState,
    active_pcm: bool,
    encoder: OutputEncoder,
) -> None:
    """Keep encoder pre-roll recording fresh and clear on error state."""
    if state == "error":
        encoder.clear_preroll()
    encoder.set_preroll_enabled(active_pcm)


def should_hold_startup_silence(
    state: StreamState,
    has_audio: bool,
    elapsed: float,
    cfg: EngineConfig,
) -> bool:
    """Return True when pump should hold leading cold-start silence."""
    if has_audio or state != "starting":
        return False
    cap = min(
        cfg.startup_silence_grace_sec, cfg.watchdog_sec * STARTUP_GRACE_RATIO
    )
    return elapsed < cap


def prepare_pump_tick(
    ctrl: PlaybackController,
    mixer: PcmMixer,
    encoder: OutputEncoder,
    elapsed: float,
    cfg: EngineConfig,
) -> tuple[bool, InputWorker | None]:
    """Check cold-start silence hold, sync pre-roll, and return worker."""
    worker = ctrl.active.worker if ctrl.active else None
    ready = worker is not None and worker.ready_for_tick()
    in_fade = mixer.crossfade is not None
    if should_hold_startup_silence(ctrl.state, ready or in_fade, elapsed, cfg):
        return True, None
    sync_encoder_preroll(ctrl.state, ready or in_fade, encoder)
    return False, worker


def _handle_parked_prewarm(pctx: PumpContext) -> bool:
    """Return True if prewarm pump is parked, marking ready when warm."""
    ctrl, coord = pctx.ctrl, pctx.coord
    parked = is_prewarm_parked(
        ctrl.prewarm_mode, ctrl.active, coord.burst_remaining
    )
    if not parked:
        return False
    if is_prewarm_satisfied(
        True, ctrl.active, pctx.encoder, coord.burst_remaining
    ):
        coord.mark_ready()
    return True


async def run_pump_tick(pctx: PumpContext, elapsed: float) -> bool:
    """Execute one pump tick, optional cold-start burst, and prewarm park."""
    hold, worker = prepare_pump_tick(
        pctx.ctrl, pctx.mixer, pctx.encoder, elapsed, pctx.cfg
    )
    if hold or _handle_parked_prewarm(pctx):
        return False
    bursted = await pump_and_burst(pctx, worker)
    sync_steady_state(pctx, worker, bursted)
    return bursted > 0


def compute_tick_step(
    next_tick: float, now: float, cfg: EngineConfig
) -> tuple[float, float]:
    """Return (new_next_tick, sleep_delay) respecting >0.5 s drift clamp."""
    nxt = next_tick + cfg.tick_sec
    if now - nxt > cfg.drift_clamp_sec:
        return now, 0.0
    return nxt, max(0.0, nxt - now)


async def sleep_next_tick(
    pctx: PumpContext,
    mono_fn: Callable[[], float],
    next_tick: float,
    wait_ctrl: bool = False,
) -> float:
    """Sleep remaining tick delay or wake early on ctrl/worker readiness."""
    nxt, delay = compute_tick_step(next_tick, mono_fn(), pctx.cfg)
    if delay <= 0.0 or not wait_ctrl:
        if delay > 0.0:
            await asyncio.sleep(delay)
        return nxt
    worker = pctx.ctrl.active.worker if pctx.ctrl.active else None
    woke = await pctx.coord.wait_wake_or_tick(delay, worker)
    return mono_fn() if woke else nxt


def _notify_pump_after_ctrl(pctx: PumpContext, prev: object) -> None:
    """Wake pump on worker change and unblock prewarm waiters on error."""
    if pctx.ctrl.active is not prev or pctx.ctrl.state == "error":
        pctx.coord.wake()
    if pctx.ctrl.state == "error":
        pctx.coord.mark_ready()


async def run_ctrl_step(pctx: PumpContext, lock: asyncio.Lock) -> None:
    """Execute one controller step, logging transient SQLite errors."""
    prev = pctx.ctrl.active
    try:
        async with lock:
            await pctx.ctrl.step()
    except sqlite3.Error as exc:
        LOGGER.warning("Controller step SQLite error: %s", exc)
    _notify_pump_after_ctrl(pctx, prev)


async def switch_program_change(
    pctx: PumpContext, db: Database, has_clients: bool
) -> None:
    """Switch active or parked worker when active program changes."""
    if pctx.ctrl.state == "dormant":
        return
    prog = await db.run(db.get_active_program)
    await pctx.ctrl.switch_to_planned(prog, crossfade=has_clients)
    if not has_clients:
        pctx.coord.reset_for_start(pctx.cfg.prewarm.cold_start_burst_ticks)


def ensure_bg_task(
    task: asyncio.Task[None] | None,
    coro_fn: Callable[[], Coroutine[object, object, None]],
) -> tuple[asyncio.Task[None], bool]:
    """Spawn a background asyncio task if None or already completed."""
    if task is None or task.done():
        return asyncio.create_task(coro_fn()), True
    return task, False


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


def build_upcoming(
    deps: EngineDeps,
    ctrl: PlaybackController,
    lock: asyncio.Lock,
    skip_slot_fn: Callable[[], Awaitable[None]],
    clear_preroll_fn: Callable[[], None],
) -> UpcomingService:
    """Assemble UpcomingService bound to engine runtime, lock, and hooks."""

    async def _preempt_radio(prog: ProgramDetail) -> None:
        await ctrl.switch_to_planned(prog, True)
        clear_preroll_fn()

    hooks = EngineHooks(
        active_fn=lambda: None if ctrl.prewarm_mode else ctrl.active,
        state_fn=lambda: "dormant" if ctrl.prewarm_mode else ctrl.state,
        skip_active_slot_fn=skip_slot_fn,
        preempt_radio_fn=_preempt_radio,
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
