import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from app.db import Database
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_proc import InputWorker, SubprocessFactory
from app.engine_resolve import PlanOutcome, PlaybackPlanner
from app.engine_state import ActivePlayback, EngineConfig, TrackPlan
from app.engine_transitions import EngineRuntime
from app.errors import ApiError
from app.models import ProgramDetail
from app.pcm import CHUNK_BYTES, FRAME_BYTES, SAMPLE_RATE
from app.proc_utils import build_file_input_cmd, build_http_input_cmd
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
        else build_file_input_cmd(plan.media_target)
    )
    proc = await factory(cmd, False)
    return InputWorker(proc, plan.source.type == "radio", mono_fn)


def eof_ready_for_switch(worker: InputWorker, crossfade_ms: int) -> bool:
    """Return True when EOF error occurs or buffered tail enters fade window."""
    if not worker.eof:
        return False
    if not worker.clean_eof:
        return True
    lead_frames = int(SAMPLE_RATE * max(0, crossfade_ms) / 1000.0)
    lead_bytes = lead_frames * FRAME_BYTES + CHUNK_BYTES
    return worker.buffered_bytes <= lead_bytes


def handoff_worker(
    old: ActivePlayback | None,
    mixer: PcmMixer,
    crossfade_ms: int,
    crossfade: bool,
) -> None:
    """Hand outgoing worker to PcmMixer synchronously before swapping active."""
    if old is None:
        return
    if crossfade and not old.worker.is_drained:
        mixer.begin_crossfade(old.worker, crossfade_ms)
    else:
        mixer.retire_worker(old.worker)


async def is_eof_ready(deps: ControllerDeps, active: ActivePlayback) -> bool:
    """Return True when active worker reached EOF or its fade window."""
    if not active.worker.eof:
        return False
    fade = await deps.db.run(deps.db.fade_settings)
    fade_ms = (
        fade.same_source_crossfade_ms
        if active.plan.source.type == "file"
        else 0
    )
    return eof_ready_for_switch(active.worker, fade_ms)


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
    record_outcome_meta(
        runtime, program_id, outcome, mono, cfg.retries.status_note_ttl_sec
    )
    runtime.next_retry_mono = mono + cfg.retries.fallback_retry_sec


def require_skippable_slot(active: ActivePlayback | None) -> ActivePlayback:
    """Return active playback if inside a slot, else raise 409."""
    if active is None or active.plan.details.slot_match is None:
        raise ApiError(409, "no_active_slot")
    return active


def require_skippable_song(active: ActivePlayback | None) -> ActivePlayback:
    """Return active playback if playing a local file, else raise 409."""
    if active is None or active.plan.source.type != "file":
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
    """Finalize skipped slot history and resolve replacement outcome."""
    cur = require_skippable_slot(active)
    await deps.history.on_slot_skipped(cur)
    program = await deps.db.run(deps.db.get_active_program)
    now = deps.clocks.now_fn()
    mark_overlapping_skipped(runtime, program, cur, now)
    return program, await deps.planner.resolve_default_or_fallback(
        program, set(), now
    )


async def prepare_song_skip(
    deps: ControllerDeps,
    active: ActivePlayback | None,
) -> tuple[ProgramDetail, PlanOutcome]:
    """Resolve replacement track when skipping a local music track."""
    cur = require_skippable_song(active)
    program = await deps.db.run(deps.db.get_active_program)
    det = cur.plan.details
    out = await deps.planner.resolve_source_by_id(
        program.id, cur.plan.source.id, det.on_fallback, det.slot_match
    )
    return program, out


def record_worker_failure(
    runtime: EngineRuntime,
    active: ActivePlayback,
    error_code: str,
) -> None:
    """Log FFmpeg stderr lines and expose concise detail in status."""
    tail = " | ".join(list(active.worker.status.stderr_lines)[-2:])
    LOGGER.warning(
        "Playback failure %s for source=%s target=%s rc=%s stderr=%s",
        error_code,
        active.plan.source.id,
        active.plan.media_target,
        active.worker.proc.returncode,
        tail,
    )
    detail = f"{active.plan.title}: {tail}" if tail else active.plan.title
    runtime.set_error(error_code, detail[:MAX_ERR_DETAIL_LEN])
