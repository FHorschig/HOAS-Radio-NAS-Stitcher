import random
from datetime import datetime

from app.db import Database
from app.engine_plan_builder import (
    SlotEvalState,
    SlotSourceEvaluator,
    TrackPlanBuilder,
    merge_fallback_outcome,
    to_plan_outcome,
)
from app.engine_state import PlanOutcome
from app.models import ProgramDetail, Source
from app.scheduler import SlotCandidate, SlotMatch, active_slot_matches
from app.selector import TrackQueueManager
from app.sources import SourceResolver
from app.sources_rss import RssFetchError

__all__ = ["PlanOutcome", "PlaybackPlanner"]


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
        self.picker = TrackQueueManager(self._rng)
        self._builder = TrackPlanBuilder(resolver, self.picker, db)
        self._eval = SlotSourceEvaluator(db, resolver, self._builder)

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
            return await self._resolve_default_with_note(program, outcome, now)
        return await self.resolve_default_or_fallback(
            program, failed_sources, now
        )

    async def _resolve_default_with_note(
        self,
        program: ProgramDetail,
        slot_outcome: PlanOutcome,
        now: datetime,
    ) -> PlanOutcome:
        """Play default source while preserving a clean-0-match slot note."""
        default_out = await self.resolve_default_or_fallback(
            program, set(), now
        )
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
        state = await self._eval.evaluate_slot(
            program.id, match, now, failed_sources
        )
        return await self._pick_slot_plan(program, match, state, failed_sources)

    async def _pick_slot_plan(
        self,
        program: ProgramDetail,
        match: SlotMatch,
        state: SlotEvalState,
        failed_sources: set[str],
    ) -> PlanOutcome:
        """Pick one playable candidate or handle clean 0-match / fallback."""
        remaining = list(state.candidates)
        while chosen := self.picker.choose_slot_candidate(
            program.id, match, remaining
        ):
            plan, err = await self._builder.build(
                program.id, chosen, match, False
            )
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
        state: SlotEvalState,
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
        now: datetime | None = None,
    ) -> PlanOutcome:
        """Resolve program default source, falling back on failure or empty."""
        if program.default_source_id in failed_sources:
            return await self.resolve_fallback(program, now)
        out = await self._resolve_source(
            program.id, program.default_source_id, False, (None, now)
        )
        if out.plan is not None:
            return out
        fb = await self.resolve_fallback(program, now)
        return merge_fallback_outcome(out, fb)

    async def resolve_fallback(
        self,
        program: ProgramDetail,
        now: datetime | None = None,
    ) -> PlanOutcome:
        """Resolve the program's configured fallback source."""
        return await self._resolve_source(
            program.id, program.fallback_source_id, True, (None, now)
        )

    async def resolve_source_by_id(
        self,
        program_id: str,
        source_id: str,
        on_fallback: bool,
        slot_match: SlotMatch | None = None,
    ) -> PlanOutcome:
        """Resolve a single source by ID into a concrete TrackPlan."""
        return await self._resolve_source(
            program_id, source_id, on_fallback, (slot_match, None)
        )

    async def _resolve_source(
        self,
        program_id: str,
        source_id: str,
        on_fallback: bool,
        opts: tuple[SlotMatch | None, datetime | None],
    ) -> PlanOutcome:
        """Resolve a standalone source by ID (including RSS podcasts)."""
        slot_match, _ = opts
        source = await self._db.run(self._db.get_source, source_id)
        if source is None:
            return PlanOutcome(error_code="source_not_found")
        if source.type == "podcast":
            return await self._resolve_standalone_podcast(
                program_id, source, on_fallback, opts
            )
        return await self._build_direct(
            program_id, source, on_fallback, slot_match
        )

    async def _build_direct(
        self,
        program_id: str,
        source: Source,
        on_fallback: bool,
        slot_match: SlotMatch | None,
    ) -> PlanOutcome:
        """Build TrackPlan directly for file or radio source."""
        res = await self._builder.build(
            program_id, SlotCandidate(source, True), slot_match, on_fallback
        )
        return to_plan_outcome(res)

    async def _resolve_standalone_podcast(
        self,
        program_id: str,
        source: Source,
        on_fallback: bool,
        opts: tuple[SlotMatch | None, datetime | None],
    ) -> PlanOutcome:
        """Resolve next eligible podcast episode when used outside a slot."""
        slot_match, now = opts
        eff_now = (
            now if now is not None else datetime.now(self._resolver.local_tz)
        )
        cand, err_out = await self._try_podcast_cand(
            program_id, source, eff_now
        )
        if err_out is not None:
            return err_out
        assert cand is not None
        res = await self._builder.build(
            program_id, cand, slot_match, on_fallback
        )
        return to_plan_outcome(res)

    async def _try_podcast_cand(
        self,
        program_id: str,
        source: Source,
        now: datetime,
    ) -> tuple[SlotCandidate | None, PlanOutcome | None]:
        """Fetch top eligible podcast or return error/note outcome."""
        try:
            cand = await self._eval.fetch_podcast_candidate(
                program_id, source, now
            )
        except RssFetchError as exc:
            return None, PlanOutcome(
                error_code=exc.code, error_detail=exc.detail
            )
        if not cand.playable:
            return None, PlanOutcome(status_note_code="no_eligible_episodes")
        return cand, None
