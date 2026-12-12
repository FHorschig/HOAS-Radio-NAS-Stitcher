import asyncio
import logging
import sqlite3
from collections.abc import Callable

from app.content_helpers import history_source_id
from app.core_bridge import rc
from app.db import Database
from app.db_history import PodcastPlayedRecord
from app.db_progress import PodcastProgressRecord
from app.engine_state import ActivePlayback
from app.proc_utils import cancel_task
from app.scheduler import EpisodeInfo, should_record_played
from app.sources import SourceResolver

LOGGER = logging.getLogger(__name__)
PODCAST_FLUSH_SEC = 5.0


class HistoryRecorder:
    """Manages play history, podcast progress, and async duration probing."""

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
        """Start radio history row or async missing duration probe."""
        src = active.plan.source
        if src.type == "radio":
            await self._start_radio_row(active)
            return
        if src.type == "podcast":
            active.trackers.last_progress_flush = self._mono()
        self._maybe_start_probe(active)

    def _maybe_start_probe(self, active: ActivePlayback) -> None:
        """Launch non-blocking background duration probe when unknown."""
        if active.trackers.duration_sec is None:
            active.trackers.probe_task = asyncio.create_task(
                self._probe_duration(active)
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

    async def _probe_duration(self, active: ActivePlayback) -> None:
        """Probe missing duration once active decoder produced initial PCM."""
        await active.worker.wait_ready()
        if active.worker.has_pcm:
            await self._store_probed_duration(active)

    async def _store_probed_duration(self, active: ActivePlayback) -> None:
        """Execute duration probe and record result if still missing."""
        try:
            dur = await self._run_probe(active)
            if dur is not None and active.trackers.duration_sec is None:
                active.trackers.duration_sec = dur
        except (OSError, sqlite3.Error) as exc:
            LOGGER.debug("Duration ffprobe failed: %s", exc)

    async def _run_probe(self, active: ActivePlayback) -> float | None:
        """Run file or HTTP ffprobe according to active source type."""
        if active.plan.source.type == "file":
            rel = active.plan.details.file_path
            return (
                await self._resolver.probe_file_duration(rel) if rel else None
            )
        return await self._resolver.probe_http_duration(
            active.plan.media_target,
            timeout_sec=5.0,
            is_http=active.plan.is_http,
        )

    async def on_tick(self, active: ActivePlayback) -> None:
        """Flush radio heartbeats, podcast progress, and completion rules."""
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
        """Cancel duration probe, flush progress, record play, auto-delete."""
        await cancel_task(active.trackers.probe_task)
        active.trackers.probe_task = None
        if active.trackers.radio_row_id is not None:
            await self._db.run(
                self._db.history.update_radio,
                active.trackers.radio_row_id,
            )
        await self.maybe_record_played(active, clean_eof=clean_eof, force=True)
        await self._maybe_auto_delete_cache(active)

    async def on_slot_skipped(self, active: ActivePlayback) -> None:
        """Mark a skipped podcast episode played so it will not resume."""
        if active.plan.source.type == "podcast":
            await self._persist_podcast(active)

    async def maybe_record_played(
        self,
        active: ActivePlayback,
        clean_eof: bool,
        force: bool = False,
    ) -> None:
        """Persist music play count or podcast progress/completion."""
        if active.trackers.recorded_played:
            return
        if active.plan.source.type == "podcast":
            await self._update_podcast(active, clean_eof, force)
            return
        elapsed = self._mono() - active.started_mono
        if should_record_played(
            elapsed, active.trackers.duration_sec, clean_eof
        ):
            await self._persist_music(active)

    async def _update_podcast(
        self,
        active: ActivePlayback,
        clean_eof: bool,
        force: bool,
    ) -> None:
        """Complete podcast on EOF/outro or flush mid-episode progress."""
        now = self._mono()
        pos = active.plan.details.resume_position_sec + (
            now - active.started_mono
        )
        if rc.should_complete_podcast(
            pos, active.trackers.duration_sec, clean_eof
        ):
            await self._persist_podcast(active)
            return
        due = force or (now - active.trackers.last_progress_flush) >= (
            PODCAST_FLUSH_SEC
        )
        if due:
            await self._flush_podcast_progress(active, now, pos)

    async def _flush_podcast_progress(
        self,
        active: ActivePlayback,
        now: float,
        pos: float,
    ) -> None:
        """Write current podcast playback position to SQLite."""
        ep = active.plan.details.episode
        if ep is None:
            return
        active.trackers.last_progress_flush = now
        rec = PodcastProgressRecord(
            program_id=active.program_id,
            source_id=history_source_id(active.plan.source),
            episode_guid=ep.guid,
            position_sec=pos,
            duration_sec=active.trackers.duration_sec,
        )
        await self._db.run(self._db.history.upsert_podcast_progress, rec)

    async def _persist_music(self, active: ActivePlayback) -> None:
        """Write music play count row idempotently."""
        plan = active.plan
        if plan.source.type == "file" and plan.details.file_path is not None:
            active.trackers.recorded_played = True
            await self._db.run(
                self._db.history.increment_music,
                active.program_id,
                plan.source.id,
                plan.details.file_path,
            )

    async def _persist_podcast(self, active: ActivePlayback) -> None:
        """Record a played podcast episode if active plan is a podcast."""
        ep = active.plan.details.episode
        if active.plan.source.type != "podcast" or ep is None:
            return
        hist_sid = history_source_id(active.plan.source)
        active.trackers.recorded_played = True
        rec = _to_podcast_record(active.program_id, hist_sid, ep)
        await self._db.run(self._db.history.record_podcast, rec)

    async def _maybe_auto_delete_cache(self, active: ActivePlayback) -> None:
        """Delete local podcast cache when episode reached played threshold."""
        ep = active.plan.details.episode
        pc = self._resolver.podcast_cache
        if (
            not active.trackers.recorded_played
            or active.plan.source.type != "podcast"
            or ep is None
            or pc is None
        ):
            return
        await pc.auto_delete_if_enabled(
            history_source_id(active.plan.source), ep.guid
        )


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
