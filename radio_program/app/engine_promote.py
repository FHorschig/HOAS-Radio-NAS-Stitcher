from typing import TYPE_CHECKING

from app import engine_switch
from app.engine_actions import ControllerDeps
from app.engine_prewarm import PumpContext
from app.engine_state import ActivePlayback
from app.engine_transitions import schedule_next_retry
from app.models import ProgramDetail

if TYPE_CHECKING:
    from app.engine_controller import PlaybackController


async def _is_parked_stale(
    ctrl: "PlaybackController",
    active: ActivePlayback,
    deps: ControllerDeps,
    prog: ProgramDetail,
) -> bool:
    """Return True if a parked prewarm track is invalid for current state."""
    if active.program_id != prog.id:
        return True
    queue = ctrl.runtime.manual_queue_for(prog.id)
    if active.plan.details.is_manual:
        return not queue or queue[0].id != active.plan.manual_entry_id
    if queue:
        return True
    return await engine_switch.check_schedule_due(
        deps, ctrl.runtime, prog, active, deps.clocks.now_fn()
    )


def _reset_active_clocks(active: ActivePlayback, mono: float) -> bool:
    """Reset start/watchdog clocks and return True if audio is ready."""
    active.started_mono = mono
    active.worker.status.last_pcm_at = mono
    return active.worker.ready_for_tick()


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
    await deps.history.on_playback_started(active)


async def _promote_active(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
    active: ActivePlayback,
) -> bool:
    """Verify parked track or switch cleanly to updated schedule item."""
    prog = await deps.db.run(deps.db.get_active_program)
    if await _is_parked_stale(ctrl, active, deps, prog):
        await ctrl.switch_to_planned(prog, crossfade=False)
        return True
    await _finish_promoted_active(ctrl, deps, active, prog)
    return False


async def promote_controller_from_prewarm(
    ctrl: "PlaybackController",
    deps: ControllerDeps,
) -> bool:
    """Exit prewarm mode, verify or replace parked track, start history."""
    ctrl.prewarm_mode = False
    if ctrl.active is None:
        return False
    return await _promote_active(ctrl, deps, ctrl.active)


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
