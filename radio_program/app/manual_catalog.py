from pathlib import Path

from app.db import Database
from app.engine_state import ManualQueueItem
from app.errors import ApiError
from app.manual_queue import MAX_MANUAL_QUEUE, create_manual_entry
from app.models import ProgramDetail, Source
from app.models_upcoming import (
    QueueCatalogItem,
    QueueCatalogResponse,
    QueueManualAddRequest,
    QueueManualRemoveRequest,
    UpcomingResponse,
)
from app.scheduler import EpisodeInfo
from app.sources import SourceResolver
from app.sources_media import SourceResolveError
from app.sources_rss import RssFetchError
from app.upcoming import UpcomingContext, UpcomingService


def _matches_query(q: str, *parts: str) -> bool:
    """Return True if q is empty or contained in any part (case-insensitive)."""
    return not q or any(q in part.lower() for part in parts)


def _file_catalog_items(
    source: Source,
    files: list[str],
    query: str,
) -> list[QueueCatalogItem]:
    """Build matching QueueCatalogItem list for one file source."""
    out: list[QueueCatalogItem] = []
    for fp in files:
        title = Path(fp).stem or fp
        if _matches_query(query, title, fp, source.name):
            out.append(
                QueueCatalogItem(
                    source_id=source.id,
                    source_name=source.name,
                    source_type="file",
                    title=title,
                    subtitle=fp,
                    file_path=fp,
                )
            )
    return out


def _podcast_catalog_items(
    source: Source,
    episodes: list[EpisodeInfo],
    query: str,
) -> list[QueueCatalogItem]:
    """Build matching QueueCatalogItem list for one podcast source."""
    out: list[QueueCatalogItem] = []
    for ep in episodes:
        if _matches_query(query, ep.title, source.name):
            pub = ep.published_at.isoformat() if ep.published_at else None
            out.append(
                QueueCatalogItem(
                    source_id=source.id,
                    source_name=source.name,
                    source_type="podcast",
                    title=ep.title,
                    subtitle=source.name,
                    episode_guid=ep.guid,
                    published_at=pub,
                    duration_sec=ep.duration_sec,
                )
            )
    return out


async def _source_catalog_items(
    resolver: SourceResolver,
    source: Source,
    query: str,
) -> list[QueueCatalogItem]:
    """Fetch and filter catalog entries for one root file/podcast source."""
    if source.type == "file":
        try:
            files = await resolver.list_source_files(source)
        except SourceResolveError:
            return []
        return _file_catalog_items(source, files, query)
    try:
        episodes = await resolver.rss.fetch(source.url)
    except RssFetchError:
        return []
    return _podcast_catalog_items(source, episodes, query)


async def search_queue_catalog(
    db: Database,
    resolver: SourceResolver,
    query: str,
    limit: int,
) -> list[QueueCatalogItem]:
    """Search songs and podcast episodes across all root sources."""
    sources = await db.run(db.list_sources)
    roots = [
        s for s in sources if s.parent_source_id is None and s.type != "radio"
    ]
    needle = query.strip().lower()
    items: list[QueueCatalogItem] = []
    for src in roots:
        items.extend(await _source_catalog_items(resolver, src, needle))
    return items[:limit]


async def fetch_queue_catalog(
    upcoming: UpcomingService,
    query: str,
    limit: int,
) -> QueueCatalogResponse:
    """Return searchable cross-source catalog plus manual queue count."""
    ctx = upcoming.ctx
    program = await ctx.db.run(ctx.db.get_active_program)
    items = await search_queue_catalog(ctx.db, ctx.resolver, query, limit)
    count = len(ctx.runtime.manual_queue_for(program.id))
    return QueueCatalogResponse(
        items=items,
        manual_queue_count=count,
        manual_queue_limit=MAX_MANUAL_QUEUE,
    )


async def _append_and_preempt(
    ctx: UpcomingContext,
    program: ProgramDetail,
    entry: ManualQueueItem,
) -> None:
    """Append manual entry under lock (enforcing cap) and preempt live radio."""
    async with ctx.lock:
        queue = ctx.runtime.manual_queue_for(program.id)
        if len(queue) >= MAX_MANUAL_QUEUE:
            raise ApiError(409, "manual_queue_full")
        queue.append(entry)
        await _maybe_preempt_radio(ctx, program)


async def enqueue_manual_upcoming(
    upcoming: UpcomingService,
    req: QueueManualAddRequest,
) -> UpcomingResponse:
    """Append a manual queue entry (max 5); preempt active radio immediately."""
    ctx = upcoming.ctx
    program = await ctx.db.run(ctx.db.get_active_program)
    entry = await create_manual_entry(ctx.db, ctx.resolver, req)
    await _append_and_preempt(ctx, program, entry)
    return await upcoming.get_upcoming(req.limit)


async def _maybe_preempt_radio(
    ctx: UpcomingContext,
    program: ProgramDetail,
) -> None:
    """Preempt live radio immediately when a manual entry is queued."""
    active = ctx.hooks.active_fn()
    if (
        active is not None
        and active.plan.source.type == "radio"
        and ctx.hooks.preempt_radio_fn is not None
    ):
        await ctx.hooks.preempt_radio_fn(program)


def _drop_manual_id(queue: list[ManualQueueItem], manual_id: str) -> None:
    """Remove matching manual_id from queue or raise 409 queue_item_changed."""
    before = len(queue)
    queue[:] = [m for m in queue if m.id != manual_id]
    if len(queue) == before:
        raise ApiError(409, "queue_item_changed")


async def remove_manual_upcoming(
    upcoming: UpcomingService,
    req: QueueManualRemoveRequest,
) -> UpcomingResponse:
    """Remove one manually queued item by ID without touching others."""
    ctx = upcoming.ctx
    program = await ctx.db.run(ctx.db.get_active_program)
    async with ctx.lock:
        _drop_manual_id(ctx.runtime.manual_queue_for(program.id), req.manual_id)
    return await upcoming.get_upcoming(req.limit)
