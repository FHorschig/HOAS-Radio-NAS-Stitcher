from datetime import datetime

from app.core_bridge import is_radio_content_playable
from app.db import Database
from app.engine_plan_builder import (
    SlotSourceEvaluator,
    TrackPlanBuilder,
    to_plan_outcome,
)
from app.engine_state import PlanOutcome
from app.models import Source
from app.scheduler import SlotCandidate, SlotMatch
from app.sources import SourceResolver
from app.sources_rss import RssFetchError


class StandaloneSourceResolver:
    """Resolves a single standalone source (file, radio, or RSS podcast)."""

    def __init__(
        self,
        db: Database,
        resolver: SourceResolver,
        builder: TrackPlanBuilder,
        evaluator: SlotSourceEvaluator,
    ) -> None:
        """Store database, media resolver, plan builder, and slot evaluator."""
        self._db = db
        self._resolver = resolver
        self._builder = builder
        self._eval = evaluator

    async def resolve(
        self,
        program_id: str,
        source_id: str,
        on_fallback: bool,
        opts: tuple[SlotMatch | None, datetime | None],
    ) -> PlanOutcome:
        """Resolve a standalone source by ID (including RSS podcasts)."""
        source = await self._db.run(self._db.get_source, source_id)
        if source is None:
            return PlanOutcome(error_code="source_not_found")
        if source.type == "podcast":
            return await self._resolve_podcast(
                program_id, source, on_fallback, opts
            )
        return await self._build_direct(program_id, source, on_fallback, opts)

    async def _build_direct(
        self,
        program_id: str,
        source: Source,
        on_fallback: bool,
        opts: tuple[SlotMatch | None, datetime | None],
    ) -> PlanOutcome:
        """Build TrackPlan directly for file or radio source."""
        slot_match, now = opts
        eff_now = (
            now if now is not None else datetime.now(self._resolver.local_tz)
        )
        if source.type == "radio" and not is_radio_content_playable(
            source, eff_now
        ):
            return PlanOutcome(status_note_code="outside_window")
        res = await self._builder.build(
            program_id, SlotCandidate(source, True), slot_match, on_fallback
        )
        return to_plan_outcome(res)

    async def _resolve_podcast(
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
