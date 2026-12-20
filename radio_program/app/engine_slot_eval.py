from datetime import datetime

from app.content_helpers import history_source_id
from app.core_bridge import is_radio_content_playable, radio_opens_before
from app.db import Database
from app.engine_state import SlotEvalState, SlotFilterSets, unpack_slot_filters
from app.models import Source
from app.scheduler import SlotCandidate, SlotMatch
from app.sources import SourceResolver
from app.sources_media import SourceResolveError
from app.sources_rss import RssFetchError


class SlotSourceEvaluator:
    """Evaluates playability of slot and standalone podcast sources."""

    def __init__(
        self, db: Database, resolver: SourceResolver, builder: object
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
        filters: set[str] | SlotFilterSets,
    ) -> SlotEvalState:
        """Check playability of non-failed, non-consumed slot sources."""
        state, (failed, consumed) = (
            SlotEvalState(),
            unpack_slot_filters(filters),
        )
        for sid in match.slot.source_ids:
            if sid in consumed:
                state.had_consumed = True
            elif sid in failed:
                state.had_error = True
            else:
                await self._eval_one_slot_src(
                    program_id, sid, now, match, state
                )
        return state

    async def _eval_one_slot_src(
        self,
        pid: str,
        sid: str,
        now: datetime,
        match: SlotMatch,
        state: SlotEvalState,
    ) -> None:
        """Load one source by ID and append candidate when present."""
        source = await self._db.run(self._db.get_source, sid)
        if source is not None:
            await self._append_cand(pid, source, now, match, state)

    async def _append_cand(
        self,
        program_id: str,
        source: Source,
        now: datetime,
        match: SlotMatch,
        state: SlotEvalState,
    ) -> None:
        """Evaluate one source and append its SlotCandidate to state."""
        if source.type == "podcast":
            await self._eval_podcast(program_id, source, now, state)
        elif source.type == "file":
            await self._eval_file(source, state)
        else:
            self._eval_radio(source, now, match, state)

    async def _fetch_files_or_err(
        self, source: Source, st: SlotEvalState
    ) -> list[str] | None:
        """List files for a file source or record SourceResolveError."""
        try:
            return await self._resolver.list_source_files(source)
        except SourceResolveError as exc:
            st.record_error(exc.code, exc.detail)
            return None

    async def _eval_file(self, source: Source, st: SlotEvalState) -> None:
        """Evaluate a local folder or Music Content without blacklisting."""
        files = await self._fetch_files_or_err(source, st)
        if files is not None and not files:
            st.record_error("folder_empty", source.path or source.name)
        st.candidates.append(SlotCandidate(source, bool(files)))

    def _eval_radio(
        self, source: Source, now: datetime, match: SlotMatch, st: SlotEvalState
    ) -> None:
        """Evaluate a radio source or timed Radio Content candidate."""
        playable = is_radio_content_playable(source, now)
        if not playable and radio_opens_before(source, now, match.window_end):
            st.has_deferred_radio_window = True
        st.candidates.append(SlotCandidate(source, playable))

    async def _eval_podcast(
        self, program_id: str, source: Source, now: datetime, st: SlotEvalState
    ) -> None:
        """Evaluate a podcast source against played GUIDs and date filter."""
        try:
            cand = await self.fetch_podcast_candidate(program_id, source, now)
        except RssFetchError as exc:
            st.record_error(exc.code, exc.detail)
            cand = SlotCandidate(source, False)
        st.candidates.append(cand)

    async def fetch_podcast_candidate(
        self, program_id: str, source: Source, now: datetime
    ) -> SlotCandidate:
        """Fetch eligible episodes and wrap the top episode as candidate."""
        hist_sid = history_source_id(source)
        played = await self._db.run(
            self._db.history.get_played_guids, program_id, hist_sid
        )
        eps = await self._resolver.get_eligible_episodes(source, played, now)
        return SlotCandidate(source, bool(eps), eps[0] if eps else None)
