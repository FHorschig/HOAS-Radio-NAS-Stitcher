from datetime import datetime

from app import engine_actions
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_resolve import PlanOutcome, PlaybackPlanner
from app.engine_state import ActivePlayback, PlaybackTrackers, TrackPlan
from app.engine_transitions import (
    EngineRuntime,
    is_overrunning_podcast,
    needs_schedule_switch,
    schedule_next_retry,
    should_retry_recovery,
)
from app.models import ProgramDetail, StreamState

__all__ = ["ClockPair", "ControllerDeps", "PlaybackController"]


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
        if active.worker.eof:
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
        if await self._schedule_due(program, active, now):
            self.runtime.failed_sources.clear()
            await self.switch_to_planned(program, crossfade=True)
        elif should_retry_recovery(active, self.runtime, mono):
            await self._retry_recovery(program, now, mono)

    async def _schedule_due(
        self, program: ProgramDetail, active: ActivePlayback, now: datetime
    ) -> bool:
        """Check whether active slot or Radio Content window requires switch."""
        rows = await self._deps.db.run(self._deps.db.list_sources)
        ctx = ({s.id: s for s in rows}, self.runtime.failed_sources)
        skipped = self.runtime.skipped_for(program.id)
        return needs_schedule_switch(active, program, now, skipped, ctx)

    async def _retry_recovery(
        self, program: ProgramDetail, now: datetime, mono: float
    ) -> None:
        """Probe primary source; only switch if it actually became playable."""
        out = await self._deps.planner.resolve_primary(
            program, now, self.runtime.skipped_for(program.id)
        )
        if out.plan is not None:
            self.runtime.failed_sources.clear()
            await self._apply_outcome(program, out, crossfade=True)
            return
        engine_actions.record_recovery_miss(
            self.runtime, program.id, out, mono, self._deps.cfg
        )

    async def _handle_eof(
        self, program: ProgramDetail, active: ActivePlayback
    ) -> None:
        """Advance track/episode on clean EOF or treat dirty EOF as failure."""
        if not active.worker.clean_eof:
            await self._handle_failure(program, active, "decode_failed")
            return
        self.runtime.nas_errors = 0
        await self._deps.history.on_playback_ended(active, clean_eof=True)
        await self._advance_after_eof(program, active)

    async def _advance_after_eof(
        self, program: ProgramDetail, active: ActivePlayback
    ) -> None:
        """Handle post-EOF transition for podcast slots or NAS file sources."""
        plan = active.plan
        if plan.source.type == "file":
            det = plan.details
            out = await self._deps.planner.resolve_source_by_id(
                program.id, plan.source.id, det.on_fallback, det.slot_match
            )
            await self._apply_outcome(program, out, crossfade=True)
            return
        engine_actions.mark_podcast_slot_done(self.runtime, program.id, active)
        await self.switch_to_planned(program, crossfade=True)

    async def _handle_failure(
        self, program: ProgramDetail, active: ActivePlayback, error_code: str
    ) -> None:
        """Record failure, apply 3-error NAS threshold, and switch/fallback."""
        engine_actions.record_worker_failure(self.runtime, active, error_code)
        if engine_actions.should_retry_nas(
            self.runtime, active, self._deps.cfg.retries.max_nas_errors
        ):
            det = active.plan.details
            out = await self._deps.planner.resolve_source_by_id(
                program.id,
                active.plan.source.id,
                det.on_fallback,
                det.slot_match,
            )
            await self._apply_outcome(program, out, crossfade=False)
            return
        self.runtime.failed_sources.add(active.plan.source.id)
        await self.switch_to_planned(program, crossfade=False)

    async def switch_to_planned(
        self, program: ProgramDetail, crossfade: bool
    ) -> None:
        """Resolve next TrackPlan via PlaybackPlanner and activate it."""
        out = await self._deps.planner.resolve_next(
            program,
            self._deps.clocks.now_fn(),
            self.runtime.skipped_for(program.id),
            self.runtime.failed_sources,
        )
        await self._apply_outcome(program, out, crossfade=crossfade)

    async def _apply_outcome(
        self, program: ProgramDetail, outcome: PlanOutcome, crossfade: bool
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
            await self._enter_silent_error(mono)
            return
        await self._start_plan(program, outcome.plan, crossfade=crossfade)
        if outcome.plan.details.on_fallback:
            schedule_next_retry(self.runtime, self.active, mono, self._deps.cfg)

    async def _enter_silent_error(self, mono: float) -> None:
        """Stop active playback, set error state, and arm 5 s silent retry."""
        await self.teardown(clean_eof=False)
        self.state = "error"
        self.runtime.failed_sources.clear()
        schedule_next_retry(self.runtime, None, mono, self._deps.cfg)

    async def _start_plan(
        self, program: ProgramDetail, plan: TrackPlan, crossfade: bool
    ) -> None:
        """Spawn InputWorker for plan and crossfade from previous worker."""
        old, self.active = self.active, None
        await engine_actions.retire_previous(
            old,
            self._deps.history,
            self._deps.mixer,
            program.crossfade_ms,
            crossfade,
        )
        worker = await engine_actions.spawn_worker(
            self._deps.subprocess_factory, plan, self._deps.clocks.mono_fn
        )
        tr = PlaybackTrackers(duration_sec=plan.details.duration_sec)
        self.active = ActivePlayback(
            program.id, plan, worker, self._deps.clocks.mono_fn(), tr
        )
        await self._deps.history.on_playback_started(self.active)

    async def teardown(self, clean_eof: bool) -> None:
        """Stop active worker and finalize its play history."""
        if self.active is None:
            return
        old, self.active = self.active, None
        await self._deps.history.on_playback_ended(old, clean_eof=clean_eof)
        await old.worker.stop()

    async def skip_slot(self) -> None:
        """Skip active slot and any overlapping lower-priority slots."""
        active = engine_actions.require_skippable_slot(self.active)
        await self._deps.history.on_slot_skipped(active)
        program = await self._deps.db.run(self._deps.db.get_active_program)
        now = self._deps.clocks.now_fn()
        engine_actions.mark_overlapping_skipped(
            self.runtime, program, active, now
        )
        out = await self._deps.planner.resolve_default_or_fallback(
            program, set(), now
        )
        await self._apply_outcome(program, out, crossfade=True)

    async def skip_song(self) -> None:
        """Skip currently playing local NAS song to next shuffled track."""
        active = engine_actions.require_skippable_song(self.active)
        program = await self._deps.db.run(self._deps.db.get_active_program)
        det = active.plan.details
        out = await self._deps.planner.resolve_source_by_id(
            program.id, active.plan.source.id, det.on_fallback, det.slot_match
        )
        await self._apply_outcome(program, out, crossfade=True)
