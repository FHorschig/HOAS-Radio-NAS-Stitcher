from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from app.core_bridge import rc

if TYPE_CHECKING:
    from app.db import Database
    from app.selector import TrackQueueManager


@dataclass(frozen=True)
class TrackVote:
    """Global song vote and decaying hotness state."""

    file_path: str
    vote: Literal[-1, 0, 1] = 0
    like_count: int = 0
    hotness: float = 0.0
    hotness_updated_at: str | None = None
    effective_hotness: float = 0.0
    effective_weight: float = 1.0


def _norm_vote(raw: int) -> Literal[-1, 0, 1]:
    """Normalize raw vote integer into -1, 0, or 1."""
    return -1 if raw < 0 else (1 if raw > 0 else 0)


def to_rc_vote(state: TrackVote) -> Any:
    """Convert TrackVote dataclass to Rust UniFFI TrackVoteState."""
    return rc.TrackVoteState(
        file_path=state.file_path,
        vote=state.vote,
        like_count=state.like_count,
        hotness=state.hotness,
        hotness_updated_at=state.hotness_updated_at,
        effective_hotness=state.effective_hotness,
        effective_weight=state.effective_weight,
    )


def from_rc_vote(raw: Any) -> TrackVote:
    """Convert Rust UniFFI TrackVoteState to Python TrackVote dataclass."""
    return TrackVote(
        file_path=str(raw.file_path),
        vote=_norm_vote(int(raw.vote)),
        like_count=int(raw.like_count),
        hotness=float(raw.hotness),
        hotness_updated_at=raw.hotness_updated_at,
        effective_hotness=float(raw.effective_hotness),
        effective_weight=float(raw.effective_weight),
    )


def compute_vote_transition(
    prev: TrackVote | None,
    file_path: str,
    action_vote: int,
    now_iso: str,
) -> TrackVote:
    """Delegate hotness/like state transition calculation to Rust core."""
    rc_prev = to_rc_vote(prev) if prev is not None else None
    raw = rc.compute_vote_transition(rc_prev, file_path, action_vote, now_iso)
    return from_rc_vote(raw)


def evaluate_vote_state(state: TrackVote, now_iso: str) -> TrackVote:
    """Evaluate decayed effective hotness and weight at now_iso via Rust."""
    return from_rc_vote(rc.evaluate_vote_state(to_rc_vote(state), now_iso))


def compute_vote_level(file_path: str, level: int, now_iso: str) -> TrackVote:
    """Compute fixed rating level (-1, 0, 1..4) TrackVote via Rust core."""
    return from_rc_vote(rc.compute_vote_level(file_path, level, now_iso))


class VoteDeckSync:
    """Keeps TrackQueueManager global votes synced with SQLite writes."""

    def __init__(self, db: Database | None, picker: TrackQueueManager) -> None:
        """Bind optional Database and TrackQueueManager."""
        self._db = db
        self._picker = picker
        self._synced_gen = -1

    def sync_initial(self) -> None:
        """Load persisted global votes once during planner startup."""
        if self._db is None:
            return
        self._synced_gen = self._db.history.votes_gen
        votes = self._db.history.list_votes()
        self._picker.set_votes(votes)

    async def sync_if_stale(self, now_iso: str) -> None:
        """Reload global votes into picker only when votes_gen changed."""
        if self._db is None:
            return
        gen = self._db.history.votes_gen
        if gen == self._synced_gen:
            return
        votes = await self._db.run(self._db.history.list_votes, now_iso)
        await asyncio.to_thread(self._picker.set_votes, votes)
        self._synced_gen = gen

    async def _apply_versioned(
        self, state: TrackVote, now: datetime, gen: int
    ) -> None:
        """Apply vote if sequential, skip if stale, else reload snapshot."""
        if self._db is None or gen <= self._synced_gen:
            return
        if gen == self._synced_gen + 1 and self._db.history.votes_gen == gen:
            await asyncio.to_thread(self._picker.apply_vote, state, now)
            self._synced_gen = gen
            return
        await self.sync_if_stale(now.isoformat())

    async def on_vote_applied(
        self, state: TrackVote, now: datetime, gen: int | None = None
    ) -> None:
        """Apply single vote mutation safely with optional monotonic gen."""
        if self._db is None or gen is None:
            await asyncio.to_thread(self._picker.apply_vote, state, now)
            if self._db is not None:
                self._synced_gen = self._db.history.votes_gen
            return
        await self._apply_versioned(state, now, gen)

    async def _apply_bulk_versioned(
        self, states: list[TrackVote], now: datetime, gen: int
    ) -> None:
        """Apply bulk votes if sequential, skip if stale, else reload."""
        if self._db is None or gen <= self._synced_gen:
            return
        if gen == self._synced_gen + 1 and self._db.history.votes_gen == gen:
            await asyncio.to_thread(self._picker.apply_votes_bulk, states, now)
            self._synced_gen = gen
            return
        await self.sync_if_stale(now.isoformat())

    async def on_votes_bulk_applied(
        self, states: list[TrackVote], now: datetime, gen: int | None = None
    ) -> None:
        """Apply bulk folder rating updates safely with monotonic gen."""
        if not states:
            return
        if self._db is None or gen is None:
            await asyncio.to_thread(self._picker.apply_votes_bulk, states, now)
            if self._db is not None:
                self._synced_gen = self._db.history.votes_gen
            return
        await self._apply_bulk_versioned(states, now, gen)

    async def pick_next(
        self,
        key: tuple[str, str],
        files: list[str],
        now: datetime,
    ) -> str | None:
        """Sync votes if stale and pop the next track at now off-loop."""
        await self.sync_if_stale(now.isoformat())
        return await asyncio.to_thread(
            self._picker.pick_next, key, files, now=now
        )
