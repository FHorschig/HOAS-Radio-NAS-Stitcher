import logging
import sqlite3

from app import engine_actions, engine_switch
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_resolve import PlanOutcome, PlaybackPlanner
from app.engine_state import ActivePlayback, TrackPlan, TransitionMode
from app.engine_transitions import (
    EngineRuntime,
    is_overrunning_podcast,
    schedule_next_retry,
    should_retry_recovery,
)
from app.models import ProgramDetail, StreamState

__all__ = ["ClockPair", "ControllerDeps", "PlaybackController"]
LOGGER = logging.getLogger(__name__)


class PlaybackController:
    """Manages active InputWorker lifecycle, transitions, skips, fallback."""

    def __init__(self, deps: ControllerDeps) -> None:
        """Initialize dormant PlaybackController."""
        self._deps = deps
        self.runtime = EngineRuntime()
        self.active: ActivePlayback | None = None
        self.state: StreamState = "dormant"

    @property
    def planner(self) -> PlaybackPlanner:
        """Return PlaybackPlanner owned by this controller."""
        return self._deps.planner

    @property
    def clocks(self) -> ClockPair:
        """Return wall and monotonic clock pair."""
        return self._deps.clocks

    async def step(self) -> None:
        """Run one playback state evaluation tick."""
        mono = self._deps.clocks.mono_fn()
        self.runtime.expire_note(mono)
        program = await self._deps.db.run(self._deps.db.get_active_program)
        if self.active is None:
            if should_retry_recovery(None, self.runtime, mono):
                await self.switch_to_planned(program, crossfade=False)
            return
        await self._evaluate_running(program, self.active, mono)

    async def _evaluate_running(
        self, program: ProgramDetail, active: ActivePlayback, mono: float
    ) -> None:
        """Check PCM arrival, history ticks, worker health, and schedule."""
        if active.worker.has_pcm and self.state != "playing":
            self.state = "playing"
            if not active.plan.details.on_fallback:
                self.runtime.clear_error()
        await self._deps.history.on_tick(active)
        if not await self._check_worker_health(program, active):
            await self._check_schedule(program, active, mono)

    async def _check_worker_health(
        self, program: ProgramDetail, active: ActivePlayback
    ) -> bool:
        """Handle stall watchdog or EOF; return True if handled."""
        if active.worker.is_stalled(self._deps.cfg.watchdog_sec):
            await self._handle_failure(program, active, "stream_stalled")
            return True
        if await engine_switch.is_eof_ready(self._deps, active):
            await self._handle_eof(program, active)
            return True
        return False

    async def _check_schedule(
        self, program: ProgramDetail, active: ActivePlayback, mono: float
    ) -> None:
        """Switch tracks if schedule window changed or fallback retry is due."""
        now = self._deps.clocks.now_fn()
        if is_overrunning_podcast(
            active, now, mono, self._deps.cfg.retries.overrun_cap_sec
        ):
            return
        if await engine_switch.check_schedule_due(
            self._deps, self.runtime, program, active
        ):
            self.runtime.failed_sources.clear()
            await self.switch_to_planned(program, crossfade=True)
        elif should_retry_recovery(active, self.runtime, mono):
            await self._retry_recovery(program, mono)

    async def _retry_recovery(
        self, program: ProgramDetail, mono: float
    ) -> None:
        """Probe primary source; only switch if it actually became playable."""
        out = await engine_switch.probe_recovery(
            self._deps, self.runtime, program, mono
        )
        if out is not None:
            await self._apply_outcome(program, out, TransitionMode(True))

    async def _handle_eof(
        self, program: ProgramDetail, active: ActivePlayback
    ) -> None:
        """Advance track/episode on clean EOF or treat dirty EOF as failure."""
        if not active.worker.clean_eof:
            await self._handle_failure(program, active, "decode_failed")
            return
        self.runtime.nas_errors = 0
        await self._deps.history.on_playback_ended(active, clean_eof=True)
        out, mode = await engine_switch.resolve_eof_next(
            self._deps, self.runtime, program, active
        )
        await self._apply_outcome(program, out, mode)

    async def _handle_failure(
        self, program: ProgramDetail, active: ActivePlayback, error_code: str
    ) -> None:
        """Record failure, apply 3-error NAS threshold, and switch/fallback."""
        out = await engine_switch.resolve_failure_next(
            self._deps, self.runtime, program, active, error_code
        )
        await self._apply_outcome(program, out, TransitionMode(False))

    async def switch_to_planned(
        self,
        program: ProgramDetail,
        crossfade: bool,
        preserve_eof_tail: bool = False,
    ) -> None:
        """Resolve next TrackPlan via PlaybackPlanner and activate it."""
        out = await self._deps.planner.resolve_next(
            program,
            self._deps.clocks.now_fn(),
            self.runtime.skipped_for(program.id),
            self.runtime.failed_sources,
        )
        mode = TransitionMode(crossfade, preserve_eof_tail)
        await self._apply_outcome(program, out, mode)

    async def _apply_outcome(
        self, program: ProgramDetail, outcome: PlanOutcome, mode: TransitionMode
    ) -> None:
        """Apply PlanOutcome: mark completed slot, set notes/errors, start."""
        mono = self._deps.clocks.mono_fn()
        engine_actions.record_outcome_meta(
            self.runtime,
            program.id,
            outcome,
            mono,
            self._deps.cfg.retries.status_note_ttl_sec,
        )
        if outcome.plan is None:
            await self._enter_silent_error(mono, mode.preserve_eof_tail)
            return
        await self._start_plan(program, outcome.plan, mode)
        if outcome.plan.details.on_fallback:
            schedule_next_retry(self.runtime, self.active, mono, self._deps.cfg)

    def _detach_eof_tail(self, preserve_eof_tail: bool) -> bool:
        """Hand undrained clean-EOF worker to mixer before silent error."""
        if (
            not preserve_eof_tail
            or self.active is None
            or self.active.worker.is_drained
        ):
            return False
        old, self.active = self.active, None
        self._deps.mixer.begin_crossfade(old.worker, 0, preserve_eof_tail=True)
        return True

    async def _enter_silent_error(
        self, mono: float, preserve_eof_tail: bool = False
    ) -> None:
        """Drain clean-EOF tail if present, set error state, arm retry."""
        if (
            not self._detach_eof_tail(preserve_eof_tail)
            and self.active is not None
        ):
            await self.teardown(clean_eof=False)
        self.state = "error"
        self.runtime.failed_sources.clear()
        schedule_next_retry(self.runtime, None, mono, self._deps.cfg)

    async def _start_plan(
        self, program: ProgramDetail, plan: TrackPlan, mode: TransitionMode
    ) -> None:
        """Spawn InputWorker for plan and activate it without leaking."""
        fade_ms, new_active = await engine_switch.prepare_transition(
            self._deps, self.active, program.id, plan
        )
        try:
            await self._activate_new_worker(new_active, fade_ms, mode)
        except BaseException:
            if self.active is not new_active:
                await new_active.worker.stop()
            raise

    async def _activate_new_worker(
        self, new_active: ActivePlayback, fade_ms: int, mode: TransitionMode
    ) -> None:
        """Swap active worker, hand off old worker, and record history."""
        old, self.active = self.active, new_active
        engine_switch.handoff_worker(old, self._deps.mixer, fade_ms, mode)
        await engine_switch.record_transition_history(
            self._deps.history, old, new_active
        )

    async def _stop_old_playback(
        self, old: ActivePlayback, clean_eof: bool
    ) -> None:
        """Finalize play history and always stop the old worker."""
        try:
            await self._deps.history.on_playback_ended(old, clean_eof=clean_eof)
        except sqlite3.Error as exc:
            LOGGER.warning("Playback end history error: %s", exc)
        finally:
            await old.worker.stop()

    async def teardown(self, clean_eof: bool) -> None:
        """Stop active worker and finalize its play history."""
        if not clean_eof:
            await self._deps.mixer.clear()
        if self.active is None:
            return
        old, self.active = self.active, None
        await self._stop_old_playback(old, clean_eof)

    async def skip_slot(self) -> None:
        """Skip active slot and any overlapping lower-priority slots."""
        prog, out = await engine_actions.prepare_slot_skip(
            self._deps, self.runtime, self.active
        )
        await self._apply_outcome(prog, out, TransitionMode(True))

    async def skip_song(self) -> None:
        """Skip currently playing local NAS song to next shuffled track."""
        prog, out = await engine_actions.prepare_song_skip(
            self._deps, self.active
        )
        await self._apply_outcome(prog, out, TransitionMode(True))
