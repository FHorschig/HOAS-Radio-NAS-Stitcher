import asyncio
import logging
from collections.abc import Callable

from app.db import Database
from app.db_history import PodcastPlayedRecord
from app.engine_state import ActivePlayback
from app.proc_utils import cancel_task
from app.scheduler import EpisodeInfo, should_record_played
from app.sources import SourceResolver

LOGGER = logging.getLogger(__name__)


class HistoryRecorder:
    """Manages play history persistence and async podcast duration probing."""

    def __init__(
        self,
        db: Database,
        resolver: SourceResolver,
        mono_fn: Callable[[], float],
        radio_flush_sec: float = 30.0,
    ) -> None:
        """Initialize recorder with database, resolver, and monotonic clock."""
        self._db = db
        self._resolver = resolver
        self._mono = mono_fn
        self._radio_flush_sec = radio_flush_sec

    async def on_playback_started(self, active: ActivePlayback) -> None:
        """Start radio history row or async podcast duration probe."""
        src = active.plan.source
        if src.type == "radio":
            await self._start_radio_row(active)
            return
        if src.type == "podcast" and active.trackers.duration_sec is None:
            active.trackers.probe_task = asyncio.create_task(
                self._probe_podcast_duration(active)
            )

    async def _start_radio_row(self, active: ActivePlayback) -> None:
        """Insert initial radio_history row and record flush timestamp."""
        row_id = await self._db.run(
            self._db.history.start_radio,
            active.program_id,
            active.plan.source.id,
        )
        active.trackers.radio_row_id = row_id
        active.trackers.last_radio_flush = self._mono()

    async def _probe_podcast_duration(self, active: ActivePlayback) -> None:
        """Probe podcast episode duration asynchronously without blocking."""
        try:
            dur = await self._resolver.probe_http_duration(
                active.plan.media_target,
                timeout_sec=5.0,
            )
            if dur is not None and active.trackers.duration_sec is None:
                active.trackers.duration_sec = dur
        except OSError as exc:
            LOGGER.debug("Podcast ffprobe failed: %s", exc)

    async def on_tick(self, active: ActivePlayback) -> None:
        """Periodically flush radio ended_at and check first-third rule."""
        now = self._mono()
        tr = active.trackers
        if (
            tr.radio_row_id is not None
            and (now - tr.last_radio_flush) >= self._radio_flush_sec
        ):
            await self._db.run(self._db.history.update_radio, tr.radio_row_id)
            tr.last_radio_flush = now
        await self.maybe_record_played(active, clean_eof=False)

    async def on_playback_ended(
        self,
        active: ActivePlayback,
        clean_eof: bool,
    ) -> None:
        """Cancel duration probe, flush radio ended_at, apply first-third."""
        await cancel_task(active.trackers.probe_task)
        active.trackers.probe_task = None
        if active.trackers.radio_row_id is not None:
            await self._db.run(
                self._db.history.update_radio,
                active.trackers.radio_row_id,
            )
        await self.maybe_record_played(active, clean_eof=clean_eof)

    async def maybe_record_played(
        self,
        active: ActivePlayback,
        clean_eof: bool,
    ) -> None:
        """Record music or podcast play once if first-third rule is met."""
        tr = active.trackers
        if tr.recorded_played:
            return
        elapsed = self._mono() - active.started_mono
        if not should_record_played(elapsed, tr.duration_sec, clean_eof):
            return
        await self._persist_played(active)

    async def _persist_played(self, active: ActivePlayback) -> None:
        """Write music play count or podcast played row idempotently."""
        plan = active.plan
        if plan.source.type == "file" and plan.details.file_path is not None:
            active.trackers.recorded_played = True
            await self._db.run(
                self._db.history.increment_music,
                active.program_id,
                plan.source.id,
                plan.details.file_path,
            )
            return
        await self._persist_podcast(active)

    async def _persist_podcast(self, active: ActivePlayback) -> None:
        """Record a played podcast episode if active plan is a podcast."""
        ep = active.plan.details.episode
        if active.plan.source.type != "podcast" or ep is None:
            return
        active.trackers.recorded_played = True
        rec = _to_podcast_record(active.program_id, active.plan.source.id, ep)
        await self._db.run(self._db.history.record_podcast, rec)


def _to_podcast_record(
    program_id: str,
    source_id: str,
    episode: EpisodeInfo,
) -> PodcastPlayedRecord:
    """Build PodcastPlayedRecord from EpisodeInfo metadata."""
    pub_iso = episode.published_at.isoformat() if episode.published_at else None
    return PodcastPlayedRecord(
        program_id=program_id,
        source_id=source_id,
        episode_guid=episode.guid,
        episode_title=episode.title,
        episode_url=episode.url,
        published_at=pub_iso,
    )
