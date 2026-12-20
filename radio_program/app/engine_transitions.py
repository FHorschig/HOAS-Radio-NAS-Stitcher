from dataclasses import dataclass, field

from app.engine_schedule import (
    needs_schedule_switch,
    resolve_crossfade_ms,
)
from app.engine_state import ActivePlayback, EngineConfig, ManualQueueItem

__all__ = [
    "EngineRuntime",
    "RuntimeFeedback",
    "needs_schedule_switch",
    "resolve_crossfade_ms",
    "schedule_next_retry",
    "should_retry_recovery",
]


@dataclass
class RuntimeFeedback:
    """Transient UI status note and last error feedback."""

    status_note_code: str | None = None
    status_note_until: float = 0.0
    last_error_code: str | None = None
    last_error_detail: str | None = None


@dataclass
class _RuntimeCounters:
    """Retry cadence and parked NAS deck generation counters."""

    nas_errors: int = 0
    next_retry_mono: float = 0.0
    deck_gen: int = 0
    parked_deck_gen: int = 0

    def reset_retry(self) -> None:
        """Reset retry error count and probe timer on program switch."""
        self.nas_errors = 0
        self.next_retry_mono = 0.0


@dataclass
class EngineRuntime:
    """Mutable scheduling/error bookkeeping owned by StreamEngine."""

    skipped_slots: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    consumed_slot_sources: dict[str, dict[tuple[str, str], set[str]]] = field(
        default_factory=dict
    )
    manual_queue: dict[str, list[ManualQueueItem]] = field(default_factory=dict)
    failed_sources: set[str] = field(default_factory=set)
    feedback: RuntimeFeedback = field(default_factory=RuntimeFeedback)
    prewarm_mode: bool = False
    _counters: _RuntimeCounters = field(default_factory=_RuntimeCounters)

    @property
    def nas_errors(self) -> int:
        """Return consecutive NAS error count."""
        return self._counters.nas_errors

    @nas_errors.setter
    def nas_errors(self, value: int) -> None:
        """Update consecutive NAS error count."""
        self._counters.nas_errors = value

    @property
    def next_retry_mono(self) -> float:
        """Return monotonic timestamp for next recovery probe."""
        return self._counters.next_retry_mono

    @next_retry_mono.setter
    def next_retry_mono(self, value: float) -> None:
        """Set monotonic timestamp for next recovery probe."""
        self._counters.next_retry_mono = value

    @property
    def deck_gen(self) -> int:
        """Return monotonic NAS deck mutation generation."""
        return self._counters.deck_gen

    @property
    def parked_deck_gen(self) -> int:
        """Return NAS deck generation captured when prewarm started."""
        return self._counters.parked_deck_gen

    @parked_deck_gen.setter
    def parked_deck_gen(self, value: int) -> None:
        """Record NAS deck generation captured for parked worker."""
        self._counters.parked_deck_gen = value

    def bump_deck_gen(self) -> None:
        """Increment deck mutation counter for parked prewarm invalidation."""
        self._counters.deck_gen += 1

    def skipped_for(self, program_id: str) -> set[tuple[str, str]]:
        """Return mutable set of skipped/completed slot keys for program."""
        return self.skipped_slots.setdefault(program_id, set())

    def consumed_for(
        self, program_id: str, slot_key: tuple[str, str]
    ) -> set[str]:
        """Return consumed source IDs for one slot occurrence."""
        return self.consumed_slot_sources.get(program_id, {}).get(
            slot_key, set()
        )

    def consumed_map_for(
        self, program_id: str
    ) -> dict[tuple[str, str], set[str]]:
        """Return per-slot consumed source mapping for program."""
        return self.consumed_slot_sources.setdefault(program_id, {})

    def mark_slot_source_consumed(
        self, program_id: str, slot_key: tuple[str, str], source_id: str
    ) -> None:
        """Mark one podcast source consumed for the active slot occurrence."""
        self.consumed_map_for(program_id).setdefault(slot_key, set()).add(
            source_id
        )

    def mark_slot_completed(
        self, program_id: str, slot_key: tuple[str, str]
    ) -> None:
        """Mark slot occurrence completed and drop its consumed sources."""
        self.skipped_for(program_id).add(slot_key)
        self.clear_slot_consumed(program_id, slot_key)

    def clear_slot_consumed(
        self, program_id: str, slot_key: tuple[str, str]
    ) -> None:
        """Drop consumed source tracking for one slot occurrence."""
        slots = self.consumed_slot_sources.get(program_id)
        if slots is not None:
            slots.pop(slot_key, None)

    def manual_queue_for(self, program_id: str) -> list[ManualQueueItem]:
        """Return mutable FIFO list of manually queued items for program."""
        return self.manual_queue.setdefault(program_id, [])

    def forget_program(self, program_id: str) -> None:
        """Drop per-program manual queue, skipped, and consumed slot state."""
        self.manual_queue.pop(program_id, None)
        self.skipped_slots.pop(program_id, None)
        self.consumed_slot_sources.pop(program_id, None)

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
        """Reset transient retry/failure/consumed state on program change."""
        self.failed_sources.clear()
        self.consumed_slot_sources.clear()
        self._counters.reset_retry()
        self.feedback.status_note_code = None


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
