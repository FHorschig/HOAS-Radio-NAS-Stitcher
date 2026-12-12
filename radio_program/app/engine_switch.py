import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime

from app import engine_actions
from app.engine_actions import ControllerDeps
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_proc import InputWorker, SubprocessFactory
from app.engine_resolve import PlanOutcome
from app.engine_state import (
    ActivePlayback,
    ManualQueueItem,
    PlaybackTrackers,
    TrackPlan,
    TransitionMode,
)
from app.engine_transitions import (
    EngineRuntime,
    needs_schedule_switch,
    resolve_crossfade_ms,
)
from app.manual_queue import pop_manual_outcome
from app.models import ProgramDetail
from app.models_api import FadeSettingsPayload
from app.pcm import CHUNK_BYTES, FRAME_BYTES, SAMPLE_RATE, ReadyThresholds
from app.proc_utils import build_file_input_cmd, build_http_input_cmd

LOGGER = logging.getLogger(__name__)
EOF_PREROLL_MS = 2500
HTTP_INITIAL_READY_BYTES = CHUNK_BYTES * 2
HTTP_MIN_READY_BYTES = CHUNK_BYTES * 5
LIVE_INITIAL_READY_BYTES = CHUNK_BYTES * 3
LIVE_MIN_READY_BYTES = CHUNK_BYTES * 10


def _min_ready_for(plan: TrackPlan) -> ReadyThresholds:
    """Return two-stage readiness thresholds for radio, HTTP, or file."""
    if plan.source.type == "radio":
        return ReadyThresholds(LIVE_INITIAL_READY_BYTES, LIVE_MIN_READY_BYTES)
    if plan.is_http:
        return ReadyThresholds(HTTP_INITIAL_READY_BYTES, HTTP_MIN_READY_BYTES)
    return ReadyThresholds(CHUNK_BYTES, CHUNK_BYTES)


async def spawn_worker(
    factory: SubprocessFactory,
    plan: TrackPlan,
    mono_fn: Callable[[], float],
) -> InputWorker:
    """Spawn an InputWorker subprocess for an HTTP or file TrackPlan."""
    cmd = (
        build_http_input_cmd(
            plan.media_target,
            seek_sec=plan.details.resume_position_sec,
        )
        if plan.is_http
        else build_file_input_cmd(
            plan.media_target,
            seek_sec=plan.details.resume_position_sec,
        )
    )
    proc = await factory(cmd, False)
    min_ready = _min_ready_for(plan)
    return InputWorker(proc, plan.source.type == "radio", mono_fn, min_ready)


def eof_ready_for_switch(worker: InputWorker, crossfade_ms: int) -> bool:
    """Return True on dirty EOF or when buffered tail enters preroll+fade."""
    if not worker.eof:
        return False
    if not worker.clean_eof:
        return True
    lead_ms = max(0, crossfade_ms) + EOF_PREROLL_MS
    lead_bytes = int(SAMPLE_RATE * lead_ms / 1000.0) * FRAME_BYTES
    return worker.buffered_bytes <= lead_bytes


def _eof_fade_ms(
    active: ActivePlayback,
    manual: list[ManualQueueItem],
    fade: FadeSettingsPayload,
) -> int:
    """Return expected crossfade duration for active track at EOF."""
    if manual:
        return resolve_crossfade_ms(active, manual[0].source, fade)
    if active.plan.source.type != "file":
        return 0
    return (
        max(fade.crossfade_ms, fade.same_source_crossfade_ms)
        if active.plan.details.is_manual
        else fade.same_source_crossfade_ms
    )


async def is_eof_ready(
    deps: ControllerDeps,
    active: ActivePlayback,
    runtime: EngineRuntime | None = None,
) -> bool:
    """Return True when active worker reached EOF or its fade+preroll window."""
    if not active.worker.eof or (
        runtime is not None and runtime.prewarm_mode and active.worker.clean_eof
    ):
        return False
    fade = await deps.db.run(deps.db.get_fade_settings)
    manual = runtime.manual_queue_for(active.program_id) if runtime else []
    return eof_ready_for_switch(
        active.worker, _eof_fade_ms(active, manual, fade)
    )


def handoff_worker(
    old: ActivePlayback | None,
    mixer: PcmMixer,
    crossfade_ms: int,
    mode: TransitionMode,
) -> None:
    """Hand outgoing worker to PcmMixer synchronously before swapping active."""
    if old is None:
        return
    if not mode.crossfade or old.worker.is_drained:
        mixer.retire_worker(old.worker)
        return
    mixer.begin_crossfade(
        old.worker, crossfade_ms, preserve_eof_tail=mode.preserve_eof_tail
    )


async def prepare_transition(
    deps: ControllerDeps,
    active: ActivePlayback | None,
    program_id: str,
    plan: TrackPlan,
) -> tuple[int, ActivePlayback]:
    """Fetch fade policy before spawning InputWorker for TrackPlan."""
    fade = await deps.db.run(deps.db.get_fade_settings)
    fade_ms = resolve_crossfade_ms(active, plan.source, fade)
    worker = await spawn_worker(
        deps.subprocess_factory, plan, deps.clocks.mono_fn
    )
    tr = PlaybackTrackers(duration_sec=plan.details.duration_sec)
    return fade_ms, ActivePlayback(
        program_id, plan, worker, deps.clocks.mono_fn(), tr
    )


async def record_transition_history(
    history: HistoryRecorder,
    old: ActivePlayback | None,
    new_active: ActivePlayback,
) -> None:
    """Persist transition history, logging SQLite errors without failing."""
    try:
        if old is not None:
            await history.on_playback_ended(old, clean_eof=False)
        await history.on_playback_started(new_active)
    except sqlite3.Error as exc:
        LOGGER.warning("Transition history SQLite error: %s", exc)


async def resolve_same_source(
    deps: ControllerDeps,
    program_id: str,
    active: ActivePlayback,
) -> PlanOutcome:
    """Resolve the next item from the same source as active playback."""
    det = active.plan.details
    return await deps.planner.resolve_source_by_id(
        program_id,
        active.plan.source.id,
        det.on_fallback,
        det.slot_match,
    )


async def check_schedule_due(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    active: ActivePlayback,
    now: datetime,
) -> bool:
    """Check whether active slot or Radio Content window requires switch."""
    rows = await deps.db.run(deps.db.list_sources)
    ctx = ({s.id: s for s in rows}, runtime.failed_sources)
    return needs_schedule_switch(
        active,
        program,
        now,
        runtime.skipped_for(program.id),
        ctx,
    )


async def resolve_planned_next(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    peek_manual: bool = False,
) -> PlanOutcome:
    """Resolve next manual queue item first, else scheduled program item."""
    return await engine_actions.resolve_planned_next(
        deps, runtime, program, peek_manual
    )


async def resolve_eof_next(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    active: ActivePlayback,
) -> tuple[PlanOutcome, TransitionMode]:
    """Resolve next track after clean EOF (manual queue takes precedence)."""
    mode = TransitionMode(crossfade=True, preserve_eof_tail=True)
    engine_actions.mark_podcast_slot_done(runtime, program.id, active)
    manual = await pop_manual_outcome(
        deps.db, deps.planner.resolver, runtime, program.id
    )
    if manual is not None:
        return manual, mode
    if active.plan.source.type == "file" and not active.plan.details.is_manual:
        return await resolve_same_source(deps, program.id, active), mode
    return await resolve_planned_next(deps, runtime, program), mode


async def resolve_failure_next(
    deps: ControllerDeps,
    runtime: EngineRuntime,
    program: ProgramDetail,
    active: ActivePlayback,
    error_code: str,
) -> PlanOutcome:
    """Record failure and resolve NAS retry or fallback outcome."""
    engine_actions.record_worker_failure(runtime, active, error_code)
    if active.plan.details.is_manual:
        return await engine_actions.resolve_manual_failure(
            deps, runtime, program, error_code
        )
    if engine_actions.should_retry_nas(
        runtime, active, deps.cfg.retries.max_nas_errors
    ):
        return await resolve_same_source(deps, program.id, active)
    runtime.failed_sources.add(active.plan.source.id)
    return await resolve_planned_next(
        deps, runtime, program, runtime.prewarm_mode
    )
