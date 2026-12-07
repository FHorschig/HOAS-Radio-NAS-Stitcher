import random
from dataclasses import dataclass
from typing import Protocol

from app.scheduler import SlotCandidate, SlotMatch

DeckKey = tuple[str, str]
SlotChoiceKey = tuple[str, str, str]
MAX_SLOT_CHOICES = 256


@dataclass(frozen=True)
class ShuffleContext:
    """Context passed to ShuffleStrategy when building a new deck bag."""

    program_id: str
    source_id: str
    last_track: str | None = None


class ShuffleStrategy(Protocol):
    """Strategy interface for ordering a bag of local NAS tracks."""

    def order_bag(
        self,
        files: list[str],
        ctx: ShuffleContext,
        rng: random.Random,
    ) -> list[str]:
        """Return all files ordered for one playback cycle."""


class UniformShuffleStrategy:
    """Uniform Fisher-Yates shuffle avoiding immediate boundary repeats."""

    def order_bag(
        self,
        files: list[str],
        ctx: ShuffleContext,
        rng: random.Random,
    ) -> list[str]:
        """Shuffle files uniformly while avoiding ctx.last_track first."""
        shuffled = list(files)
        rng.shuffle(shuffled)
        if len(shuffled) > 1 and shuffled[0] == ctx.last_track:
            shuffled.append(shuffled.pop(0))
        return shuffled


def _find_matching_index(
    queue: list[str],
    file_path: str,
    preferred_idx: int,
) -> int | None:
    """Find file_path at preferred_idx or its nearest occurrence in queue."""
    if 0 <= preferred_idx < len(queue) and queue[preferred_idx] == file_path:
        return preferred_idx
    matches = [idx for idx, val in enumerate(queue) if val == file_path]
    if not matches:
        return None
    return min(matches, key=lambda idx: abs(idx - preferred_idx))


def _relocate(queue: list[str], actual: int, to_idx: int) -> bool:
    """Move queue[actual] to clamped to_idx and return True."""
    item = queue.pop(actual)
    target = max(0, min(to_idx, len(queue)))
    queue.insert(target, item)
    return True


def _pick_by_order(
    order: list[str],
    playable: list[SlotCandidate],
) -> SlotCandidate | None:
    """Return the first candidate in order that is present in playable."""
    by_id = {cand.source.id: cand for cand in playable}
    for sid in order:
        if sid in by_id:
            return by_id[sid]
    return None


class TrackQueueManager:
    """Per-program track decks and pre-committed random slot selections."""

    def __init__(
        self,
        rng: random.Random | None = None,
        strategy: ShuffleStrategy | None = None,
    ) -> None:
        """Initialize manager with injectable RNG and shuffle strategy."""
        self._rng = rng if rng is not None else random.Random()
        self._strategy: ShuffleStrategy = (
            strategy if strategy is not None else UniformShuffleStrategy()
        )
        self._queues: dict[DeckKey, list[str]] = {}
        self._last_track: dict[DeckKey, str] = {}
        self._slot_choices: dict[SlotChoiceKey, list[str]] = {}

    def peek(self, key: DeckKey, files: list[str], count: int) -> list[str]:
        """Return up to count upcoming tracks without consuming the deck."""
        if not files or count <= 0:
            return []
        queue = self._ensure_length(key, files, count)
        return list(queue[:count])

    def pick_next(self, key: DeckKey, files: list[str]) -> str | None:
        """Pop and return the next track for (program_id, source_id)."""
        if not files:
            return None
        queue = self._ensure_length(key, files, 1)
        chosen = queue.pop(0)
        self._last_track[key] = chosen
        return chosen

    def _ensure_length(
        self,
        key: DeckKey,
        files: list[str],
        count: int,
    ) -> list[str]:
        """Filter invalid files and extend queue across bags up to count."""
        file_set = set(files)
        queue = [f for f in self._queues.get(key, []) if f in file_set]
        while len(queue) < count:
            last = queue[-1] if queue else self._last_track.get(key)
            ctx = ShuffleContext(key[0], key[1], last)
            queue.extend(self._strategy.order_bag(files, ctx, self._rng))
        self._queues[key] = queue
        return queue

    def move(
        self,
        key: DeckKey,
        files: list[str],
        file_path: str,
        indices: tuple[int, int],
    ) -> bool:
        """Reorder one materialized track by indices=(from_idx, to_idx)."""
        if not files:
            return False
        from_idx, to_idx = indices
        queue = self._ensure_length(key, files, max(from_idx, to_idx) + 2)
        actual = _find_matching_index(queue, file_path, from_idx)
        if actual is None:
            return False
        return _relocate(queue, actual, to_idx)

    def remove(
        self,
        key: DeckKey,
        files: list[str],
        file_path: str,
        deck_index: int,
    ) -> bool:
        """Remove one materialized track occurrence from the upcoming deck."""
        if not files or deck_index < 0:
            return False
        queue = self._ensure_length(key, files, deck_index + 1)
        actual = _find_matching_index(queue, file_path, deck_index)
        if actual is None:
            return False
        queue.pop(actual)
        return True

    def reshuffle(
        self,
        program_id: str,
        source_id: str | None = None,
        keep_slot: tuple[str, str] | None = None,
    ) -> None:
        """Clear unplayed queues for program (or source) preserving history."""
        keys = [
            key
            for key in self._queues
            if key[0] == program_id
            and (source_id is None or key[1] == source_id)
        ]
        for key in keys:
            del self._queues[key]
        if source_id is None:
            self.clear_slot_choices(program_id, keep_slot=keep_slot)

    def choose_slot_candidate(
        self,
        program_id: str,
        match: SlotMatch,
        candidates: list[SlotCandidate],
    ) -> SlotCandidate | None:
        """Pick queue candidate or pre-committed random candidate for match."""
        playable = [cand for cand in candidates if cand.playable]
        if not playable:
            return None
        if match.slot.selection_mode == "queue":
            return playable[0]
        order = self._slot_order(program_id, match)
        chosen = _pick_by_order(order, playable)
        return chosen if chosen is not None else playable[0]

    def _slot_order(self, program_id: str, match: SlotMatch) -> list[str]:
        """Return or generate cached shuffled source_ids order for slot."""
        key = (program_id, match.slot.id, match.window_start.isoformat())
        src_ids = match.slot.source_ids
        cached = self._slot_choices.get(key)
        if cached is not None and set(cached) == set(src_ids):
            return cached
        order = list(src_ids)
        self._rng.shuffle(order)
        self._cache_slot_order(key, order)
        return order

    def _cache_slot_order(
        self,
        key: SlotChoiceKey,
        order: list[str],
    ) -> None:
        """Store shuffled slot order, evicting oldest entry if full."""
        if len(self._slot_choices) >= MAX_SLOT_CHOICES:
            del self._slot_choices[next(iter(self._slot_choices))]
        self._slot_choices[key] = order

    def clear_slot_choices(
        self,
        program_id: str,
        keep_slot: tuple[str, str] | None = None,
    ) -> None:
        """Clear cached random slot picks for program except keep_slot."""
        keep_key = (
            (program_id, keep_slot[0], keep_slot[1]) if keep_slot else None
        )
        stale = [
            key
            for key in self._slot_choices
            if key[0] == program_id and key != keep_key
        ]
        for key in stale:
            del self._slot_choices[key]

    def clear_all_slot_choices(self) -> None:
        """Clear all pre-committed random slot picks across all programs."""
        self._slot_choices.clear()
