from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.db import Database
from app.engine_state import PlanOutcome, TrackDetails, TrackPlan
from app.models import Source
from app.scheduler import SlotCandidate, SlotMatch
from app.selector import TrackQueueManager
from app.sources import SourceResolver
from app.sources_media import SourceResolveError
from app.sources_rss import RssFetchError

PlanResult = tuple[TrackPlan | None, tuple[str | None, str | None]]


def merge_fallback_outcome(
    default_out: PlanOutcome,
    fallback_out: PlanOutcome,
) -> PlanOutcome:
    """Combine default miss/error metadata with fallback TrackPlan outcome."""
    return PlanOutcome(
        plan=fallback_out.plan,
        status_note_code=(
            default_out.status_note_code or fallback_out.status_note_code
        ),
        error_code=default_out.error_code or fallback_out.error_code,
        error_detail=default_out.error_detail or fallback_out.error_detail,
    )


def to_plan_outcome(result: PlanResult) -> PlanOutcome:
    """Convert TrackPlanBuilder result tuple to PlanOutcome."""
    plan, err = result
    return PlanOutcome(plan=plan, error_code=err[0], error_detail=err[1])


@dataclass
class SlotEvalState:
    """Internal accumulator while evaluating sources in a slot."""

    candidates: list[SlotCandidate] = field(default_factory=list)
    had_error: bool = False
    error_code: str | None = None
    error_detail: str | None = None
    allow_fallback: bool = True

    def record_error(self, code: str | None, detail: str | None) -> None:
        """Record a source evaluation or startup error."""
        self.had_error = True
        self.error_code = code
        self.error_detail = detail


class TrackPlanBuilder:
    """Builds concrete TrackPlan objects for podcast, file, or radio sources."""

    def __init__(
        self,
        resolver: SourceResolver,
        picker: TrackQueueManager,
        db: Database | None = None,
    ) -> None:
        """Initialize builder with resolver, picker, and optional database."""
        self._resolver = resolver
        self.picker = picker
        self._db = db

    async def build(
        self,
        program_id: str,
        cand: SlotCandidate,
        slot_match: SlotMatch | None,
        on_fallback: bool,
    ) -> PlanResult:
        """Build a TrackPlan for radio, file, or podcast candidate."""
        src = cand.source
        if src.type == "podcast":
            return await self._build_podcast(
                program_id, cand, slot_match, on_fallback
            )
        if src.type == "file":
            return await self._build_file(
                program_id, src, slot_match, on_fallback
            )
        return await self._build_radio(src, slot_match, on_fallback)

    async def _build_podcast(
        self,
        program_id: str,
        cand: SlotCandidate,
        slot_match: SlotMatch | None,
        on_fallback: bool,
    ) -> PlanResult:
        """Build a direct enclosure TrackPlan with optional saved resume pos."""
        episode = cand.episode
        if episode is None:
            return None, ("no_eligible_episodes", cand.source.name)
        resume_sec = (
            await self._db.run(
                self._db.history.get_podcast_progress,
                program_id,
                cand.source.id,
                episode.guid,
            )
            if self._db is not None
            else 0.0
        )
        details = TrackDetails(
            episode=episode,
            slot_match=slot_match,
            on_fallback=on_fallback,
            duration_sec=episode.duration_sec,
            resume_position_sec=resume_sec,
        )
        return (
            TrackPlan(cand.source, episode.url, True, episode.title, details),
            (None, None),
        )

    async def _build_file(
        self,
        program_id: str,
        source: Source,
        slot_match: SlotMatch | None,
        on_fallback: bool,
    ) -> PlanResult:
        """Pick next shuffled NAS file and probe its local duration."""
        files = await self.list_files_safe(source)
        picked = self.picker.pick_next((program_id, source.id), files)
        if picked is None:
            return None, ("folder_empty", source.path or "")
        full = self._resolver.resolve_file_path(picked)
        dur = await self._resolver.probe_file_duration(picked)
        details = TrackDetails(
            file_path=picked,
            slot_match=slot_match,
            on_fallback=on_fallback,
            duration_sec=dur,
        )
        return TrackPlan(
            source, str(full), False, Path(picked).stem, details
        ), (None, None)

    async def _build_radio(
        self,
        source: Source,
        slot_match: SlotMatch | None,
        on_fallback: bool,
    ) -> PlanResult:
        """Resolve radio playlist URL into a direct/HLS TrackPlan."""
        try:
            url = await self._resolver.resolve_radio_url(source.url)
        except SourceResolveError as exc:
            return None, (exc.code, exc.detail)
        details = TrackDetails(slot_match=slot_match, on_fallback=on_fallback)
        return TrackPlan(source, url, True, source.name, details), (None, None)

    async def list_files_safe(self, source: Source) -> list[str]:
        """List NAS files for a file source, returning empty list on error."""
        try:
            return await self._resolver.list_nas_files(source.path or "")
        except SourceResolveError:
            return []


class SlotSourceEvaluator:
    """Evaluates playability of slot and standalone podcast sources."""

    def __init__(
        self,
        db: Database,
        resolver: SourceResolver,
        builder: TrackPlanBuilder,
    ) -> None:
        """Store database, resolver, and plan builder dependencies."""
        self._db = db
        self._resolver = resolver
        self._builder = builder

    async def evaluate_slot(
        self,
        program_id: str,
        match: SlotMatch,
        now: datetime,
        failed_sources: set[str],
    ) -> SlotEvalState:
        """Check playability of every non-failed source in a slot."""
        state = SlotEvalState()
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
        state: SlotEvalState,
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
        state: SlotEvalState,
    ) -> None:
        """Evaluate a podcast source against played GUIDs and date filter."""
        try:
            cand = await self.fetch_podcast_candidate(program_id, source, now)
        except RssFetchError as exc:
            state.record_error(exc.code, exc.detail)
            cand = SlotCandidate(source, False)
        state.candidates.append(cand)

    async def fetch_podcast_candidate(
        self,
        program_id: str,
        source: Source,
        now: datetime,
    ) -> SlotCandidate:
        """Fetch eligible episodes and wrap the top episode as candidate."""
        played = await self._db.run(
            self._db.history.get_played_guids, program_id, source.id
        )
        eps = await self._resolver.get_eligible_episodes(source, played, now)
        return SlotCandidate(source, bool(eps), eps[0] if eps else None)
