import random

from app.projector_time import next_slot_start
from app.scheduler import (
    EpisodeInfo,
    SlotCandidate,
    active_slot_matches,
    filter_podcast_episodes,
    matching_slots,
    select_slot_candidate,
    should_record_played,
)
from tests.helpers import berlin_dt, make_hourly_slot, make_slot, make_source

KNOWN_DURATION = 90.0
BEFORE_THIRD = 29.0
AT_THIRD = 30.0
BEFORE_FALLBACK = 29.0
AT_FALLBACK = 30.0
MIN_7_55 = 7 * 60 + 55
MIN_8_00 = 8 * 60
MIN_8_05 = 8 * 60 + 5
MIN_8_30 = 8 * 60 + 30
MIN_10_55 = 10 * 60 + 55
MIN_0_00 = 0
MIN_0_10 = 10
EXPECTED_TWO = 2
EXPECTED_YEAR = 2026
EXPECTED_MONTH = 3
EXPECTED_DAY_NEXT = 3
EXPECTED_HOUR_7 = 7
EXPECTED_MIN_55 = 55


def test_daily_precedence_over_repeat_hourly() -> None:
    """Daily non-repeating slot must take precedence over repeat_hourly."""
    hourly = make_slot("hourly", MIN_0_00, MIN_0_10, ["s1"], repeat_hourly=True)
    daily = make_slot("daily", MIN_8_00, MIN_8_30, ["s2"], repeat_hourly=False)
    now = berlin_dt(2026, 3, 2, 8, 5)
    matches = matching_slots([hourly, daily], now)
    assert [m.slot.id for m in matches] == ["daily", "hourly"]


def test_repeat_hourly_matches_every_hour_and_skips_completed() -> None:
    """Hourly slot matches each hour window and respects skipped keys."""
    hourly = make_slot("news", MIN_0_00, MIN_0_10, ["s1"], repeat_hourly=True)
    now_09 = berlin_dt(2026, 3, 2, 9, 4)
    now_10 = berlin_dt(2026, 3, 2, 10, 4)
    m09 = active_slot_matches([hourly], now_09, set())
    assert len(m09) == 1
    skipped = {m09[0].instance_key}
    assert active_slot_matches([hourly], now_09, skipped) == []
    assert len(active_slot_matches([hourly], now_10, skipped)) == 1


def test_hourly_repeat_until_and_next_slot_start() -> None:
    """Hourly slot respects repeat_until_minute across hour boundaries."""
    slot = make_hourly_slot("cross", MIN_7_55, MIN_8_05, ["s1"], MIN_10_55)
    assert matching_slots([slot], berlin_dt(2026, 3, 2, 6, 58)) == []
    assert len(matching_slots([slot], berlin_dt(2026, 3, 2, 7, 58))) == 1
    assert len(matching_slots([slot], berlin_dt(2026, 3, 2, 8, 2))) == 1
    assert len(matching_slots([slot], berlin_dt(2026, 3, 2, 11, 2))) == 1
    assert matching_slots([slot], berlin_dt(2026, 3, 2, 11, 5)) == []
    assert matching_slots([slot], berlin_dt(2026, 3, 2, 11, 58)) == []
    nxt = next_slot_start(slot, berlin_dt(2026, 3, 2, 10, 56), set())
    assert nxt == berlin_dt(
        EXPECTED_YEAR,
        EXPECTED_MONTH,
        EXPECTED_DAY_NEXT,
        EXPECTED_HOUR_7,
        EXPECTED_MIN_55,
    )


def test_podcast_filters_and_ordering() -> None:
    """Filter unplayed episodes by calendar boundaries and sort order."""
    now = berlin_dt(2026, 3, 4, 12, 0)
    eps = [
        EpisodeInfo(
            "g1", "Today Old", "https://a/1.mp3", berlin_dt(2026, 3, 4, 6, 0)
        ),
        EpisodeInfo(
            "g2", "Today New", "https://a/2.mp3", berlin_dt(2026, 3, 4, 9, 0)
        ),
        EpisodeInfo(
            "g3", "This Week", "https://a/3.mp3", berlin_dt(2026, 3, 2, 8, 0)
        ),
        EpisodeInfo(
            "g4", "Last Year", "https://a/4.mp3", berlin_dt(2025, 12, 1, 8, 0)
        ),
    ]
    today = filter_podcast_episodes(eps, "today", "oldest_first", {"g1"}, now)
    assert [e.guid for e in today] == ["g2"]
    week = filter_podcast_episodes(eps, "this_week", "newest_first", set(), now)
    assert len(week) == EXPECTED_TWO + 1
    assert week[0].guid == "g2"


def test_queue_and_random_candidate_selection() -> None:
    """Queue picks first playable; random picks only from playable items."""
    cands = [
        SlotCandidate(make_source("empty"), playable=False),
        SlotCandidate(make_source("first_ok"), playable=True),
        SlotCandidate(make_source("second_ok"), playable=True),
    ]
    chosen_q = select_slot_candidate(cands, "queue")
    assert chosen_q is not None and chosen_q.source.id == "first_ok"
    chosen_r = select_slot_candidate(cands, "random", random.Random(42))
    assert chosen_r is not None and chosen_r.source.id in {
        "first_ok",
        "second_ok",
    }


def test_first_third_rule_and_unknown_duration_fallback() -> None:
    """Verify 1/3 rule, 30 s unknown fallback, and clean EOF override."""
    assert not should_record_played(BEFORE_THIRD, KNOWN_DURATION, False)
    assert should_record_played(AT_THIRD, KNOWN_DURATION, False)
    assert not should_record_played(BEFORE_FALLBACK, None, False)
    assert should_record_played(AT_FALLBACK, None, False)
    assert should_record_played(1.0, KNOWN_DURATION, True)
