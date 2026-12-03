import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import (
    PodcastAgeFilter,
    PodcastOrder,
    ProgramSlot,
    SelectionMode,
    Source,
)

FALLBACK_PLAY_THRESHOLD_SEC = 30.0


@dataclass(frozen=True)
class EpisodeInfo:
    """Parsed metadata for a single podcast episode."""

    guid: str
    title: str
    url: str
    published_at: datetime | None
    duration_sec: float | None = None


@dataclass(frozen=True)
class SlotMatch:
    """Active scheduled slot instance bound to a specific time window."""

    slot: ProgramSlot
    window_start: datetime
    window_end: datetime
    is_hourly: bool

    @property
    def instance_key(self) -> tuple[str, str]:
        """Return unique identifier for this slot occurrence."""
        return (self.slot.id, self.window_start.isoformat())


@dataclass(frozen=True)
class SlotCandidate:
    """Evaluated source inside a slot with playability info."""

    source: Source
    playable: bool
    episode: EpisodeInfo | None = None


def _day_start(now: datetime) -> datetime:
    """Return local midnight at the start of now's calendar day."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def age_cutoff(
    now: datetime,
    age_filter: PodcastAgeFilter,
) -> datetime | None:
    """Compute inclusive local calendar lower bound for podcast filtering."""
    start = _day_start(now)
    cutoffs: dict[PodcastAgeFilter, datetime | None] = {
        "all": None,
        "today": start,
        "this_week": start - timedelta(days=now.weekday()),
        "this_month": start.replace(day=1),
        "this_year": start.replace(month=1, day=1),
    }
    return cutoffs[age_filter]


def _episode_in_range(
    episode: EpisodeInfo,
    cutoff: datetime | None,
) -> bool:
    """Return True if an episode satisfies the calendar age cutoff."""
    if cutoff is None:
        return True
    if episode.published_at is None:
        return False
    return episode.published_at >= cutoff


def _episode_sort_key(episode: EpisodeInfo) -> float:
    """Return numeric timestamp key for deterministic episode ordering."""
    if episode.published_at is None:
        return 0.0
    return episode.published_at.timestamp()


def filter_podcast_episodes(
    episodes: list[EpisodeInfo],
    age_filter: PodcastAgeFilter,
    order: PodcastOrder,
    played_guids: set[str],
    now: datetime,
) -> list[EpisodeInfo]:
    """Filter unplayed podcast episodes by local calendar range and order."""
    cutoff = age_cutoff(now, age_filter)
    eligible = [
        ep
        for ep in episodes
        if ep.guid not in played_guids and _episode_in_range(ep, cutoff)
    ]
    reverse = order == "newest_first"
    return sorted(eligible, key=_episode_sort_key, reverse=reverse)


def _match_hourly(slot: ProgramSlot, now: datetime) -> SlotMatch | None:
    """Match a repeat_hourly slot against the current clock hour."""
    start_in_hour = slot.start_minute % 60
    duration = slot.end_minute - slot.start_minute
    end_in_hour = start_in_hour + duration
    if not start_in_hour <= now.minute < end_in_hour:
        return None
    hour_start = now.replace(minute=0, second=0, microsecond=0)
    win_start = hour_start + timedelta(minutes=start_in_hour)
    return SlotMatch(
        slot=slot,
        window_start=win_start,
        window_end=win_start + timedelta(minutes=duration),
        is_hourly=True,
    )


def _match_daily(slot: ProgramSlot, now: datetime) -> SlotMatch | None:
    """Match a regular daily slot against current minute of day."""
    minute_of_day = now.hour * 60 + now.minute
    if not slot.start_minute <= minute_of_day < slot.end_minute:
        return None
    midnight = _day_start(now)
    return SlotMatch(
        slot=slot,
        window_start=midnight + timedelta(minutes=slot.start_minute),
        window_end=midnight + timedelta(minutes=slot.end_minute),
        is_hourly=False,
    )


def match_slot(slot: ProgramSlot, now: datetime) -> SlotMatch | None:
    """Return a SlotMatch if slot is enabled and active at now."""
    if not slot.enabled or now.weekday() not in slot.weekdays:
        return None
    if slot.repeat_hourly:
        return _match_hourly(slot, now)
    return _match_daily(slot, now)


def _precedence_key(item: SlotMatch) -> tuple[int, int, str]:
    """Order daily slots before repeat_hourly, breaking ties by sort_order."""
    return (1 if item.is_hourly else 0, item.slot.sort_order, item.slot.id)


def matching_slots(
    slots: list[ProgramSlot],
    now: datetime,
) -> list[SlotMatch]:
    """Return all enabled slots active at now, ordered by precedence."""
    matches = [m for slot in slots if (m := match_slot(slot, now)) is not None]
    return sorted(matches, key=_precedence_key)


def active_slot_matches(
    slots: list[ProgramSlot],
    now: datetime,
    skipped_keys: set[tuple[str, str]],
) -> list[SlotMatch]:
    """Return active slot matches excluding skipped or completed instances."""
    return [
        match
        for match in matching_slots(slots, now)
        if match.instance_key not in skipped_keys
    ]


def select_slot_candidate(
    candidates: list[SlotCandidate],
    mode: SelectionMode,
    rng: random.Random | None = None,
) -> SlotCandidate | None:
    """Select one playable candidate using queue order or uniform random."""
    playable = [cand for cand in candidates if cand.playable]
    if not playable:
        return None
    if mode == "queue":
        return playable[0]
    picker = rng if rng is not None else random.Random()
    return picker.choice(playable)


def should_record_played(
    elapsed_sec: float,
    duration_sec: float | None,
    clean_eof: bool,
) -> bool:
    """Apply the unified first-third rule (30 s fallback if unknown)."""
    if clean_eof:
        return True
    threshold = (
        duration_sec / 3.0
        if duration_sec is not None and duration_sec > 0
        else FALLBACK_PLAY_THRESHOLD_SEC
    )
    return elapsed_sec >= threshold
