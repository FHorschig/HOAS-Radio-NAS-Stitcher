import random

from app.models import SelectionMode
from app.scheduler import SlotCandidate, SlotMatch
from app.selector import ShuffleContext, TrackQueueManager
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
