import asyncio
import logging
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime

from app.engine_encoder import OutputEncoder
from app.engine_mixer import PcmMixer
from app.engine_state import EngineConfig, EngineDeps, EngineOptions
from app.engine_status import (
    LiveStatusInput,
    active_podcast_key_for,
    fetch_live_status,
)
from app.engine_wiring import (
    build_controller,
    build_upcoming,
    ensure_bg_task,
    should_hold_startup_silence,
)
from app.models_api import StatusResponse
from app.models_cache import PodcastCacheKey
from app.proc_utils import cancel_task
from app.vote_bridge import TrackVote

__all__ = ["EngineDeps", "EngineOptions", "StreamEngine"]
LOGGER = logging.getLogger(__name__)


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
        self._ctrl = build_controller(deps, self._mixer, self._now)
        self._tasks = _EngineTasks()
        self.upcoming = build_upcoming(
            deps, self._ctrl, self._tasks.lock, self.skip_slot
        )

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

    async def prewarm(self) -> None:
        """Wake input worker and encoder ahead of Cast connection."""
        await self._on_listener_added()
        self._arm_idle_if_empty()

    def _arm_idle_if_empty(self) -> None:
        """Arm idle shutdown timer when no HTTP listener is attached."""
        if self._encoder.listener_count == 0 and self._tasks.idle is None:
            self._tasks.idle = asyncio.create_task(self._idle_shutdown())

    async def _acquire_client(self) -> asyncio.Queue[bytes]:
        """Register listener queue and start engine on 0 -> 1 transition."""
        queue = self._encoder.register_client()
        await self._on_listener_added()
        return queue

    def _release_client(self, queue: asyncio.Queue[bytes]) -> None:
        """Unregister listener queue and arm idle timer when at 0."""
        self._encoder.unregister_client(queue)
        self._arm_idle_if_empty()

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
            await self._run_ctrl_step()
            next_tick = await self._sleep_next_tick(next_tick)

    async def _run_ctrl_step(self) -> None:
        """Execute one controller step, logging transient SQLite errors."""
        try:
            async with self._tasks.lock:
                await self._ctrl.step()
        except sqlite3.Error as exc:
            LOGGER.warning("Controller step SQLite error: %s", exc)

    async def _pump_loop(self) -> None:
        """Master lock-free 100 ms PCM clock with >0.5 s drift clamp."""
        cfg = self._deps.options.config
        started_at = self._deps.options.mono_fn()
        next_tick = started_at
        while True:
            await self._write_pump_tick(started_at, cfg)
            next_tick = await self._sleep_next_tick(next_tick)

    async def _write_pump_tick(
        self, started_at: float, cfg: EngineConfig
    ) -> None:
        """Mix one PCM chunk or hold silence during cold-start grace."""
        worker = self._ctrl.active.worker if self._ctrl.active else None
        has_audio = (
            worker is not None and worker.has_pcm
        ) or self._mixer.crossfade is not None
        elapsed = self._deps.options.mono_fn() - started_at
        if should_hold_startup_silence(
            self._ctrl.state, has_audio, elapsed, cfg
        ):
            return
        self._encoder.set_preroll_enabled(has_audio)
        await self._encoder.write_pcm(self._mixer.next_tick(worker))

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
            self._encoder.clear_preroll()
            await self._ctrl.skip_slot()

    async def skip_song(self) -> None:
        """Skip currently playing local NAS song to next shuffled track."""
        async with self._tasks.lock:
            self._encoder.clear_preroll()
            await self._ctrl.skip_song()

    async def on_program_changed(self) -> None:
        """Immediately crossfade live stream when active program changes."""
        async with self._tasks.lock:
            self._encoder.clear_preroll()
            self._ctrl.runtime.reset_for_program_switch()
            self._ctrl.planner.picker.clear_all_slot_choices()
            if (
                self._encoder.listener_count == 0
                or self._ctrl.state == "dormant"
            ):
                return
            program = await self._deps.db.run(self._deps.db.get_active_program)
            await self._ctrl.switch_to_planned(program, crossfade=True)

    def now_iso(self) -> str:
        """Return current wall-clock timestamp in ISO-8601 format."""
        return self._now().isoformat()

    async def apply_vote(self, state: TrackVote) -> None:
        """Mutate live decks immediately after a global vote write."""
        async with self._tasks.lock:
            await self._ctrl.planner.vote_sync.on_vote_applied(
                state, self._now()
            )

    def active_podcast_key(self) -> PodcastCacheKey | None:
        """Return active podcast cache key while playing, else None."""
        return active_podcast_key_for(self._ctrl.active)

    async def get_status(self) -> StatusResponse:
        """Return complete live StatusResponse for GET /api/status."""
        snap = LiveStatusInput(
            self._ctrl.state,
            self._encoder.listener_count,
            self._ctrl.active,
            self._ctrl.runtime.feedback,
            self._now(),
        )
        return await fetch_live_status(self._deps, snap)
