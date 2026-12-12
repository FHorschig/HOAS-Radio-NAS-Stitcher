import logging
from pathlib import Path
from uuid import uuid4

from app.content_helpers import history_source_id
from app.db import Database
from app.engine_state import (
    ManualQueueItem,
    PlanOutcome,
    TrackDetails,
    TrackPlan,
)
from app.engine_transitions import EngineRuntime
from app.errors import ApiError
from app.models import Source
from app.models_upcoming import QueueManualAddRequest
from app.scheduler import EpisodeInfo
from app.sources import SourceResolver
from app.sources_media import AUDIO_EXTENSIONS, SourceResolveError
from app.sources_rss import RssFetchError

LOGGER = logging.getLogger(__name__)
MAX_MANUAL_QUEUE = 5


async def _podcast_target(
    resolver: SourceResolver,
    hist_sid: str,
    ep: EpisodeInfo,
) -> tuple[str, bool]:
    """Return cached local path or remote enclosure URL for episode."""
    pc = resolver.podcast_cache
    if pc is not None:
        local = await pc.resolve_cached_path(hist_sid, ep.guid)
        if local is not None:
            return str(local), False
    return ep.url, True


async def _build_manual_file_plan(
    resolver: SourceResolver,
    source: Source,
    entry: ManualQueueItem,
) -> TrackPlan | None:
    """Build TrackPlan for a manually queued NAS audio file."""
    if not entry.file_path:
        return None
    try:
        full = resolver.resolve_file_path(entry.file_path)
    except SourceResolveError as exc:
        LOGGER.warning("Queued file missing %s: %s", entry.file_path, exc)
        return None
    dur = await resolver.metadata.get_cached(entry.file_path)
    det = TrackDetails(
        file_path=entry.file_path,
        is_manual=True,
        duration_sec=dur or entry.duration_sec,
    )
    return TrackPlan(source, str(full), False, entry.title, det, entry.id)


async def _build_manual_podcast_plan(
    db: Database,
    resolver: SourceResolver,
    program_id: str,
    source: Source,
    entry: ManualQueueItem,
) -> TrackPlan | None:
    """Build TrackPlan for a manually queued podcast episode."""
    ep = entry.episode
    if ep is None:
        return None
    hist_sid = history_source_id(source)
    resume = await db.run(
        db.history.get_podcast_progress, program_id, hist_sid, ep.guid
    )
    target, is_http = await _podcast_target(resolver, hist_sid, ep)
    det = TrackDetails(
        episode=ep,
        is_manual=True,
        duration_sec=ep.duration_sec or entry.duration_sec,
        resume_position_sec=resume,
    )
    return TrackPlan(source, target, is_http, ep.title, det, entry.id)


async def build_manual_plan(
    db: Database,
    resolver: SourceResolver,
    program_id: str,
    entry: ManualQueueItem,
) -> TrackPlan | None:
    """Resolve one ManualQueueItem into a playable TrackPlan or None."""
    source = await db.run(db.get_source, entry.source.id)
    if source is None:
        return None
    if source.type == "file":
        return await _build_manual_file_plan(resolver, source, entry)
    if source.type == "podcast":
        return await _build_manual_podcast_plan(
            db, resolver, program_id, source, entry
        )
    return None


async def pop_manual_outcome(
    db: Database,
    resolver: SourceResolver,
    runtime: EngineRuntime,
    program_id: str,
) -> PlanOutcome | None:
    """Pop next playable manual queue entry for program or return None."""
    queue = runtime.manual_queue_for(program_id)
    while queue:
        entry = queue.pop(0)
        plan = await build_manual_plan(db, resolver, program_id, entry)
        if plan is not None:
            return PlanOutcome(plan=plan)
    return None


async def peek_manual_outcome(
    db: Database,
    resolver: SourceResolver,
    runtime: EngineRuntime,
    program_id: str,
) -> PlanOutcome | None:
    """Return next playable manual queue entry without popping it."""
    for entry in list(runtime.manual_queue_for(program_id)):
        plan = await build_manual_plan(db, resolver, program_id, entry)
        if plan is not None:
            return PlanOutcome(plan=plan)
    return None


def _ensure_source_scope(
    resolver: SourceResolver, source: Source, fp: str, full: Path
) -> None:
    """Raise 400 if full path is outside source's configured folder."""
    try:
        in_scope = resolver.media_roots.is_file_in_dir(
            fp, source.path or "", full
        )
    except SourceResolveError as exc:
        raise ApiError(400, "validation_error", str(exc)) from exc
    if not in_scope:
        raise ApiError(400, "validation_error", "file outside source folder")


def _resolve_existing_file(resolver: SourceResolver, fp: str) -> Path:
    """Resolve relative media path and verify it is an existing file."""
    try:
        full = resolver.resolve_file_path(fp)
    except SourceResolveError as exc:
        raise ApiError(404, "file_not_found", str(exc)) from exc
    if not full.is_file():
        raise ApiError(404, "file_not_found", fp)
    return full


def _validate_media_file(
    resolver: SourceResolver, source: Source, file_path: str | None
) -> str:
    """Validate relative audio file exists inside source's media folder."""
    fp = (file_path or "").strip()
    if not fp or any(p.startswith(".") for p in Path(fp).parts):
        raise ApiError(400, "validation_error", "valid file_path is required")
    full = _resolve_existing_file(resolver, fp)
    if full.suffix.lower() not in AUDIO_EXTENSIONS:
        raise ApiError(400, "validation_error", "unsupported audio file")
    _ensure_source_scope(resolver, source, fp, full)
    return fp


async def _manual_file_entry(
    resolver: SourceResolver,
    source: Source,
    file_path: str | None,
) -> ManualQueueItem:
    """Validate and construct ManualQueueItem for a music file."""
    fp = _validate_media_file(resolver, source, file_path)
    dur = await resolver.metadata.get_cached(fp)
    return ManualQueueItem(
        id=str(uuid4()),
        source=source,
        title=Path(fp).stem or fp,
        file_path=fp,
        duration_sec=dur,
    )


async def _fetch_episode_by_guid(
    resolver: SourceResolver,
    source: Source,
    guid: str,
) -> EpisodeInfo:
    """Fetch RSS feed for source and return matching episode or raise."""
    try:
        episodes = await resolver.rss.fetch(source.url)
    except RssFetchError as exc:
        raise ApiError(502, "rss_fetch_failed", str(exc)) from exc
    ep = next((item for item in episodes if item.guid == guid), None)
    if ep is None:
        raise ApiError(404, "episode_not_found")
    return ep


async def _manual_podcast_entry(
    resolver: SourceResolver,
    source: Source,
    episode_guid: str | None,
) -> ManualQueueItem:
    """Validate and construct ManualQueueItem for a podcast episode."""
    guid = (episode_guid or "").strip()
    if not guid:
        raise ApiError(400, "validation_error", "episode_guid is required")
    ep = await _fetch_episode_by_guid(resolver, source, guid)
    return ManualQueueItem(
        id=str(uuid4()),
        source=source,
        title=ep.title,
        episode=ep,
        duration_sec=ep.duration_sec,
    )


async def create_manual_entry(
    db: Database,
    resolver: SourceResolver,
    req: QueueManualAddRequest,
) -> ManualQueueItem:
    """Validate QueueManualAddRequest and build a ManualQueueItem."""
    source = await db.run(db.get_source, req.source_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    if source.type == "file":
        return await _manual_file_entry(resolver, source, req.file_path)
    if source.type == "podcast":
        return await _manual_podcast_entry(resolver, source, req.episode_guid)
    raise ApiError(400, "validation_error", "radio cannot be queued manually")
