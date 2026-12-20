from dataclasses import dataclass, field
from datetime import datetime

from app.engine_state import ManualQueueItem, TrackPlan
from app.models import ProgramDetail, Source
from app.models_upcoming import UpcomingEntry
from app.scheduler import EpisodeInfo, SlotMatch
from app.selector import TrackQueueManager

DEFAULT_TRACK_DURATION_SEC = 210.0
DEFAULT_PODCAST_DURATION_SEC = 900.0
MIN_REMAINING_SEC = 1.0


@dataclass(frozen=True)
class ActiveSnapshot:
    """Point-in-time snapshot of live active playback for projection."""

    plan: TrackPlan
    elapsed_sec: float
    duration_sec: float | None = None
    overrun_elapsed_sec: float = 0.0


@dataclass(frozen=True)
class ProjectionData:
    """Pre-fetched sources, peeked decks, durations, and podcast state."""

    sources: dict[str, Source]
    peeked_decks: dict[str, list[str]]
    durations: dict[str, float | None]
    episodes_by_source: dict[str, list[EpisodeInfo]]
    played_guids: dict[str, set[str]]
    manual_queue: list[ManualQueueItem] = field(default_factory=list)
    consumed_slot_sources: dict[tuple[str, str], set[str]] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class ProjectionRuntime:
    """Point-in-time schedule window, limits, and active playback."""

    now: datetime
    limit: int
    skipped_keys: set[tuple[str, str]]
    active: ActiveSnapshot | None = None
    overrun_cap_sec: float = 3600.0


@dataclass(frozen=True)
class ProjectionInput:
    """All immutable inputs needed to run pure schedule projection."""

    program: ProgramDetail
    picker: TrackQueueManager
    data: ProjectionData
    runtime: ProjectionRuntime

    @property
    def now(self) -> datetime:
        """Return projection anchor timestamp."""
        return self.runtime.now

    @property
    def limit(self) -> int:
        """Return maximum number of upcoming items to project."""
        return self.runtime.limit

    @property
    def skipped_keys(self) -> set[tuple[str, str]]:
        """Return skipped/completed slot occurrence keys."""
        return self.runtime.skipped_keys

    @property
    def active(self) -> ActiveSnapshot | None:
        """Return optional currently active playback snapshot."""
        return self.runtime.active

    @property
    def overrun_cap_sec(self) -> float:
        """Return podcast overrun cap in seconds."""
        return self.runtime.overrun_cap_sec


@dataclass
class SimState:
    """Mutable simulation cursor, played GUIDs, and deck offsets."""

    cursor: datetime
    skipped: set[tuple[str, str]]
    played_guids: dict[str, set[str]]
    deck_offsets: dict[str, int] = field(default_factory=dict)
    consumed_slot_sources: dict[tuple[str, str], set[str]] = field(
        default_factory=dict
    )
    items: list[UpcomingEntry] = field(default_factory=list)


@dataclass(frozen=True)
class EntryContext:
    """Metadata bundled to construct an UpcomingEntry cleanly."""

    starts_at: datetime
    ends_at: datetime | None
    source: Source
    slot_match: SlotMatch | None = None
    on_fallback: bool = False


def file_duration(data: ProjectionData, file_path: str) -> tuple[float, bool]:
    """Return measured track duration or (fallback, estimated=True)."""
    dur = data.durations.get(file_path)
    if dur is not None and dur > 0:
        return dur, False
    return DEFAULT_TRACK_DURATION_SEC, True


def episode_duration(episode: EpisodeInfo) -> tuple[float, bool]:
    """Return RSS episode duration or (fallback, estimated=True)."""
    if episode.duration_sec is not None and episode.duration_sec > 0:
        return episode.duration_sec, False
    return DEFAULT_PODCAST_DURATION_SEC, True


def clamp_end(
    natural_end: datetime,
    boundary: datetime | None,
) -> tuple[datetime, bool]:
    """Clamp natural_end at boundary, returning (ends_at, truncated)."""
    if boundary is not None and boundary < natural_end:
        return boundary, True
    return natural_end, False


def build_entry(
    ctx: EntryContext,
    title: str,
    estimated: bool = False,
    truncated: bool = False,
) -> UpcomingEntry:
    """Construct an UpcomingEntry from EntryContext and timing flags."""
    dur = (
        max(0.0, (ctx.ends_at - ctx.starts_at).total_seconds())
        if ctx.ends_at is not None
        else None
    )
    match = ctx.slot_match
    return UpcomingEntry(
        index=0,
        starts_at=ctx.starts_at.isoformat(),
        ends_at=ctx.ends_at.isoformat() if ctx.ends_at else None,
        duration_sec=dur,
        duration_estimated=estimated,
        truncated=truncated,
        title=title,
        source_id=ctx.source.id,
        source_name=ctx.source.name,
        source_type=ctx.source.type,
        slot_id=match.slot.id if match else None,
        slot_name=match.slot.name if match else None,
        slot_window_start=match.window_start.isoformat() if match else None,
        slot_selection_mode=match.slot.selection_mode if match else None,
        on_fallback=ctx.on_fallback,
        can_skip_slot=match is not None,
    )
