from datetime import datetime, timedelta

from app.engine_schedule import resolve_crossfade_ms
from app.engine_state import ActivePlayback, ManualQueueItem
from app.engine_transitions import EngineRuntime
from app.models_api import FadeSettingsPayload
from app.pcm import FRAME_BYTES, SAMPLE_RATE
from app.scheduler import SlotMatch

BYTES_PER_SEC = SAMPLE_RATE * FRAME_BYTES


def _can_overrun_slot(active: ActivePlayback, now: datetime) -> bool:
    """Return True if active playback is an eligible soft-end overrun."""
    det = active.plan.details
    match = det.slot_match
    if match is None or det.on_fallback or det.is_manual:
        return False
    if active.plan.source.type not in ("file", "podcast"):
        return False
    return match.slot.soft_end and now >= match.window_end


def is_overrunning_slot(
    active: ActivePlayback,
    now: datetime,
    mono_now: float,
    overrun_cap_sec: float,
) -> bool:
    """Return True if a soft-end file/podcast slot overruns within cap."""
    if not _can_overrun_slot(active, now):
        return False
    if active.trackers.overrun_started_mono is None:
        active.trackers.overrun_started_mono = mono_now
    return (mono_now - active.trackers.overrun_started_mono) < overrun_cap_sec


def effective_eof_now(active: ActivePlayback, now: datetime) -> datetime:
    """Project wall time when buffered tail PCM actually finishes playing."""
    buf_bytes = getattr(active.worker, "buffered_bytes", 0)
    tail_sec = max(0.0, buf_bytes / BYTES_PER_SEC)
    return now + timedelta(seconds=tail_sec)


def slot_ended_at_eof(active: ActivePlayback, now: datetime) -> bool:
    """Return True if active slot window ends at or before track EOF."""
    match = active.plan.details.slot_match
    if match is None:
        return False
    return effective_eof_now(active, now) >= match.window_end


def _apply_podcast_fill_mode(
    runtime: EngineRuntime,
    program_id: str,
    match: SlotMatch,
    source_id: str,
) -> bool:
    """Apply configured podcast fill mode when episode ends before window."""
    mode = match.slot.fill_mode_for(source_id)
    if mode == "end_early":
        runtime.mark_slot_completed(program_id, match.instance_key)
        return True
    if mode == "next_source":
        runtime.mark_slot_source_consumed(
            program_id, match.instance_key, source_id
        )
    return False


def apply_slot_eof_policy(
    runtime: EngineRuntime,
    program_id: str,
    active: ActivePlayback,
    now: datetime,
) -> bool:
    """Apply soft_end / PodcastFillMode on clean EOF; True if slot ended."""
    det = active.plan.details
    match = det.slot_match
    if match is None or det.on_fallback or det.is_manual:
        return False
    if slot_ended_at_eof(active, now):
        runtime.mark_slot_completed(program_id, match.instance_key)
        return True
    if active.plan.source.type != "podcast":
        return False
    return _apply_podcast_fill_mode(
        runtime, program_id, match, active.plan.source.id
    )


def eof_fade_ms_for_slot(
    active: ActivePlayback,
    manual: list[ManualQueueItem],
    fade: FadeSettingsPayload,
    now: datetime,
) -> int:
    """Return EOF fade lead ms, raising to global fade when exiting a slot."""
    if manual:
        return resolve_crossfade_ms(active, manual[0].source, fade)
    if active.plan.source.type != "file":
        return 0
    if active.plan.details.is_manual or slot_ended_at_eof(active, now):
        return max(fade.crossfade_ms, fade.same_source_crossfade_ms)
    return fade.same_source_crossfade_ms
