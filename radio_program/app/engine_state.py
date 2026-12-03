import asyncio
import random
from dataclasses import dataclass, field

from app.engine_proc import InputWorker
from app.models import Source
from app.scheduler import EpisodeInfo, SlotMatch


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
class EngineConfig:
    """Configurable timing constants for StreamEngine."""

    tick_sec: float = 0.1
    watchdog_sec: float = 12.0
    idle_shutdown_sec: float = 15.0
    drift_clamp_sec: float = 0.5
    retries: RetryConfig = RetryConfig()


@dataclass(frozen=True)
class TrackDetails:
    """Optional track/episode/slot metadata attached to a TrackPlan."""

    file_path: str | None = None
    episode: EpisodeInfo | None = None
    slot_match: SlotMatch | None = None
    on_fallback: bool = False
    duration_sec: float | None = None


@dataclass(frozen=True)
class TrackPlan:
    """Concrete playable item selected by PlaybackPlanner."""

    source: Source
    media_target: str
    is_http: bool
    title: str
    details: TrackDetails = TrackDetails()


@dataclass
class PlaybackTrackers:
    """Mutable history, probing, and overrun trackers for active playback."""

    duration_sec: float | None = None
    recorded_played: bool = False
    radio_row_id: int | None = None
    last_radio_flush: float = 0.0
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


@dataclass
class CrossfadeState:
    """State of an active PCM crossfade between outgoing and current worker."""

    outgoing: InputWorker
    total_frames: int
    offset_frames: int = 0


class ShuffledTrackPicker:
    """Shuffles NAS tracks per folder without repeating last track on loop."""

    def __init__(self, rng: random.Random | None = None) -> None:
        """Initialize picker with optional seeded RNG for tests."""
        self._rng = rng if rng is not None else random.Random()
        self._queues: dict[str, list[str]] = {}
        self._last_track: dict[str, str] = {}

    def pick_next(self, source_id: str, files: list[str]) -> str | None:
        """Pop the next shuffled track for source_id, refilling when empty."""
        if not files:
            return None
        queue = self._active_queue(source_id, files)
        chosen = queue.pop(0)
        self._queues[source_id] = queue
        self._last_track[source_id] = chosen
        return chosen

    def _active_queue(self, source_id: str, files: list[str]) -> list[str]:
        """Return non-empty valid shuffled queue for source_id."""
        file_set = set(files)
        queue = [f for f in self._queues.get(source_id, []) if f in file_set]
        return queue if queue else self._build_shuffled(source_id, files)

    def _build_shuffled(self, source_id: str, files: list[str]) -> list[str]:
        """Shuffle files while avoiding immediate repeat of last played."""
        shuffled = list(files)
        self._rng.shuffle(shuffled)
        last = self._last_track.get(source_id)
        if len(shuffled) > 1 and shuffled[0] == last:
            shuffled.append(shuffled.pop(0))
        return shuffled
