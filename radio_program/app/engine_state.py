import asyncio
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from app.db import Database
from app.engine_proc import (
    InputWorker,
    SubprocessFactory,
    default_subprocess_factory,
)
from app.models import Source
from app.scheduler import EpisodeInfo, SlotCandidate, SlotMatch
from app.sources import SourceResolver


@dataclass(frozen=True)
class RetryConfig:
    """Retry, overrun, and error threshold configuration."""

    fallback_retry_sec: float = 45.0
    silent_retry_sec: float = 5.0
    overrun_cap_sec: float = 3600.0
    radio_flush_sec: float = 30.0
    status_note_ttl_sec: float = 60.0
    max_nas_errors: int = 3


@dataclass(frozen=True)
class PrewarmConfig:
    """Fast cold-start burst and pre-warm wait configuration."""

    cold_start_burst_ticks: int = 15
    ready_wait_sec: float = 0.35


@dataclass(frozen=True)
class EngineConfig:
    """Configurable timing constants for StreamEngine."""

    tick_sec: float = 0.1
    watchdog_sec: float = 12.0
    idle_shutdown_sec: float = 15.0
    drift_clamp_sec: float = 0.5
    startup_silence_grace_sec: float = 2.0
    retries: RetryConfig = RetryConfig()
    prewarm: PrewarmConfig = PrewarmConfig()


@dataclass(frozen=True)
class EngineOptions:
    """Optional test/override hooks for StreamEngine."""

    config: EngineConfig = EngineConfig()
    subprocess_factory: SubprocessFactory = default_subprocess_factory
    now_fn: Callable[[], datetime] | None = None
    mono_fn: Callable[[], float] = time.monotonic
    rng: random.Random | None = None


@dataclass(frozen=True)
class EngineDeps:
    """Injected dependencies for StreamEngine."""

    db: Database
    resolver: SourceResolver
    local_tz: ZoneInfo
    timezone_name: str
    stream_url: str
    options: EngineOptions = EngineOptions()


@dataclass(frozen=True)
class ManualQueueItem:
    """One manually queued song or podcast episode waiting for playback."""

    id: str
    source: Source
    title: str
    file_path: str | None = None
    episode: EpisodeInfo | None = None
    duration_sec: float | None = None


@dataclass(frozen=True)
class TrackDetails:
    """Optional track/episode/slot metadata attached to a TrackPlan."""

    file_path: str | None = None
    episode: EpisodeInfo | None = None
    slot_match: SlotMatch | None = None
    on_fallback: bool = False
    is_manual: bool = False
    duration_sec: float | None = None
    resume_position_sec: float = 0.0


@dataclass(frozen=True)
class TrackPlan:
    """Concrete playable item selected by PlaybackPlanner."""

    source: Source
    media_target: str
    is_http: bool
    title: str
    details: TrackDetails = TrackDetails()
    manual_entry_id: str | None = None


@dataclass(frozen=True)
class PlanOutcome:
    """Result of resolving what should play next for a program."""

    plan: TrackPlan | None = None
    completed_slot_key: tuple[str, str] | None = None
    status_note_code: str | None = None
    error_code: str | None = None
    error_detail: str | None = None


PlanResult = tuple[TrackPlan | None, tuple[str | None, str | None]]


def merge_fallback_outcome(
    default_out: PlanOutcome, fallback_out: PlanOutcome
) -> PlanOutcome:
    """Combine default miss/error metadata with fallback TrackPlan outcome."""
    return PlanOutcome(
        plan=fallback_out.plan,
        status_note_code=(
            default_out.status_note_code or fallback_out.status_note_code
        ),
        error_code=default_out.error_code or fallback_out.error_code,
        error_detail=default_out.error_detail or fallback_out.error_detail,
    )


def merge_slot_default_outcome(
    default_out: PlanOutcome, slot_out: PlanOutcome
) -> PlanOutcome:
    """Play default source while preserving slot completion key and note."""
    return PlanOutcome(
        plan=default_out.plan,
        completed_slot_key=slot_out.completed_slot_key,
        status_note_code=slot_out.status_note_code,
        error_code=default_out.error_code,
        error_detail=default_out.error_detail,
    )


def to_plan_outcome(result: PlanResult) -> PlanOutcome:
    """Convert TrackPlanBuilder result tuple to PlanOutcome."""
    plan, err = result
    return PlanOutcome(plan=plan, error_code=err[0], error_detail=err[1])


@dataclass(frozen=True)
class SlotFilterSets:
    """Source IDs excluded from a slot due to failure or consumption."""

    failed: set[str]
    consumed: set[str] = field(default_factory=set)
    consumed_map: dict[tuple[str, str], set[str]] = field(default_factory=dict)


def unpack_slot_filters(
    filters: set[str] | SlotFilterSets,
) -> tuple[set[str], set[str]]:
    """Return (failed_sources, consumed_sources) tuple."""
    if isinstance(filters, SlotFilterSets):
        return filters.failed, filters.consumed
    return filters, set()


def filters_for_slot(
    filters: set[str] | SlotFilterSets,
    slot_key: tuple[str, str],
) -> SlotFilterSets:
    """Narrow resolve_next filter argument to a specific slot key."""
    if isinstance(filters, SlotFilterSets):
        consumed = filters.consumed_map.get(slot_key, filters.consumed)
        return SlotFilterSets(filters.failed, consumed)
    return SlotFilterSets(filters)


@dataclass
class SlotEvalState:
    """Internal accumulator while evaluating sources in a slot."""

    candidates: list[SlotCandidate] = field(default_factory=list)
    had_error: bool = False
    had_consumed: bool = False
    has_deferred_radio_window: bool = False
    error_code: str | None = None
    error_detail: str | None = None
    allow_fallback: bool = True

    def record_error(self, code: str | None, detail: str | None) -> None:
        """Record a source evaluation or startup error."""
        self.had_error = True
        self.error_code = code
        self.error_detail = detail


@dataclass
class PlaybackTrackers:
    """Mutable history, probing, and overrun trackers for active playback."""

    duration_sec: float | None = None
    recorded_played: bool = False
    radio_row_id: int | None = None
    last_radio_flush: float = 0.0
    last_progress_flush: float = 0.0
    probe_task: asyncio.Task[None] | None = None
    overrun_started_mono: float | None = None


@dataclass
class ActivePlayback:
    """Runtime state of the currently playing input worker and track."""

    program_id: str
    plan: TrackPlan
    worker: InputWorker
    started_mono: float
    trackers: PlaybackTrackers = field(default_factory=PlaybackTrackers)


@dataclass(frozen=True)
class TransitionMode:
    """Policy flags controlling outgoing worker handoff."""

    crossfade: bool = True
    preserve_eof_tail: bool = False


@dataclass
class CrossfadeState:
    """State of an active PCM crossfade between outgoing and current worker."""

    outgoing: InputWorker
    total_frames: int
    offset_frames: int = 0
    started: bool = False
    preserve_eof_tail: bool = False
