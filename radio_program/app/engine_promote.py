import logging
import sqlite3
from typing import TYPE_CHECKING

from app import engine_switch
from app.engine_actions import ControllerDeps, record_recovery_miss
from app.engine_prewarm import PumpContext
from app.engine_resolve import PlanOutcome
from app.engine_schedule import should_preempt_radio_for_manual
from app.engine_state import ActivePlayback
from app.engine_transitions import EngineRuntime, schedule_next_retry
from app.manual_queue import peek_manual_outcome, pop_manual_outcome
from app.models import ProgramDetail

if TYPE_CHECKING:
    from app.engine_controller import PlaybackController

LOGGER = logging.getLogger(__name__)


def _is_file_deck_stale(
    ctrl: "PlaybackController", active: ActivePlayback
) -> bool:
    """Return True if a parked NAS track predates a queue or vote change."""
    return (
        active.plan.source.type == "file"
        and not active.plan.details.is_manual
        and ctrl.runtime.deck_gen != ctrl.runtime.parked_deck_gen
    )


def _is_manual_mismatch(
    ctrl: "PlaybackController", active: ActivePlayback, prog_id: str
) -> bool | None:
    """Return bool if manual queue decides staleness, else None."""
    queue = ctrl.runtime.manual_queue_for(prog_id)
    if active.plan.details.is_manual:
        return not queue or queue[0].id != active.plan.manual_entry_id
    return True if queue else None


async def _is_parked_stale(
    ctrl: "PlaybackController",
    active: ActivePlayback,
    deps: ControllerDeps,
    prog: ProgramDetail,
) -> bool:
    """Return True if a parked prewarm track is invalid for current state."""
    if active.program_id != prog.id or _is_file_deck_stale(ctrl, active):
        return True
    manual_stale = _is_manual_mismatch(ctrl, active, prog.id)
    if manual_stale is not None:
        return manual_stale
    return await engine_switch.check_schedule_due(
        deps, ctrl.runtime, prog, active, deps.clocks.now_fn()
    )


def _reset_active_clocks(active: ActivePlayback, mono: float) -> bool:
    """Reset start/watchdog clocks and return True if audio is ready."""
    active.started_mono = mono
    active.worker.status.last_pcm_at = mono
    return active.worker.ready_for_tick()


async def _safe_start_history(
    deps: ControllerDeps, active: ActivePlayback
) -> None:
    """Start history tracking without failing listener promotion on SQLite."""
    try:
        await deps.history.on_playback_started(active)
    except sqlite3.Error as exc:
        LOGGER.warning("Promote start history SQLite error: %s", exc)


async def _finish_promoted_active(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
    active: ActivePlayback,
    prog: ProgramDetail,
) -> None:
    """Consume promoted manual item, unfreeze clocks, and start history."""
    if active.plan.details.is_manual:
        ctrl.runtime.manual_queue_for(prog.id).pop(0)
    if _reset_active_clocks(active, deps.clocks.mono_fn()):
        ctrl.state = "playing"
        if not active.plan.details.on_fallback:
            ctrl.runtime.clear_error()
    await _safe_start_history(deps, active)


async def _promote_active(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
    active: ActivePlayback,
) -> bool:
    """Verify parked track or switch cleanly to updated schedule item."""
    prog = await deps.db.run(deps.db.get_active_program)
    stale = await _is_parked_stale(ctrl, active, deps, prog)
    ctrl.prewarm_mode = False
    if stale:
        await ctrl.switch_to_planned(prog, crossfade=False)
        return True
    await _finish_promoted_active(ctrl, deps, active, prog)
    return False


async def _abort_promote_on_db_err(
    ctrl: "PlaybackController", exc: sqlite3.Error
) -> bool:
    """Tear down unverified parked track on SQLite error without failing."""
    LOGGER.warning("Prewarm promote SQLite error: %s", exc)
    ctrl.prewarm_mode = True
    await ctrl.teardown(clean_eof=False)
    ctrl.prewarm_mode = False
    ctrl.state = "starting"
    ctrl.runtime.next_retry_mono = 0.0
    return True


async def promote_controller_from_prewarm(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
) -> bool:
    """Exit prewarm mode, verify or replace parked track, start history."""
    if ctrl.active is None:
        ctrl.prewarm_mode = False
        ctrl.runtime.next_retry_mono = 0.0
        return False
    try:
        return await _promote_active(ctrl, deps, ctrl.active)
    except sqlite3.Error as exc:
        return await _abort_promote_on_db_err(ctrl, exc)


async def sync_live_state_and_history(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
    active: ActivePlayback,
) -> None:
    """Update playing state and history when real listeners exist."""
    if ctrl.prewarm_mode:
        return
    if active.worker.ready_for_tick() and ctrl.state != "playing":
        ctrl.state = "playing"
        if not active.plan.details.on_fallback:
            ctrl.runtime.clear_error()
    await deps.history.on_tick(active)


async def record_stop_history(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
    old: ActivePlayback,
    clean_eof: bool,
) -> None:
    """Persist playback end history when live listeners were attached."""
    if not ctrl.prewarm_mode:
        await deps.history.on_playback_ended(old, clean_eof=clean_eof)


async def preempt_live_radio_if_queued(
    ctrl: "PlaybackController",
    program: ProgramDetail,
    active: ActivePlayback,
) -> bool:
    """Preempt live radio immediately when manual queue is non-empty."""
    has_manual = bool(ctrl.runtime.manual_queue_for(program.id))
    if not should_preempt_radio_for_manual(
        active, has_manual, ctrl.prewarm_mode
    ):
        return False
    await ctrl.switch_to_planned(program, crossfade=True)
    return True


async def _manual_or_recovered(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program_id: str,
    recovered: PlanOutcome,
) -> PlanOutcome:
    """Return next playable manual item ahead of recovered primary."""
    if not runtime.manual_queue_for(program_id):
        return recovered
    getter = peek_manual_outcome if runtime.prewarm_mode else pop_manual_outcome
    manual = await getter(deps.db, deps.planner.resolver, runtime, program_id)
    return manual if manual is not None else recovered


async def probe_recovery(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    mono: float,
) -> PlanOutcome | None:
    """Probe primary source; yield to manual queue if primary recovered."""
    out = await deps.planner.resolve_primary(
        program,
        deps.clocks.now_fn(),
        runtime.skipped_for(program.id),
        runtime.consumed_map_for(program.id),
    )
    if out.plan is not None:
        runtime.failed_sources.clear()
        return await _manual_or_recovered(deps, runtime, program.id, out)
    record_recovery_miss(runtime, program.id, out, mono, deps.cfg)
    return None


def _detach_eof_tail(
    ctrl: "PlaybackController", deps: ControllerDeps, preserve: bool
) -> bool:
    """Hand undrained clean-EOF worker to mixer before silent error."""
    if not preserve or ctrl.active is None or ctrl.active.worker.is_drained:
        return False
    old, ctrl.active = ctrl.active, None
    deps.mixer.begin_crossfade(old.worker, 0, preserve_eof_tail=True)
    return True


async def enter_silent_error(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
    mono: float,
    preserve_eof_tail: bool = False,
) -> None:
    """Drain clean-EOF tail if present, set error state, arm retry."""
    if not _detach_eof_tail(ctrl, deps, preserve_eof_tail) and ctrl.active:
        await ctrl.teardown(clean_eof=False)
    ctrl.state = "error"
    ctrl.runtime.failed_sources.clear()
    schedule_next_retry(ctrl.runtime, None, mono, deps.cfg)


async def teardown_engine_locked(pctx: PumpContext) -> None:
    """Stop controller, mixer, and encoder while holding engine lock."""
    await pctx.ctrl.teardown(clean_eof=False)
    pctx.ctrl.prewarm_mode = False
    pctx.coord.reset_for_teardown()
    await pctx.mixer.clear()
    await pctx.encoder.stop()
    pctx.ctrl.state = "dormant"
