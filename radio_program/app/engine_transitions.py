from dataclasses import dataclass, field
from datetime import datetime

from app.engine_state import ActivePlayback, EngineConfig
from app.models import ProgramDetail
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
    failed_sources: set[str] = field(default_factory=set)
    nas_errors: int = 0
    next_retry_mono: float = 0.0
    feedback: RuntimeFeedback = field(default_factory=RuntimeFeedback)

    def skipped_for(self, program_id: str) -> set[tuple[str, str]]:
        """Return mutable set of skipped/completed slot keys for program."""
        return self.skipped_slots.setdefault(program_id, set())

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


def needs_schedule_switch(
    active: ActivePlayback,
    program: ProgramDetail,
    now: datetime,
    skipped: set[tuple[str, str]],
) -> bool:
    """Return True if schedule requires switching away from active item."""
    if active.program_id != program.id:
        return True
    matches = active_slot_matches(program.slots, now, skipped)
    top = matches[0] if matches else None
    cur_match = active.plan.details.slot_match
    if cur_match is None:
        return top is not None
    return _slot_changed(cur_match, top, now)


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
