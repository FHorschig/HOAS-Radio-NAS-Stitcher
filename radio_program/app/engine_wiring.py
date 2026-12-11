import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime

from app.engine_controller import ClockPair, ControllerDeps, PlaybackController
from app.engine_encoder import OutputEncoder
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_proc import InputWorker
from app.engine_resolve import PlaybackPlanner
from app.engine_state import EngineConfig, EngineDeps
from app.models import ProgramDetail, StreamState
from app.upcoming import EngineHooks, UpcomingContext, UpcomingService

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
    has_pcm = worker is not None and worker.has_pcm
    in_fade = mixer.crossfade is not None
    if should_hold_startup_silence(
        ctrl.state, has_pcm or in_fade, elapsed, cfg
    ):
        return True, None
    sync_encoder_preroll(ctrl.state, has_pcm and not in_fade, encoder)
    return False, worker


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
        active_fn=lambda: ctrl.active,
        state_fn=lambda: ctrl.state,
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
