import logging
import random
from datetime import datetime
from typing import Any

from app.core_bridge import rc
from app.scheduler import (
    SlotCandidate,
    SlotMatch,
    candidate_to_rc,
    slot_match_to_rc,
)
from app.selector_py import (
    DeckKey,
    PyDeckFallback,
    ShuffleContext,
    ShuffleStrategy,
    UniformShuffleStrategy,
)
from app.vote_bridge import TrackVote, to_rc_vote

LOGGER = logging.getLogger(__name__)
__all__ = [
    "DeckKey",
    "ShuffleContext",
    "ShuffleStrategy",
    "TrackQueueManager",
    "UniformShuffleStrategy",
]


def _rc_choose_slot(
    rust_picker: Any,
    program_id: str,
    match: SlotMatch,
    candidates: list[SlotCandidate],
) -> SlotCandidate | None:
    """Delegate choose_slot_candidate to Rust and return matching Python obj."""
    rc_match = slot_match_to_rc(match)
    rc_cands = [candidate_to_rc(c) for c in candidates]
    picked = rust_picker.choose_slot_candidate(program_id, rc_match, rc_cands)
    if picked is None:
        return None
    return next(
        (c for c in candidates if c.source.id == picked.source.id), None
    )


class TrackQueueManager:
    """Per-program track decks backed by shared Rust core."""

    def __init__(
        self,
        rng: random.Random | None = None,
        strategy: ShuffleStrategy | None = None,
    ) -> None:
        """Initialize manager; uses Rust core unless custom strategy given."""
        eff_rng = rng if rng is not None else random.Random()
        seed = rng.getrandbits(64) if rng is not None else None
        self.rust_picker: Any = (
            rc.TrackQueueManager(seed) if strategy is None else None
        )
        self._py: PyDeckFallback | None = (
            PyDeckFallback(eff_rng, strategy) if strategy is not None else None
        )

    def set_votes(self, votes: list[TrackVote]) -> None:
        """Load global votes into Rust; no-op on custom ShuffleStrategy."""
        if self.rust_picker is not None:
            self.rust_picker.set_votes([to_rc_vote(v) for v in votes])
            return
        LOGGER.debug("Ignoring vote bulk load on custom ShuffleStrategy")

    def apply_vote(self, state: TrackVote, now: datetime | None = None) -> None:
        """Mutate live Rust queues on vote; no-op on custom ShuffleStrategy."""
        if self.rust_picker is not None:
            now_iso = now.isoformat() if now is not None else None
            self.rust_picker.apply_vote(to_rc_vote(state), now_iso)
            return
        LOGGER.debug("Ignoring vote update on custom ShuffleStrategy")

    def apply_votes_bulk(
        self, states: list[TrackVote], now: datetime | None = None
    ) -> None:
        """Mutate live Rust queues for a batch of votes cleanly."""
        if not states:
            return
        if self.rust_picker is not None:
            now_iso = now.isoformat() if now is not None else None
            rc_states = [to_rc_vote(s) for s in states]
            self.rust_picker.apply_votes_bulk(rc_states, now_iso)
            return
        LOGGER.debug("Ignoring bulk vote update on custom ShuffleStrategy")

    def peek(
        self,
        key: DeckKey,
        files: list[str],
        count: int,
        now: datetime | None = None,
    ) -> list[str]:
        """Return up to count upcoming tracks without consuming the deck."""
        if not files or count <= 0:
            return []
        if self.rust_picker is not None:
            if now is not None:
                return list(
                    self.rust_picker.peek_at(
                        key[0], key[1], files, count, now.isoformat()
                    )
                )
            return list(self.rust_picker.peek(key[0], key[1], files, count))
        assert self._py is not None
        return list(self._py.ensure_length(key, files, count)[:count])

    def pick_next(
        self,
        key: DeckKey,
        files: list[str],
        now: datetime | None = None,
    ) -> str | None:
        """Pop and return the next track for (program_id, source_id)."""
        if not files:
            return None
        if self.rust_picker is not None:
            if now is not None:
                return self.rust_picker.pick_next_at(
                    key[0], key[1], files, now.isoformat()
                )
            return self.rust_picker.pick_next(key[0], key[1], files)
        assert self._py is not None
        return self._py.pick_next(key, files)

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
        if self.rust_picker is not None:
            return bool(
                self.rust_picker.move_item(
                    key[0], key[1], files, file_path, indices[0], indices[1]
                )
            )
        assert self._py is not None
        return self._py.move(key, files, file_path, indices)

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
        if self.rust_picker is not None:
            return bool(
                self.rust_picker.remove_item(
                    key[0], key[1], files, file_path, deck_index
                )
            )
        assert self._py is not None
        return self._py.remove(key, files, file_path, deck_index)

    def reshuffle(
        self,
        program_id: str,
        source_id: str | None = None,
        keep_slot: tuple[str, str] | None = None,
    ) -> None:
        """Clear unplayed queues for program (or source) preserving history."""
        if self.rust_picker is not None:
            ks_id, ks_ws = keep_slot if keep_slot else (None, None)
            self.rust_picker.reshuffle(program_id, source_id, ks_id, ks_ws)
            return
        assert self._py is not None
        self._py.reshuffle(program_id, source_id, keep_slot)

    def choose_slot_candidate(
        self,
        program_id: str,
        match: SlotMatch,
        candidates: list[SlotCandidate],
    ) -> SlotCandidate | None:
        """Pick queue candidate or pre-committed random candidate for match."""
        if self.rust_picker is not None:
            return _rc_choose_slot(
                self.rust_picker, program_id, match, candidates
            )
        assert self._py is not None
        return self._py.choose_slot(program_id, match, candidates)

    def clear_slot_choices(
        self,
        program_id: str,
        keep_slot: tuple[str, str] | None = None,
    ) -> None:
        """Clear cached random slot picks for program except keep_slot."""
        if self.rust_picker is not None:
            ks_id, ks_ws = keep_slot if keep_slot else (None, None)
            self.rust_picker.clear_slot_choices(program_id, ks_id, ks_ws)
            return
        assert self._py is not None
        self._py.clear_slot_choices(program_id, keep_slot)

    def clear_all_slot_choices(self) -> None:
        """Clear all pre-committed random slot picks across all programs."""
        if self.rust_picker is not None:
            self.rust_picker.clear_all_slot_choices()
            return
        assert self._py is not None
        self._py.clear_all_slot_choices()
