from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from app.content_helpers import history_source_id
from app.db import Database
from app.engine_slot_eval import SlotSourceEvaluator
from app.engine_state import (
    PlanResult,
    SlotEvalState,
    TrackDetails,
    TrackPlan,
)
from app.models import Source
from app.scheduler import SlotCandidate, SlotMatch
from app.selector import TrackQueueManager
from app.sources import SourceResolver
from app.sources_media import SourceResolveError
from app.vote_bridge import VoteDeckSync

__all__ = [
    "SlotEvalState",
    "SlotSourceEvaluator",
    "TrackPlanBuilder",
    "VoteDeckSync",
]


class TrackPlanBuilder:
    """Builds concrete TrackPlan objects for podcast, file, or radio sources."""

    def __init__(
        self,
        resolver: SourceResolver,
        picker: TrackQueueManager,
        db: Database | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialize builder with resolver, picker, database, and clock."""
        self._resolver = resolver
        self.picker = picker
        self._db = db
        self._now_fn = now_fn or (lambda: datetime.now(resolver.local_tz))
        self.vote_sync = VoteDeckSync(db, picker)
        self.vote_sync.sync_initial()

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
        """Build cached local or direct enclosure TrackPlan with resume pos."""
        ep = cand.episode
        if ep is None:
            return None, ("no_eligible_episodes", cand.source.name)
        hist_sid = history_source_id(cand.source)
        resume_sec = await self._podcast_resume(program_id, hist_sid, ep.guid)
        target, is_http = await self._podcast_target(hist_sid, ep.guid, ep.url)
        details = TrackDetails(
            episode=ep,
            slot_match=slot_match,
            on_fallback=on_fallback,
            duration_sec=ep.duration_sec,
            resume_position_sec=resume_sec,
        )
        return (
            TrackPlan(cand.source, target, is_http, ep.title, details),
            (None, None),
        )

    async def _podcast_resume(
        self, program_id: str, hist_sid: str, guid: str
    ) -> float:
        """Read saved podcast resume position or return 0.0."""
        if self._db is None:
            return 0.0
        return await self._db.run(
            self._db.history.get_podcast_progress, program_id, hist_sid, guid
        )

    async def _podcast_target(
        self, hist_sid: str, guid: str, url: str
    ) -> tuple[str, bool]:
        """Return (local_path, False) if cached locally else (url, True)."""
        pc = self._resolver.podcast_cache
        if pc is not None:
            local = await pc.resolve_cached_path(hist_sid, guid)
            if local is not None:
                return str(local), False
        return url, True

    async def _build_file(
        self,
        program_id: str,
        source: Source,
        slot_match: SlotMatch | None,
        on_fallback: bool,
    ) -> PlanResult:
        """Pick next shuffled NAS file and probe its local duration."""
        files = await self.list_files_safe(source)
        picked = await self.vote_sync.pick_next(
            (program_id, source.id), files, self._now_fn()
        )
        if picked is None:
            return None, ("folder_empty", source.path or "")
        full = self._resolver.resolve_file_path(picked)
        dur = await self._resolver.metadata.get_cached(picked)
        det = TrackDetails(
            file_path=picked,
            slot_match=slot_match,
            on_fallback=on_fallback,
            duration_sec=dur,
        )
        return (
            TrackPlan(source, str(full), False, Path(picked).stem, det),
            (None, None),
        )

    async def _build_radio(
        self, source: Source, slot_match: SlotMatch | None, on_fallback: bool
    ) -> PlanResult:
        """Resolve radio playlist URL into a direct/HLS TrackPlan."""
        try:
            url = await self._resolver.resolve_radio_url(source.url)
        except SourceResolveError as exc:
            return None, (exc.code, exc.detail)
        det = TrackDetails(slot_match=slot_match, on_fallback=on_fallback)
        return TrackPlan(source, url, True, source.name, det), (None, None)

    async def list_files_safe(self, source: Source) -> list[str]:
        """List NAS files (filtered for Music Content), [] on error."""
        try:
            return await self._resolver.list_source_files(source)
        except SourceResolveError:
            return []
