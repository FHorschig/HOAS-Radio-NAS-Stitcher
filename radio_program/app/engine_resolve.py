import random
from dataclasses import dataclass, field
from datetime import datetime

from app.db import Database
from app.engine_plan_builder import TrackPlanBuilder
from app.engine_state import ShuffledTrackPicker, TrackPlan
from app.models import ProgramDetail, Source
from app.scheduler import (
    SlotCandidate,
    SlotMatch,
    active_slot_matches,
    select_slot_candidate,
)
from app.sources import SourceResolver
from app.sources_rss import RssFetchError


@dataclass(frozen=True)
class PlanOutcome:
    """Result of resolving what should play next for a program."""

    plan: TrackPlan | None = None
    completed_slot_key: tuple[str, str] | None = None
    status_note_code: str | None = None
    error_code: str | None = None
    error_detail: str | None = None


@dataclass
class _SlotEvalState:
    """Internal accumulator while evaluating sources in a slot."""

    candidates: list[SlotCandidate] = field(default_factory=list)
    had_error: bool = False
    error_code: str | None = None
    error_detail: str | None = None

    def record_error(self, code: str | None, detail: str | None) -> None:
        """Record a source evaluation or startup error."""
        self.had_error = True
        self.error_code = code
        self.error_detail = detail


class PlaybackPlanner:
    """Resolves scheduled slots, default music, and fallback tracks."""

    def __init__(
        self,
        db: Database,
        resolver: SourceResolver,
        rng: random.Random | None = None,
    ) -> None:
        """Initialize planner with database, source resolver, and RNG."""
        self._db = db
        self._resolver = resolver
        self._rng = rng if rng is not None else random.Random()
        self.picker = ShuffledTrackPicker(self._rng)
        self._builder = TrackPlanBuilder(resolver, self.picker)

    async def resolve_next(
        self,
        program: ProgramDetail,
        now: datetime,
        skipped_keys: set[tuple[str, str]],
        failed_sources: set[str],
    ) -> PlanOutcome:
        """Choose the next TrackPlan from active slots, default, or fallback."""
        matches = active_slot_matches(program.slots, now, skipped_keys)
        if matches:
            outcome = await self._resolve_slot(
                program, matches[0], now, failed_sources
            )
            if outcome.plan is not None or outcome.error_code is not None:
                return outcome
            return await self._resolve_default_with_note(program, outcome)
        return await self.resolve_default_or_fallback(program, failed_sources)

    async def _resolve_default_with_note(
        self,
        program: ProgramDetail,
        slot_outcome: PlanOutcome,
    ) -> PlanOutcome:
        """Play default source while preserving a clean-0-match slot note."""
        default_out = await self.resolve_default_or_fallback(program, set())
        return PlanOutcome(
            plan=default_out.plan,
            completed_slot_key=slot_outcome.completed_slot_key,
            status_note_code=slot_outcome.status_note_code,
            error_code=default_out.error_code,
            error_detail=default_out.error_detail,
        )

    async def _resolve_slot(
        self,
        program: ProgramDetail,
        match: SlotMatch,
        now: datetime,
        failed_sources: set[str],
    ) -> PlanOutcome:
        """Resolve one scheduled slot across its multi-source collection."""
        state = await self._evaluate_slot_sources(
            program.id, match, now, failed_sources
        )
        return await self._pick_slot_plan(program, match, state, failed_sources)

    async def _evaluate_slot_sources(
        self,
        program_id: str,
        match: SlotMatch,
        now: datetime,
        failed_sources: set[str],
    ) -> _SlotEvalState:
        """Check playability of every non-failed source in a slot."""
        state = _SlotEvalState()
        for src_id in match.slot.source_ids:
            if src_id in failed_sources:
                state.had_error = True
                continue
            source = await self._db.run(self._db.get_source, src_id)
            if source is not None:
                await self._append_candidate(program_id, source, now, state)
        return state

    async def _append_candidate(
        self,
        program_id: str,
        source: Source,
        now: datetime,
        state: _SlotEvalState,
    ) -> None:
        """Evaluate one source and append its SlotCandidate to state."""
        if source.type == "podcast":
            await self._eval_podcast(program_id, source, now, state)
            return
        if source.type == "file":
            files = await self._builder.list_files_safe(source)
            state.candidates.append(SlotCandidate(source, bool(files)))
            return
        state.candidates.append(SlotCandidate(source, True))

    async def _eval_podcast(
        self,
        program_id: str,
        source: Source,
        now: datetime,
        state: _SlotEvalState,
    ) -> None:
        """Evaluate a podcast source against played GUIDs and date filter."""
        try:
            cand = await self._fetch_podcast_candidate(program_id, source, now)
        except RssFetchError as exc:
            state.record_error(exc.code, exc.detail)
            cand = SlotCandidate(source, False)
        state.candidates.append(cand)

    async def _fetch_podcast_candidate(
        self,
        program_id: str,
        source: Source,
        now: datetime,
    ) -> SlotCandidate:
        """Fetch eligible episodes and wrap the top episode as a candidate."""
        played = await self._db.run(
            self._db.history.get_played_guids, program_id, source.id
        )
        eps = await self._resolver.get_eligible_episodes(source, played, now)
        return SlotCandidate(source, bool(eps), eps[0] if eps else None)

    async def _pick_slot_plan(
        self,
        program: ProgramDetail,
        match: SlotMatch,
        state: _SlotEvalState,
        failed_sources: set[str],
    ) -> PlanOutcome:
        """Pick one playable candidate or handle clean 0-match / fallback."""
        remaining = list(state.candidates)
        while chosen := select_slot_candidate(
            remaining, match.slot.selection_mode, self._rng
        ):
            plan, err = await self._builder.build(chosen, match, False)
            if plan is not None:
                return PlanOutcome(plan=plan)
            state.record_error(err[0], err[1])
            failed_sources.add(chosen.source.id)
            remaining = [
                c for c in remaining if c.source.id != chosen.source.id
            ]
        return await self._no_slot_candidate(program, match, state)

    async def _no_slot_candidate(
        self,
        program: ProgramDetail,
        match: SlotMatch,
        state: _SlotEvalState,
    ) -> PlanOutcome:
        """Decide between clean 0-match completion and fallback on error."""
        if not state.had_error:
            return PlanOutcome(
                completed_slot_key=match.instance_key,
                status_note_code="no_eligible_episodes",
            )
        fb = await self.resolve_fallback(program)
        return PlanOutcome(
            plan=fb.plan,
            error_code=state.error_code or fb.error_code,
            error_detail=state.error_detail or fb.error_detail,
        )

    async def resolve_default_or_fallback(
        self,
        program: ProgramDetail,
        failed_sources: set[str],
    ) -> PlanOutcome:
        """Resolve program default source, falling back on failure or empty."""
        if program.default_source_id not in failed_sources:
            out = await self.resolve_source_by_id(
                program.default_source_id, on_fallback=False
            )
            if out.plan is not None:
                return out
            fb = await self.resolve_fallback(program)
            return PlanOutcome(
                plan=fb.plan,
                error_code=out.error_code or fb.error_code,
                error_detail=out.error_detail or fb.error_detail,
            )
        return await self.resolve_fallback(program)

    async def resolve_fallback(self, program: ProgramDetail) -> PlanOutcome:
        """Resolve the program's configured fallback source."""
        return await self.resolve_source_by_id(
            program.fallback_source_id, on_fallback=True
        )

    async def resolve_source_by_id(
        self,
        source_id: str,
        on_fallback: bool,
        slot_match: SlotMatch | None = None,
    ) -> PlanOutcome:
        """Resolve a single source by ID into a concrete TrackPlan."""
        source = await self._db.run(self._db.get_source, source_id)
        if source is None:
            return PlanOutcome(error_code="source_not_found")
        cand = SlotCandidate(source=source, playable=True)
        plan, err = await self._builder.build(cand, slot_match, on_fallback)
        return PlanOutcome(plan=plan, error_code=err[0], error_detail=err[1])
