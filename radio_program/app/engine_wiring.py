import asyncio
import logging
import sqlite3
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field

from app.engine_controller import PlaybackController
from app.engine_encoder import OutputEncoder
from app.engine_mixer import PcmMixer
from app.engine_prewarm import (
    PumpContext,
    is_prewarm_parked,
    is_prewarm_satisfied,
    pump_and_burst,
    sync_steady_state,
)
from app.engine_proc import InputWorker
from app.engine_state import EngineConfig
from app.models import StreamState

LOGGER = logging.getLogger(__name__)
STARTUP_GRACE_RATIO = 0.25


@dataclass
class EngineTasks:
    """Background asyncio tasks and shared lock owned by StreamEngine."""

    pump: asyncio.Task[None] | None = None
    ctrl: asyncio.Task[None] | None = None
    idle: asyncio.Task[None] | None = None
    lifecycle_gen: int = 0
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


def _preroll_allowed(
    ctrl: PlaybackController, ready: bool, in_fade: bool
) -> bool:
    """Disable pre-roll capture while parked on a podcast track."""
    if ctrl.prewarm_mode and ctrl.active is not None:
        if ctrl.active.plan.source.type == "podcast":
            return False
    return ready or in_fade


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
    sync_encoder_preroll(
        ctrl.state, _preroll_allowed(ctrl, ready, in_fade), encoder
    )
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


def should_wait_early(pctx: PumpContext) -> bool:
    """Return True only when early wakeups are needed for startup/prewarm."""
    ctrl, coord = pctx.ctrl, pctx.coord
    if ctrl.state == "starting" or coord.burst_remaining > 0:
        return True
    return is_prewarm_parked(
        ctrl.prewarm_mode, ctrl.active, coord.burst_remaining
    )


async def _wait_early_tick(
    pctx: PumpContext,
    mono_fn: Callable[[], float],
    delay: float,
    nxt: float,
) -> float:
    """Await coordinator wake/readiness up to delay, resetting base if woken."""
    worker = pctx.ctrl.active.worker if pctx.ctrl.active else None
    woke = await pctx.coord.wait_wake_or_tick(delay, worker)
    return mono_fn() if woke else nxt


async def sleep_next_tick(
    pctx: PumpContext,
    mono_fn: Callable[[], float],
    next_tick: float,
    wait_ctrl: bool = False,
) -> float:
    """Sleep remaining tick delay or wake early during startup/prewarm."""
    nxt, delay = compute_tick_step(next_tick, mono_fn(), pctx.cfg)
    if delay <= 0.0:
        return nxt
    if wait_ctrl and should_wait_early(pctx):
        return await _wait_early_tick(pctx, mono_fn, delay, nxt)
    await asyncio.sleep(delay)
    return nxt


def _clear_live_manual_preroll(pctx: PumpContext, had_prev: bool) -> None:
    """Clear stale radio preroll when live tick switches to manual item."""
    plan = getattr(pctx.ctrl.active, "plan", None)
    if had_prev and plan is not None and plan.details.is_manual:
        pctx.encoder.clear_preroll()


def _handle_worker_changed(pctx: PumpContext, had_prev: bool) -> None:
    """Reset burst/preroll on prewarm swap or wake pump when starting."""
    if pctx.ctrl.prewarm_mode and had_prev:
        pctx.encoder.clear_preroll()
        pctx.coord.reset_for_start(pctx.cfg.prewarm.cold_start_burst_ticks)
        return
    _clear_live_manual_preroll(pctx, had_prev)
    if should_wait_early(pctx):
        pctx.coord.wake()


def _notify_pump_after_ctrl(
    pctx: PumpContext, prev: object, prev_state: StreamState
) -> None:
    """Handle worker swap and error transitions after a controller step."""
    if pctx.ctrl.active is not prev:
        _handle_worker_changed(pctx, prev is not None)
    if pctx.ctrl.state == "error" and prev_state != "error":
        pctx.coord.mark_ready()
        if should_wait_early(pctx):
            pctx.coord.wake()


async def run_ctrl_step(pctx: PumpContext, lock: asyncio.Lock) -> None:
    """Execute one controller step, logging transient SQLite errors."""
    prev, prev_state = pctx.ctrl.active, pctx.ctrl.state
    try:
        async with lock:
            await pctx.ctrl.step()
    except sqlite3.Error as exc:
        LOGGER.warning("Controller step SQLite error: %s", exc)
    _notify_pump_after_ctrl(pctx, prev, prev_state)


def ensure_bg_task(
    task: asyncio.Task[None] | None,
    coro_fn: Callable[[], Coroutine[object, object, None]],
) -> tuple[asyncio.Task[None], bool]:
    """Spawn a background asyncio task if None or already completed."""
    if task is None or task.done():
        return asyncio.create_task(coro_fn()), True
    return task, False
