from dataclasses import dataclass, field
from datetime import datetime

from app.core_bridge import is_radio_content_playable
from app.engine_state import ActivePlayback, EngineConfig, ManualQueueItem
from app.models import ProgramDetail, Source
from app.models_api import FadeSettingsPayload
from app.scheduler import SlotMatch, active_slot_matches


@dataclass
class RuntimeFeedback:
    """Transient UI status note and last error feedback."""

    status_note_code: str | None = None
    status_note_until: float = 0.0
    last_error_code: str | None = None
    last_error_detail: str | None = None


@dataclass
class EngineRuntime:
    """Mutable scheduling/error bookkeeping owned by StreamEngine."""

    skipped_slots: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    manual_queue: dict[str, list[ManualQueueItem]] = field(default_factory=dict)
    failed_sources: set[str] = field(default_factory=set)
    nas_errors: int = 0
    next_retry_mono: float = 0.0
    feedback: RuntimeFeedback = field(default_factory=RuntimeFeedback)
    prewarm_mode: bool = False

    def skipped_for(self, program_id: str) -> set[tuple[str, str]]:
        """Return mutable set of skipped/completed slot keys for program."""
        return self.skipped_slots.setdefault(program_id, set())

    def manual_queue_for(self, program_id: str) -> list[ManualQueueItem]:
        """Return mutable FIFO list of manually queued items for program."""
        return self.manual_queue.setdefault(program_id, [])

    def forget_program(self, program_id: str) -> None:
        """Drop per-program manual queue and skipped slot bookkeeping."""
        self.manual_queue.pop(program_id, None)
        self.skipped_slots.pop(program_id, None)

    def set_note(self, code: str | None, mono_now: float, ttl: float) -> None:
        """Set or clear transient status_note_code with TTL."""
        self.feedback.status_note_code = code
        self.feedback.status_note_until = mono_now + ttl if code else 0.0

    def expire_note(self, mono_now: float) -> None:
        """Clear status_note_code if its TTL has expired."""
        fb = self.feedback
        if fb.status_note_code and mono_now >= fb.status_note_until:
            fb.status_note_code = None
            fb.status_note_until = 0.0

    def set_error(self, code: str | None, detail: str | None = None) -> None:
        """Record latest error code and diagnostic detail."""
        self.feedback.last_error_code = code
        self.feedback.last_error_detail = detail

    def clear_error(self) -> None:
        """Clear recorded error once audio recovers."""
        self.feedback.last_error_code = None
        self.feedback.last_error_detail = None

    def reset_for_program_switch(self) -> None:
        """Reset transient retry/failure state on program change."""
        self.failed_sources.clear()
        self.nas_errors = 0
        self.next_retry_mono = 0.0
        self.feedback.status_note_code = None


def is_overrunning_podcast(
    active: ActivePlayback,
    now: datetime,
    mono_now: float,
    overrun_cap_sec: float,
) -> bool:
    """Return True if a podcast slot is actively overrunning within cap."""
    match = active.plan.details.slot_match
    if (
        match is None
        or active.plan.details.on_fallback
        or active.plan.source.type != "podcast"
    ):
        return False
    if not match.slot.end_on_episode_conclude or now < match.window_end:
        return False
    if active.trackers.overrun_started_mono is None:
        active.trackers.overrun_started_mono = mono_now
    return (mono_now - active.trackers.overrun_started_mono) < overrun_cap_sec


def _is_timed_radio_active(src: Source | None, now: datetime) -> bool:
    """Return True if src is a Radio Content whose time window is open now."""
    if src is None or src.type != "radio" or src.content_config is None:
        return False
    if src.content_config.radio_window is None:
        return False
    return is_radio_content_playable(src, now)


def _priority_chain(program: ProgramDetail, top: SlotMatch | None) -> list[str]:
    """Return ordered priority source IDs for current schedule context."""
    if top is None:
        return program.effective_source_ids()
    return (
        list(top.slot.source_ids) if top.slot.selection_mode == "queue" else []
    )


def _higher_radio_opened(
    cur_id: str,
    chain: list[str],
    now: datetime,
    radio_ctx: tuple[dict[str, Source], set[str]] | None,
) -> bool:
    """Return True if an earlier timed Radio Content just became playable."""
    if not radio_ctx or not chain:
        return False
    sources, failed = radio_ctx
    limit = chain.index(cur_id) if cur_id in chain else len(chain)
    return any(
        _is_timed_radio_active(sources.get(sid), now)
        for sid in chain[:limit]
        if sid not in failed
    )


def _slot_or_radio_switch(
    active: ActivePlayback,
    program: ProgramDetail,
    now: datetime,
    skipped: set[tuple[str, str]],
    radio_ctx: tuple[dict[str, Source], set[str]] | None,
) -> bool:
    """Return True if slot boundary or timed radio window requires switch."""
    matches = active_slot_matches(program.slots, now, skipped)
    top = matches[0] if matches else None
    cur_match = active.plan.details.slot_match
    if (cur_match is None and top is not None) or (
        cur_match is not None and _slot_changed(cur_match, top, now)
    ):
        return True
    if not is_radio_content_playable(active.plan.source, now):
        return True
    return _higher_radio_opened(
        active.plan.source.id, _priority_chain(program, top), now, radio_ctx
    )


def needs_schedule_switch(
    active: ActivePlayback,
    program: ProgramDetail,
    now: datetime,
    skipped: set[tuple[str, str]],
    radio_ctx: tuple[dict[str, Source], set[str]] | None = None,
) -> bool:
    """Return True if schedule or Radio Content window requires switching."""
    if active.program_id != program.id:
        return True
    if active.plan.details.is_manual:
        return False
    return _slot_or_radio_switch(active, program, now, skipped, radio_ctx)


def _slot_changed(
    cur_match: SlotMatch,
    top: SlotMatch | None,
    now: datetime,
) -> bool:
    """Return True if current slot ended or a higher-priority slot started."""
    if now >= cur_match.window_end:
        return True
    return top is not None and top.instance_key != cur_match.instance_key


def should_retry_recovery(
    active: ActivePlayback | None,
    runtime: EngineRuntime,
    mono_now: float,
) -> bool:
    """Return True when fallback or silent state is due for a retry."""
    if active is None:
        return mono_now >= runtime.next_retry_mono
    if active.plan.details.on_fallback and mono_now >= runtime.next_retry_mono:
        return True
    return False


def schedule_next_retry(
    runtime: EngineRuntime,
    active: ActivePlayback | None,
    mono_now: float,
    cfg: EngineConfig,
) -> None:
    """Set next recovery retry timestamp based on fallback vs silent state."""
    delay = (
        cfg.retries.fallback_retry_sec
        if active is not None
        else cfg.retries.silent_retry_sec
    )
    runtime.next_retry_mono = mono_now + delay


def resolve_crossfade_ms(
    old: ActivePlayback | None,
    new_source: Source,
    fade: FadeSettingsPayload,
) -> int:
    """Return effective crossfade duration; podcasts never fade."""
    if (
        old is None
        or old.plan.source.type == "podcast"
        or new_source.type == "podcast"
    ):
        return 0
    old_src = old.plan.source
    if (
        old_src.type == "file"
        and new_source.type == "file"
        and old_src.id == new_source.id
    ):
        return fade.same_source_crossfade_ms
    return fade.crossfade_ms
