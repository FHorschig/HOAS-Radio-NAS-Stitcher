import random
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from app.core_bridge import (
    from_rc_slot,
    parse_iso_dt,
    rc,
    to_rc_age,
    to_rc_order,
    to_rc_slot,
    to_rc_source,
)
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


def episode_to_rc(ep: EpisodeInfo) -> Any:
    """Convert EpisodeInfo to Rust UniFFI EpisodeInfo record."""
    pub_iso = ep.published_at.isoformat() if ep.published_at else None
    return rc.EpisodeInfo(
        guid=ep.guid,
        title=ep.title,
        url=ep.url,
        published_at=pub_iso,
        duration_sec=ep.duration_sec,
    )


def episode_from_rc(ep: Any, tz: tzinfo | None = None) -> EpisodeInfo:
    """Convert Rust UniFFI EpisodeInfo to Python EpisodeInfo."""
    return EpisodeInfo(
        guid=str(ep.guid),
        title=str(ep.title),
        url=str(ep.url),
        published_at=parse_iso_dt(ep.published_at, tz),
        duration_sec=ep.duration_sec,
    )


def slot_match_to_rc(match: SlotMatch) -> Any:
    """Convert Python SlotMatch to Rust UniFFI SlotMatch record."""
    return rc.SlotMatch(
        slot=to_rc_slot(match.slot),
        window_start=match.window_start.isoformat(),
        window_end=match.window_end.isoformat(),
        is_hourly=match.is_hourly,
    )


def slot_match_from_rc(item: Any, tz: tzinfo | None = None) -> SlotMatch:
    """Convert Rust UniFFI SlotMatch to Python SlotMatch preserving tz."""
    ws = parse_iso_dt(item.window_start, tz)
    we = parse_iso_dt(item.window_end, tz)
    assert ws is not None and we is not None
    return SlotMatch(
        slot=from_rc_slot(item.slot),
        window_start=ws,
        window_end=we,
        is_hourly=bool(item.is_hourly),
    )


def candidate_to_rc(cand: SlotCandidate) -> Any:
    """Convert Python SlotCandidate to Rust UniFFI SlotCandidate record."""
    ep = episode_to_rc(cand.episode) if cand.episode is not None else None
    return rc.SlotCandidate(
        source=to_rc_source(cand.source),
        playable=cand.playable,
        episode=ep,
    )


def age_cutoff(
    now: datetime,
    age_filter: PodcastAgeFilter,
) -> datetime | None:
    """Compute inclusive local calendar lower bound via shared Rust core."""
    iso = rc.age_cutoff_iso(now.isoformat(), to_rc_age(age_filter))
    return parse_iso_dt(iso, now.tzinfo)


def filter_podcast_episodes(
    episodes: list[EpisodeInfo],
    age_filter: PodcastAgeFilter,
    order: PodcastOrder,
    played_guids: set[str],
    now: datetime,
) -> list[EpisodeInfo]:
    """Filter and sort unplayed podcast episodes via shared Rust core."""
    rc_eps = [episode_to_rc(ep) for ep in episodes]
    res = rc.filter_podcast_episodes(
        rc_eps,
        to_rc_age(age_filter),
        to_rc_order(order),
        list(played_guids),
        now.isoformat(),
    )
    return [episode_from_rc(ep, now.tzinfo) for ep in res]


def filter_content_episodes(
    episodes: list[EpisodeInfo],
    source: Source,
    played_guids: set[str],
    now: datetime,
) -> list[EpisodeInfo]:
    """Filter episodes for a root Source or Podcast Content via Rust core."""
    rc_eps = [episode_to_rc(ep) for ep in episodes]
    res = rc.filter_content_episodes(
        rc_eps, to_rc_source(source), list(played_guids), now.isoformat()
    )
    return [episode_from_rc(ep, now.tzinfo) for ep in res]


def match_slot(slot: ProgramSlot, now: datetime) -> SlotMatch | None:
    """Return a SlotMatch if slot is enabled and active at now."""
    matches = matching_slots([slot], now)
    return matches[0] if matches else None


def matching_slots(
    slots: list[ProgramSlot],
    now: datetime,
) -> list[SlotMatch]:
    """Return all enabled slots active at now via shared Rust core."""
    rc_slots = [to_rc_slot(slot) for slot in slots]
    raw = rc.matching_slots(rc_slots, now.isoformat())
    return [slot_match_from_rc(item, now.tzinfo) for item in raw]


def active_slot_matches(
    slots: list[ProgramSlot],
    now: datetime,
    skipped_keys: set[tuple[str, str]],
) -> list[SlotMatch]:
    """Return active slot matches excluding skipped keys via Rust core."""
    rc_slots = [to_rc_slot(slot) for slot in slots]
    rc_skipped = [
        rc.SlotInstanceKey(slot_id=sid, window_start=ws)
        for sid, ws in skipped_keys
    ]
    raw = rc.active_slot_matches(rc_slots, now.isoformat(), rc_skipped)
    return [slot_match_from_rc(item, now.tzinfo) for item in raw]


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
    """Apply the unified first-third rule via shared Rust core."""
    return bool(rc.should_record_played(elapsed_sec, duration_sec, clean_eof))
