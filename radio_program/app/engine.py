import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app import engine_mixer
from app.engine_controller import ClockPair, ControllerDeps, PlaybackController
from app.engine_encoder import OutputEncoder
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer, build_status_response, ensure_bg_task
from app.engine_resolve import PlaybackPlanner
from app.engine_state import EngineDeps, EngineOptions
from app.models_api import StatusResponse
from app.proc_utils import cancel_task
from app.upcoming import EngineHooks, UpcomingContext, UpcomingService

__all__ = ["EngineDeps", "EngineOptions", "StreamEngine"]


@dataclass
class _EngineTasks:
    """Background asyncio tasks owned by StreamEngine."""

    pump: asyncio.Task[None] | None = None
    ctrl: asyncio.Task[None] | None = None
    idle: asyncio.Task[None] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class StreamEngine:
    """Thin asyncio orchestrator for FFmpeg lifecycles, PCM pump, fan-out."""

    def __init__(self, deps: EngineDeps) -> None:
        """Initialize dormant engine without spawning any subprocesses."""
        self._deps = deps
        deps.resolver.metadata.attach_store(deps.db.metadata)
        self._encoder = OutputEncoder(deps.options.subprocess_factory)
        self._mixer = PcmMixer()
        self._ctrl = self._build_controller(deps)
        self._tasks = _EngineTasks()
        self.upcoming = self._build_upcoming(deps)

    def _build_controller(self, deps: EngineDeps) -> PlaybackController:
        """Assemble PlaybackController and its collaborators."""
        opts = deps.options
        planner = PlaybackPlanner(deps.db, deps.resolver, opts.rng)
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
            self._mixer,
            opts.subprocess_factory,
            opts.config,
            ClockPair(self._now, opts.mono_fn),
        )
        return PlaybackController(ctrl_deps)

    def _build_upcoming(self, deps: EngineDeps) -> UpcomingService:
        """Assemble UpcomingService bound to engine runtime, lock, and hooks."""
        hooks = EngineHooks(
            active_fn=lambda: self._ctrl.active,
            state_fn=lambda: self._ctrl.state,
            skip_active_slot_fn=self.skip_slot,
            overrun_cap_sec=deps.options.config.retries.overrun_cap_sec,
        )
        ctx = UpcomingContext(
            db=deps.db,
            resolver=deps.resolver,
            planner=self._ctrl.planner,
            runtime=self._ctrl.runtime,
            lock=self._tasks.lock,
            clocks=self._ctrl.clocks,
            hooks=hooks,
        )
        return UpcomingService(ctx)

    def _now(self) -> datetime:
        """Return current timezone-aware local datetime."""
        if self._deps.options.now_fn is not None:
            return self._deps.options.now_fn()
        return datetime.now(self._deps.local_tz)

    async def subscribe(self) -> AsyncIterator[bytes]:
        """Yield continuous MP3 bytes managing 0<->1 listener lifecycle."""
        queue = await self._acquire_client()
        try:
            while True:
                yield await queue.get()
        finally:
            self._release_client(queue)

    async def _acquire_client(self) -> asyncio.Queue[bytes]:
        """Register listener queue and start engine on 0 -> 1 transition."""
        queue = self._encoder.register_client()
        await self._on_listener_added()
        return queue

    def _release_client(self, queue: asyncio.Queue[bytes]) -> None:
        """Unregister listener queue and arm idle timer when at 0."""
        self._encoder.unregister_client(queue)
        if self._encoder.listener_count == 0 and self._tasks.idle is None:
            self._tasks.idle = asyncio.create_task(self._idle_shutdown())

    async def _on_listener_added(self) -> None:
        """Cancel idle shutdown and start the PCM pump on 0 -> 1 listeners."""
        if self._tasks.idle is not None:
            self._tasks.idle.cancel()
            self._tasks.idle = None
        async with self._tasks.lock:
            await self._ensure_pump_started()

    async def _ensure_pump_started(self) -> None:
        """Start MP3 encoder, controller loop, and lock-free PCM pump."""
        await self._encoder.ensure_started()
        self._tasks.ctrl, c_new = ensure_bg_task(
            self._tasks.ctrl, self._ctrl_loop
        )
        self._tasks.pump, p_new = ensure_bg_task(
            self._tasks.pump, self._pump_loop
        )
        if c_new or p_new:
            self._ctrl.state = "starting"

    async def _idle_shutdown(self) -> None:
        """Wait idle_shutdown_sec and stop all FFmpeg processes if still 0."""
        try:
            await asyncio.sleep(self._deps.options.config.idle_shutdown_sec)
        except asyncio.CancelledError:
            return
        self._tasks.idle = None
        if self._encoder.listener_count == 0:
            await self._stop_streaming(require_idle=True)

    async def _stop_streaming(self, require_idle: bool = False) -> None:
        """Stop ctrl/pump loops, active worker, mixer, and MP3 encoder."""
        ctrl, self._tasks.ctrl = self._tasks.ctrl, None
        pump, self._tasks.pump = self._tasks.pump, None
        await cancel_task(ctrl)
        await cancel_task(pump)
        async with self._tasks.lock:
            if require_idle and self._encoder.listener_count:
                return
            await self._teardown_locked()

    async def _teardown_locked(self) -> None:
        """Stop controller, mixer, and encoder under engine lock."""
        await self._ctrl.teardown(clean_eof=False)
        await self._mixer.clear()
        await self._encoder.stop()
        self._ctrl.state = "dormant"

    async def shutdown(self) -> None:
        """Cleanly shut down idle timer, workers, encoder, and flush history."""
        idle, self._tasks.idle = self._tasks.idle, None
        await cancel_task(idle)
        await self._stop_streaming()

    async def _ctrl_loop(self) -> None:
        """Periodically evaluate playback health, history, and schedule."""
        next_tick = self._deps.options.mono_fn()
        while True:
            async with self._tasks.lock:
                await self._ctrl.step()
            next_tick = await self._sleep_next_tick(next_tick)

    async def _pump_loop(self) -> None:
        """Master lock-free 100 ms PCM clock with >0.5 s drift clamp."""
        next_tick = self._deps.options.mono_fn()
        while True:
            worker = self._ctrl.active.worker if self._ctrl.active else None
            await self._encoder.write_pcm(self._mixer.next_tick(worker))
            next_tick = await self._sleep_next_tick(next_tick)

    async def _sleep_next_tick(self, next_tick: float) -> float:
        """Advance monotonic clock by tick_sec, clamping drift > 0.5 s."""
        cfg = self._deps.options.config
        next_tick += cfg.tick_sec
        now = self._deps.options.mono_fn()
        if now - next_tick > cfg.drift_clamp_sec:
            return now
        delay = next_tick - now
        if delay > 0:
            await asyncio.sleep(delay)
        return next_tick

    async def skip_slot(self) -> None:
        """Skip active slot and any overlapping lower-priority slots."""
        async with self._tasks.lock:
            await self._ctrl.skip_slot()

    async def skip_song(self) -> None:
        """Skip currently playing local NAS song to next shuffled track."""
        async with self._tasks.lock:
            await self._ctrl.skip_song()

    async def on_program_changed(self) -> None:
        """Immediately crossfade live stream when active program changes."""
        async with self._tasks.lock:
            self._ctrl.runtime.reset_for_program_switch()
            self._ctrl.planner.picker.clear_all_slot_choices()
            if (
                self._encoder.listener_count == 0
                or self._ctrl.state == "dormant"
            ):
                return
            program = await self._deps.db.run(self._deps.db.get_active_program)
            await self._ctrl.switch_to_planned(program, crossfade=True)

    async def get_status(self) -> StatusResponse:
        """Return complete live StatusResponse for GET /api/status."""
        program = await self._deps.db.run(self._deps.db.get_active_program)
        language = await self._deps.db.run(self._deps.db.get_language)
        vote = await self._current_vote(program.id)
        meta = engine_mixer.ServerMeta(
            self._now(),
            self._deps.timezone_name,
            self._deps.stream_url,
            language,
        )
        ctx = engine_mixer.StatusContext(
            self._ctrl.state,
            self._encoder.listener_count,
            program,
            meta,
            self._ctrl.active,
            vote,
            self._ctrl.runtime.feedback,
        )
        return build_status_response(ctx)

    async def _current_vote(self, program_id: str) -> Literal[-1, 0, 1]:
        """Fetch persisted song vote for currently playing NAS file."""
        active = self._ctrl.active
        if active is None or active.plan.details.file_path is None:
            return 0
        return await self._deps.db.run(
            self._deps.db.history.get_vote,
            program_id,
            active.plan.details.file_path,
        )
