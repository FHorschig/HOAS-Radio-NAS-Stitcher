import asyncio
from collections.abc import AsyncIterator
from datetime import datetime

from app import engine_lifecycle as elc
from app.engine_encoder import OutputEncoder
from app.engine_mixer import PcmMixer
from app.engine_prewarm import PumpContext, PumpCoordinator
from app.engine_state import EngineDeps, EngineOptions
from app.engine_status import (
    LiveStatusInput,
    active_podcast_key_for,
    fetch_live_status,
)
from app.engine_wiring import (
    EngineTasks,
    ensure_bg_task,
    run_ctrl_step,
    run_pump_tick,
    should_wait_early,
    sleep_next_tick,
)
from app.models_api import StatusResponse
from app.models_cache import PodcastCacheKey
from app.proc_utils import cancel_task
from app.vote_bridge import TrackVote

__all__ = ["EngineDeps", "EngineOptions", "StreamEngine"]


class StreamEngine:
    """Thin asyncio orchestrator for FFmpeg lifecycles, PCM pump, fan-out."""

    def __init__(self, deps: EngineDeps) -> None:
        """Initialize dormant engine without spawning any subprocesses."""
        self._deps = deps
        self._encoder = OutputEncoder(deps.options.subprocess_factory)
        self._mixer = PcmMixer()
        self._ctrl = elc.build_controller(deps, self._mixer, self._now)
        self._tasks = EngineTasks()
        self._pctx = PumpContext(
            self._ctrl,
            self._mixer,
            self._encoder,
            PumpCoordinator(),
            deps.options.config,
        )
        self.upcoming = elc.build_upcoming(
            deps,
            self._ctrl,
            self._tasks.lock,
            self.skip_slot,
            self._encoder.clear_preroll,
        )

    def _now(self) -> datetime:
        """Return current timezone-aware local datetime."""
        if self._deps.options.now_fn is not None:
            return self._deps.options.now_fn()
        return datetime.now(self._deps.local_tz)

    @property
    def cast_prewarm_wait_sec(self) -> float:
        """Return bounded wait budget for Cast pre-warm buffer readiness."""
        return self._deps.options.config.prewarm.ready_wait_sec

    async def subscribe(self) -> AsyncIterator[bytes]:
        """Yield continuous MP3 bytes managing 0<->1 listener lifecycle."""
        queue = await self._acquire_client()
        try:
            while True:
                yield await queue.get()
        finally:
            self._release_client(queue)

    async def prewarm(self, wait_ready_sec: float = 0.0) -> None:
        """Wake input worker and encoder ahead of Cast or UI playback."""
        async with self._tasks.lock:
            await self._prewarm_locked()
        if wait_ready_sec > 0.0:
            await self._pctx.coord.wait_ready(wait_ready_sec)

    async def _prewarm_locked(self) -> None:
        """Enter parked prewarm under lock and arm idle shutdown timer."""
        if self._encoder.listener_count > 0:
            return
        elc.cancel_idle_locked(self._tasks)
        try:
            await self._enter_streaming_locked(prewarm=True)
        finally:
            elc.arm_idle_locked(self._tasks, self._encoder, self._idle_shutdown)

    async def _acquire_client(self) -> asyncio.Queue[bytes]:
        """Promote parked prewarm, register listener queue, start engine."""
        async with self._tasks.lock:
            elc.cancel_idle_locked(self._tasks)
            queue = await self._start_and_register_locked()
        if should_wait_early(self._pctx):
            self._pctx.coord.wake()
        return queue

    async def _start_and_register_locked(self) -> asyncio.Queue[bytes]:
        """Enter live streaming under lock, arming idle timer on failure."""
        try:
            await self._enter_streaming_locked(prewarm=False)
        except BaseException:
            elc.arm_idle_locked(self._tasks, self._encoder, self._idle_shutdown)
            raise
        elc.cancel_idle_locked(self._tasks)
        return self._encoder.register_client()

    def _release_client(self, queue: asyncio.Queue[bytes]) -> None:
        """Unregister listener queue and arm idle timer when at 0."""
        self._encoder.unregister_client(queue)
        elc.arm_idle_locked(self._tasks, self._encoder, self._idle_shutdown)

    async def _enter_streaming_locked(self, prewarm: bool) -> None:
        """Enter parked prewarm or promote parked engine to live playback."""
        if prewarm and self._encoder.listener_count > 0:
            return
        self._tasks.lifecycle_gen += 1
        if prewarm:
            await elc.prepare_prewarm_entry_locked(self._pctx)
        elif self._ctrl.prewarm_mode:
            await elc.promote_prewarm_locked(self._pctx)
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
            self._pctx.coord.reset_for_start(
                self._deps.options.config.prewarm.cold_start_burst_ticks
            )

    async def _idle_shutdown(self) -> None:
        """Wait idle_shutdown_sec and stop all FFmpeg processes if still 0."""
        await elc.idle_shutdown(self._pctx, self._tasks)

    async def shutdown(self) -> None:
        """Cleanly shut down idle timer, workers, encoder, and flush history."""
        async with self._tasks.lock:
            self._tasks.lifecycle_gen += 1
            idle, self._tasks.idle = self._tasks.idle, None
        await cancel_task(idle)
        await elc.stop_streaming(self._pctx, self._tasks, require_idle=False)

    async def _ctrl_loop(self) -> None:
        """Periodically evaluate playback health, history, and schedule."""
        mono = self._deps.options.mono_fn
        next_tick = mono()
        while True:
            await run_ctrl_step(self._pctx, self._tasks.lock)
            next_tick = await sleep_next_tick(self._pctx, mono, next_tick)

    async def _pump_loop(self) -> None:
        """Master 100 ms PCM clock with event wakeup and cold-start burst."""
        mono = self._deps.options.mono_fn
        started_at = next_tick = mono()
        while True:
            if await run_pump_tick(self._pctx, mono() - started_at):
                next_tick = mono()
            next_tick = await sleep_next_tick(
                self._pctx, mono, next_tick, wait_ctrl=True
            )

    async def skip_slot(self) -> None:
        """Skip active slot and any overlapping lower-priority slots."""
        async with self._tasks.lock:
            await self._ctrl.skip_slot()
            self._encoder.clear_preroll()

    async def skip_song(self) -> None:
        """Skip currently playing local NAS song to next shuffled track."""
        async with self._tasks.lock:
            await self._ctrl.skip_song()
            self._encoder.clear_preroll()

    async def on_program_changed(self) -> None:
        """Immediately crossfade or switch prewarmed stream on program swap."""
        async with self._tasks.lock:
            self._ctrl.runtime.reset_for_program_switch()
            self._ctrl.planner.picker.clear_all_slot_choices()
            await elc.switch_program_change(
                self._pctx,
                self._deps.db,
                bool(self._encoder.listener_count),
            )
            self._encoder.clear_preroll()

    async def forget_program(self, program_id: str) -> None:
        """Drop manual queue and skipped slots for a deleted program."""
        async with self._tasks.lock:
            self._ctrl.runtime.forget_program(program_id)

    def now_iso(self) -> str:
        """Return current wall-clock timestamp in ISO-8601 format."""
        return self._now().isoformat()

    async def apply_vote(
        self, state: TrackVote, gen: int | None = None
    ) -> None:
        """Mutate live decks immediately after a global vote write."""
        async with self._tasks.lock:
            vs = self._ctrl.planner.vote_sync
            await vs.on_vote_applied(state, self._now(), gen)
            self._ctrl.runtime.bump_deck_gen()

    async def apply_votes_bulk(
        self, states: list[TrackVote], gen: int | None = None
    ) -> None:
        """Mutate live decks immediately after a bulk folder rating write."""
        async with self._tasks.lock:
            vs = self._ctrl.planner.vote_sync
            await vs.on_votes_bulk_applied(states, self._now(), gen)
            self._ctrl.runtime.bump_deck_gen()

    def active_podcast_key(self) -> PodcastCacheKey | None:
        """Return active podcast cache key while playing, else None."""
        return active_podcast_key_for(self._ctrl.active)

    async def get_status(self) -> StatusResponse:
        """Return complete live StatusResponse for GET /api/status."""
        active = None if self._ctrl.prewarm_mode else self._ctrl.active
        snap = LiveStatusInput(
            self._ctrl.state,
            self._encoder.listener_count,
            active,
            self._ctrl.runtime.feedback,
            self._now(),
        )
        return await fetch_live_status(self._deps, snap)
