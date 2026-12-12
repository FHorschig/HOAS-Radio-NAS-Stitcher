import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from app.db import Database
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_proc import SubprocessFactory
from app.engine_resolve import PlanOutcome, PlaybackPlanner
from app.engine_state import ActivePlayback, EngineConfig
from app.engine_transitions import EngineRuntime
from app.errors import ApiError
from app.manual_queue import peek_manual_outcome, pop_manual_outcome
from app.models import ProgramDetail
from app.scheduler import matching_slots

LOGGER = logging.getLogger(__name__)
MAX_ERR_DETAIL_LEN = 240


@dataclass(frozen=True)
class ClockPair:
    """Injectable wall-clock and monotonic time providers."""

    now_fn: Callable[[], datetime]
    mono_fn: Callable[[], float]


@dataclass(frozen=True)
class ControllerDeps:
    """Dependencies required by PlaybackController."""

    db: Database
    planner: PlaybackPlanner
    history: HistoryRecorder
    mixer: PcmMixer
    subprocess_factory: SubprocessFactory
    cfg: EngineConfig
    clocks: ClockPair


def should_retry_nas(
    runtime: EngineRuntime,
    active: ActivePlayback,
    max_errors: int,
) -> bool:
    """Increment NAS error count and return True while under threshold."""
    if active.plan.source.type != "file":
        return False
    runtime.nas_errors += 1
    return runtime.nas_errors < max_errors


def mark_podcast_slot_done(
    runtime: EngineRuntime,
    program_id: str,
    active: ActivePlayback,
) -> None:
    """Mark podcast slot completed when end_on_episode_conclude is True."""
    det = active.plan.details
    if (
        active.plan.source.type == "podcast"
        and not det.on_fallback
        and det.slot_match is not None
        and det.slot_match.slot.end_on_episode_conclude
    ):
        runtime.skipped_for(program_id).add(det.slot_match.instance_key)


def record_outcome_meta(
    runtime: EngineRuntime,
    program_id: str,
    outcome: PlanOutcome,
    mono: float,
    ttl_sec: float,
) -> None:
    """Persist completed slot key, transient status note, and error."""
    if outcome.completed_slot_key is not None:
        runtime.skipped_for(program_id).add(outcome.completed_slot_key)
    runtime.set_note(outcome.status_note_code, mono, ttl_sec)
    if outcome.error_code:
        runtime.set_error(outcome.error_code, outcome.error_detail)


def record_recovery_miss(
    runtime: EngineRuntime,
    program_id: str,
    outcome: PlanOutcome,
    mono: float,
    cfg: EngineConfig,
) -> None:
    """Record failed/empty recovery probe metadata and arm next retry."""
    ttl = cfg.retries.status_note_ttl_sec
    record_outcome_meta(runtime, program_id, outcome, mono, ttl)
    runtime.next_retry_mono = mono + cfg.retries.fallback_retry_sec


def require_skippable_slot(active: ActivePlayback | None) -> ActivePlayback:
    """Return active playback if inside a slot, else raise 409."""
    if active is None or active.plan.details.slot_match is None:
        raise ApiError(409, "no_active_slot")
    return active


def require_skippable_song(active: ActivePlayback | None) -> ActivePlayback:
    """Return active playback if file track or manual item, else raise 409."""
    if active is None or (
        active.plan.source.type != "file" and not active.plan.details.is_manual
    ):
        raise ApiError(409, "no_active_song")
    return active


def mark_overlapping_skipped(
    runtime: EngineRuntime,
    program: ProgramDetail,
    active: ActivePlayback,
    now_dt: object,
) -> None:
    """Mark active slot and all overlapping slots at now as skipped."""
    skipped = runtime.skipped_for(program.id)
    if active.plan.details.slot_match is not None:
        skipped.add(active.plan.details.slot_match.instance_key)
    for match in matching_slots(program.slots, now_dt):  # type: ignore[arg-type]
        skipped.add(match.instance_key)


async def prepare_slot_skip(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    active: ActivePlayback | None,
) -> tuple[ProgramDetail, PlanOutcome]:
    """Finalize skipped slot history and resolve manual or default outcome."""
    cur = require_skippable_slot(active)
    await deps.history.on_slot_skipped(cur)
    prog = await deps.db.run(deps.db.get_active_program)
    now, res = deps.clocks.now_fn(), deps.planner.resolver
    mark_overlapping_skipped(runtime, prog, cur, now)
    manual = await pop_manual_outcome(deps.db, res, runtime, prog.id)
    if manual is not None:
        return prog, manual
    return prog, await deps.planner.resolve_default_or_fallback(
        prog, set(), now
    )


async def resolve_manual_failure(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    error_code: str,
) -> PlanOutcome:
    """Back off silently on prewarm manual error; skip to next when live."""
    if runtime.prewarm_mode:
        return PlanOutcome(
            error_code=error_code,
            error_detail=runtime.feedback.last_error_detail,
        )
    return await resolve_planned_next(deps, runtime, program, False)


async def resolve_planned_next(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    peek_manual: bool = False,
) -> PlanOutcome:
    """Resolve next manual queue item first, else scheduled program item."""
    getter = peek_manual_outcome if peek_manual else pop_manual_outcome
    manual = await getter(deps.db, deps.planner.resolver, runtime, program.id)
    if manual is not None:
        return manual
    now, skipped = deps.clocks.now_fn(), runtime.skipped_for(program.id)
    return await deps.planner.resolve_next(
        program, now, skipped, runtime.failed_sources
    )


async def probe_recovery(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    mono: float,
) -> PlanOutcome | None:
    """Probe primary source; return outcome if playable else record miss."""
    out = await deps.planner.resolve_primary(
        program, deps.clocks.now_fn(), runtime.skipped_for(program.id)
    )
    if out.plan is not None:
        runtime.failed_sources.clear()
        return out
    record_recovery_miss(runtime, program.id, out, mono, deps.cfg)
    return None


async def _resolve_after_song_skip(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    cur: ActivePlayback,
) -> PlanOutcome:
    """Resolve replacement after skipping a song or manual item."""
    det = cur.plan.details
    if det.is_manual:
        return await resolve_planned_next(deps, runtime, program)
    manual = await pop_manual_outcome(
        deps.db, deps.planner.resolver, runtime, program.id
    )
    if manual is not None:
        return manual
    return await deps.planner.resolve_source_by_id(
        program.id, cur.plan.source.id, det.on_fallback, det.slot_match
    )


async def prepare_song_skip(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    active: ActivePlayback | None,
) -> tuple[ProgramDetail, PlanOutcome]:
    """Resolve replacement track when skipping a local song or manual item."""
    cur = require_skippable_song(active)
    if cur.plan.details.is_manual and cur.plan.source.type == "podcast":
        await deps.history.on_slot_skipped(cur)
    program = await deps.db.run(deps.db.get_active_program)
    out = await _resolve_after_song_skip(deps, runtime, program, cur)
    return program, out


def record_worker_failure(
    runtime: EngineRuntime,
    active: ActivePlayback,
    error_code: str,
) -> None:
    """Log FFmpeg stderr lines and expose concise detail in status."""
    plan = active.plan
    tail = " | ".join(list(active.worker.status.stderr_lines)[-2:])
    LOGGER.warning(
        "Failure %s src=%s target=%s rc=%s stderr=%s",
        error_code,
        plan.source.id,
        plan.media_target,
        active.worker.proc.returncode,
        tail,
    )
    detail = f"{plan.title}: {tail}" if tail else plan.title
    runtime.set_error(error_code, detail[:MAX_ERR_DETAIL_LEN])
