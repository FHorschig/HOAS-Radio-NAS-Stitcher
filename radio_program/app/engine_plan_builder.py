from pathlib import Path

from app.engine_state import TrackDetails, TrackPlan
from app.models import Source
from app.scheduler import SlotCandidate, SlotMatch
from app.selector import TrackQueueManager
from app.sources import SourceResolver
from app.sources_media import SourceResolveError

PlanResult = tuple[TrackPlan | None, tuple[str | None, str | None]]


class TrackPlanBuilder:
    """Builds concrete TrackPlan objects for podcast, file, or radio sources."""

    def __init__(
        self,
        resolver: SourceResolver,
        picker: TrackQueueManager,
    ) -> None:
        """Initialize builder with source resolver and track queue manager."""
        self._resolver = resolver
        self.picker = picker

    async def build(
        self,
        program_id: str,
        cand: SlotCandidate,
        slot_match: SlotMatch | None,
        on_fallback: bool,
    ) -> PlanResult:
        """Build a TrackPlan for radio, file, or podcast candidate."""
        src = cand.source
        if src.type == "podcast" and cand.episode is not None:
            ep = cand.episode
            details = TrackDetails(
                episode=ep,
                slot_match=slot_match,
                on_fallback=on_fallback,
                duration_sec=ep.duration_sec,
            )
            return TrackPlan(src, ep.url, True, ep.title, details), (None, None)
        if src.type == "file":
            return await self._build_file(
                program_id, src, slot_match, on_fallback
            )
        return await self._build_radio(src, slot_match, on_fallback)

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
