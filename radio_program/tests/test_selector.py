import logging
import random
from pathlib import Path

import pytest

from app.db import Database
from app.models import SelectionMode
from app.models_api import VoteRequest
from app.scheduler import SlotCandidate, SlotMatch
from app.selector import ShuffleContext, TrackQueueManager
from app.vote_bridge import TrackVote, VoteDeckSync
from tests.helpers import berlin_dt, make_slot, make_source

PEEK_COUNT = 30
DECK_PROGRAM_A = "prog_a"
DECK_PROGRAM_B = "prog_b"
SOURCE_ID = "nas_1"
SEED_VAL = 123
FIVE_ITEMS = 5
MOVE_FROM = 2
MOVE_TO_START = 0
MOVE_PAST_END = 9
SHIFTED_HINT = 3
TARGET_ONE = 1
POOL_EIGHT = 8
POOL_TEN = 10
DRAW_CYCLES = 120
HOT_MIN_MULT = 2.0
MAX_DISLIKED_SEEN = 20
HEAD_THREE = 3
HOT_THREE = 3.0
WEIGHT_BOOST = 3.5
NOW_ISO = "2026-12-01T12:00:00+00:00"


class _ReverseStrategy:
    """Deterministic reverse-sorted test ShuffleStrategy."""

    def order_bag(
        self,
        files: list[str],
        _ctx: ShuffleContext,
        _rng: random.Random,
    ) -> list[str]:
        """Return files sorted descending cleanly."""
        return sorted(files, reverse=True)


def test_peek_and_pick_consistency_across_bags() -> None:
    """peek(30) matches 30 pick_next calls with zero boundary repeats."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    files = ["a.mp3", "b.mp3", "c.mp3"]
    key = (DECK_PROGRAM_A, SOURCE_ID)
    preview = mgr.peek(key, files, PEEK_COUNT)
    assert len(preview) == PEEK_COUNT
    assert all(preview[i] != preview[i + 1] for i in range(len(preview) - 1))
    popped = [mgr.pick_next(key, files) for _ in range(PEEK_COUNT)]
    assert popped == preview


def test_per_program_isolation_and_custom_strategy() -> None:
    """Different programs hold separate decks and accept custom strategies."""
    mgr = TrackQueueManager(
        rng=random.Random(SEED_VAL),
        strategy=_ReverseStrategy(),  # type: ignore[arg-type]
    )
    files = ["a.mp3", "b.mp3", "c.mp3"]
    assert mgr.peek((DECK_PROGRAM_A, SOURCE_ID), files, 2) == [
        "c.mp3",
        "b.mp3",
    ]
    assert mgr.pick_next((DECK_PROGRAM_A, SOURCE_ID), files) == "c.mp3"
    assert mgr.pick_next((DECK_PROGRAM_B, SOURCE_ID), files) == "c.mp3"


def test_move_and_stale_index_reconciliation() -> None:
    """Move reorders queue cleanly and handles missing/shifted indices."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    files = ["t1.mp3", "t2.mp3", "t3.mp3", "t4.mp3"]
    key = (DECK_PROGRAM_A, SOURCE_ID)
    initial = mgr.peek(key, files, FIVE_ITEMS)
    promoted = initial[MOVE_FROM]
    assert mgr.move(key, files, promoted, (MOVE_FROM, MOVE_TO_START))
    assert mgr.peek(key, files, FIVE_ITEMS)[0] == promoted
    assert mgr.move(key, files, promoted, (MOVE_TO_START, MOVE_PAST_END))
    assert not mgr.move(key, files, "missing.mp3", (MOVE_TO_START, TARGET_ONE))
    first_item = mgr.peek(key, files, TARGET_ONE)[0]
    assert mgr.move(key, files, first_item, (SHIFTED_HINT, TARGET_ONE))


def test_remove_and_reshuffle_preserves_last_track() -> None:
    """Remove deletes queued entry; reshuffle keeps non-repeat guard."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    files = ["t1.mp3", "t2.mp3", "t3.mp3", "t4.mp3"]
    key = (DECK_PROGRAM_A, SOURCE_ID)
    cur = mgr.peek(key, files, FIVE_ITEMS)
    assert mgr.remove(key, files, cur[0], 0)
    assert not mgr.remove(key, files, "missing.mp3", 0)
    last_played = mgr.pick_next(key, files)
    mgr.reshuffle(DECK_PROGRAM_A, SOURCE_ID)
    assert mgr.peek(key, files, TARGET_ONE)[0] != last_played


def _build_random_match() -> tuple[SlotMatch, list[SlotCandidate]]:
    """Create random-selection SlotMatch and three playable candidates."""
    win = berlin_dt(2026, 3, 2, 12, 0)
    slot = make_slot("slot_r", 12 * 60, 12 * 60 + 15, ["s1", "s2", "s3"])
    mode: SelectionMode = "random"
    slot = slot.model_copy(update={"selection_mode": mode})
    cands = [
        SlotCandidate(make_source(sid), True) for sid in ("s1", "s2", "s3")
    ]
    return SlotMatch(slot, win, win, is_hourly=False), cands


def test_precommitted_random_slot_and_fallback() -> None:
    """Random slot order is pre-committed and falls back when unplayable."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    match, cands = _build_random_match()
    first = mgr.choose_slot_candidate(DECK_PROGRAM_A, match, cands)
    second = mgr.choose_slot_candidate(DECK_PROGRAM_A, match, cands)
    assert first is not None and second is not None
    assert first.source.id == second.source.id
    degraded = [
        SlotCandidate(c.source, c.source.id != first.source.id) for c in cands
    ]
    fb_a = mgr.choose_slot_candidate(DECK_PROGRAM_A, match, degraded)
    fb_b = mgr.choose_slot_candidate(DECK_PROGRAM_A, match, degraded)
    assert fb_a is not None and fb_b is not None
    assert fb_a.source.id == fb_b.source.id != first.source.id
    mgr.clear_slot_choices(DECK_PROGRAM_A)


def test_weighted_hotness_distribution_and_disliked_turn() -> None:
    """Liked tracks play more evenly; disliked waits for exhaustion."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    files = [f"s{i}.mp3" for i in range(POOL_EIGHT)]
    hot = TrackVote(
        "s0.mp3", 1, HEAD_THREE, HOT_THREE, NOW_ISO, HOT_THREE, WEIGHT_BOOST
    )
    disliked = TrackVote("s7.mp3", -1, 0, 0.0, None, 0.0, 0.0)
    mgr.set_votes([hot, disliked])
    now = berlin_dt(2026, 12, 1, 12, 0)
    picked = [
        mgr.pick_next((DECK_PROGRAM_A, SOURCE_ID), files, now=now)
        for _ in range(DRAW_CYCLES)
    ]
    assert all(picked[i] != picked[i + 1] for i in range(len(picked) - 1))
    neutral_avg = sum(picked.count(f"s{i}.mp3") for i in range(1, 7)) / 6.0
    assert picked.count("s0.mp3") > neutral_avg * HOT_MIN_MULT
    assert picked.count("s7.mp3") < MAX_DISLIKED_SEEN


def test_apply_vote_live_strips_disliked() -> None:
    """apply_vote(-1) strips disliked track from buffered tail without gaps."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    files = [f"s{i}.mp3" for i in range(POOL_TEN)]
    key = (DECK_PROGRAM_A, SOURCE_ID)
    before = mgr.peek(key, files, PEEK_COUNT)
    target_dis = before[FIVE_ITEMS]
    mgr.apply_vote(TrackVote(target_dis, -1))
    after_dis = mgr.peek(key, files, PEEK_COUNT - HEAD_THREE)
    assert target_dis not in after_dis
    assert all(
        after_dis[i] != after_dis[i + 1] for i in range(len(after_dis) - 1)
    )


def test_apply_vote_live_boosts_liked_tail() -> None:
    """apply_vote(+1) preserves top 3 head items and boosts liked track."""
    mgr = TrackQueueManager(rng=random.Random(SEED_VAL))
    files = [f"s{i}.mp3" for i in range(POOL_TEN)]
    key = (DECK_PROGRAM_A, SOURCE_ID)
    before = mgr.peek(key, files, PEEK_COUNT)
    target_hot = before[POOL_EIGHT]
    hot = TrackVote(
        target_hot, 1, HEAD_THREE, HOT_THREE, NOW_ISO, HOT_THREE, WEIGHT_BOOST
    )
    mgr.apply_vote(hot, berlin_dt(2026, 12, 1, 12, 0))
    after_hot = mgr.peek(key, files, PEEK_COUNT)
    assert after_hot[:HEAD_THREE] == before[:HEAD_THREE]
    assert after_hot.count(target_hot) > before.count(target_hot)


async def test_vote_deck_sync_async_apply_and_pick(tmp_path: Path) -> None:
    """VoteDeckSync offloads apply_vote and pick_next via asyncio.to_thread."""
    db = Database(tmp_path / "sync.db")
    picker = TrackQueueManager(rng=random.Random(SEED_VAL))
    sync = VoteDeckSync(db, picker)
    sync.sync_initial()
    files = [f"s{i}.mp3" for i in range(POOL_TEN)]
    now = berlin_dt(2026, 12, 1, 12, 0)
    req = VoteRequest(file_path="s0.mp3", source_id="nas_default", vote=1)
    state = db.history.upsert_vote(req, now.isoformat())
    await sync.on_vote_applied(state, now)
    picked = await sync.pick_next(
        ("standardprogramm", "nas_default"), files, now
    )
    assert picked in files
    assert any(
        picker.peek(("standardprogramm", "nas_default"), files, PEEK_COUNT)
    )


def test_py_fallback_logs_and_ignores_votes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Custom ShuffleStrategy fallback logs vote updates cleanly."""
    mgr = TrackQueueManager(
        rng=random.Random(SEED_VAL),
        strategy=_ReverseStrategy(),  # type: ignore[arg-type]
    )
    caplog.set_level(logging.DEBUG, logger="app.selector")
    vote = TrackVote("a.mp3", 1)
    mgr.set_votes([vote])
    mgr.apply_vote(vote)
    assert "ShuffleStrategy" in caplog.text


class _SpyPicker:
    """Minimal TrackQueueManager double recording set_votes and apply_vote."""

    def __init__(self) -> None:
        self.applied: list[int] = []
        self.snapshots: list[dict[str, int]] = []

    def set_votes(self, votes: list[TrackVote]) -> None:
        """Record full vote snapshot like counts."""
        self.snapshots.append({v.file_path: v.like_count for v in votes})

    def apply_vote(self, state: TrackVote, _now: object = None) -> None:
        """Record incremental vote like_count."""
        self.applied.append(state.like_count)

    def pick_next(
        self, _key: object, files: list[str], now: object = None
    ) -> str | None:
        """Stub pick_next unused in sync unit test."""
        del now
        return files[0] if files else None


async def test_vote_deck_sync_ignores_stale_generation(tmp_path: Path) -> None:
    """Late stale generation delivery does not overwrite newer picker vote."""
    db = Database(tmp_path / "vote_race1.db")
    spy = _SpyPicker()
    sync = VoteDeckSync(db, spy)  # type: ignore[arg-type]
    sync.sync_initial()
    now = berlin_dt(2026, 12, 1, 12, 0)
    req = VoteRequest(file_path="s0.mp3", source_id="nas_default", vote=1)
    st1, gen1 = db.history.upsert_vote_versioned(req, now.isoformat())
    st2, gen2 = db.history.upsert_vote_versioned(req, now.isoformat())
    await sync.on_vote_applied(st2, now, gen2)
    await sync.on_vote_applied(st1, now, gen1)
    assert spy.snapshots[-1]["s0.mp3"] == gen2 and not spy.applied


async def test_vote_deck_sync_reloads_when_db_ahead(tmp_path: Path) -> None:
    """When DB votes_gen already jumped ahead, gen1 reloads latest state."""
    db = Database(tmp_path / "vote_race2.db")
    spy = _SpyPicker()
    sync = VoteDeckSync(db, spy)  # type: ignore[arg-type]
    sync.sync_initial()
    now = berlin_dt(2026, 12, 1, 12, 0)
    req = VoteRequest(file_path="s0.mp3", source_id="nas_default", vote=1)
    st1, gen1 = db.history.upsert_vote_versioned(req, now.isoformat())
    st2, gen2 = db.history.upsert_vote_versioned(req, now.isoformat())
    await sync.on_vote_applied(st1, now, gen1)
    await sync.on_vote_applied(st2, now, gen2)
    assert spy.snapshots[-1]["s0.mp3"] == gen2 and not spy.applied
