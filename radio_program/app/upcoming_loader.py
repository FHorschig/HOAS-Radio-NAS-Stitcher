import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from app.content_helpers import history_source_id
from app.db import Database
from app.engine_actions import ClockPair
from app.engine_resolve import PlaybackPlanner
from app.engine_state import ActivePlayback
from app.engine_transitions import EngineRuntime
from app.errors import ApiError
from app.models import ProgramDetail, Source, StreamState
from app.projector import ActiveSnapshot
from app.scheduler import EpisodeInfo
from app.sources import SourceResolver
from app.sources_media import SourceResolveError
from app.sources_rss import RssFetchError


@dataclass(frozen=True)
class EngineHooks:
    """Read/skip callbacks linking StreamEngine to UpcomingService."""

    active_fn: Callable[[], ActivePlayback | None]
    state_fn: Callable[[], StreamState]
    skip_active_slot_fn: Callable[[], Awaitable[None]]
    preempt_radio_fn: Callable[[ProgramDetail], Awaitable[None]] | None = None
    overrun_cap_sec: float = 3600.0


@dataclass(frozen=True)
class UpcomingContext:
    """Dependencies required by UpcomingService."""

    db: Database
    resolver: SourceResolver
    planner: PlaybackPlanner
    runtime: EngineRuntime
    lock: asyncio.Lock
    clocks: ClockPair
    hooks: EngineHooks


@dataclass(frozen=True)
class FetchedInputs:
    """Media files and podcast episodes fetched outside engine lock."""

    sources: dict[str, Source]
    files_by_src: dict[str, list[str]]
    episodes_by_src: dict[str, list[EpisodeInfo]]
    played_by_src: dict[str, set[str]]


def needed_source_ids(
    program: ProgramDetail,
    extra_ids: set[str] | None = None,
) -> set[str]:
    """Collect source IDs referenced by program chain, slots, and manual."""
    ids = set(program.effective_source_ids())
    for slot in program.slots:
        if slot.enabled:
            ids.update(slot.source_ids)
    if extra_ids:
        ids.update(extra_ids)
    return ids


def parse_slot_start(raw: str) -> None:
    """Validate slot_window_start ISO string or raise 400 validation_error."""
    try:
        datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ApiError(400, "validation_error") from exc


def active_snapshot(
    active: ActivePlayback | None,
    program_id: str,
    mono_now: float,
) -> ActiveSnapshot | None:
    """Create immutable ActiveSnapshot when active matches program_id."""
    if active is None or active.program_id != program_id:
        return None
    elapsed = max(0.0, mono_now - active.started_mono)
    ov_start = active.trackers.overrun_started_mono
    ov_elapsed = max(0.0, mono_now - ov_start) if ov_start is not None else 0.0
    return ActiveSnapshot(
        active.plan, elapsed, active.trackers.duration_sec, ov_elapsed
    )


def active_slot_key(
    active: ActivePlayback | None,
    program_id: str,
) -> tuple[str, str] | None:
    """Return currently playing slot instance key on program_id or None."""
    if active is None or active.program_id != program_id:
        return None
    match = active.plan.details.slot_match
    return match.instance_key if match is not None else None


def collect_paths(
    peeked_decks: dict[str, list[str]],
    active: ActivePlayback | None,
    manual_paths: list[str] | None = None,
) -> list[str]:
    """Collect relative paths across peeked decks, manual queue, and active."""
    paths = [path for deck in peeked_decks.values() for path in deck]
    if manual_paths:
        paths.extend(manual_paths)
    if active is not None and active.trackers.duration_sec is None:
        if active.plan.details.file_path is not None:
            paths.append(active.plan.details.file_path)
    return paths


def peek_all(
    ctx: UpcomingContext,
    program_id: str,
    files_by_src: dict[str, list[str]],
    limit: int,
) -> dict[str, list[str]]:
    """Peek upcoming shuffled items for every referenced file source."""
    picker = ctx.planner.picker
    now = ctx.clocks.now_fn()
    return {
        src_id: picker.peek((program_id, src_id), files, limit, now=now)
        for src_id, files in files_by_src.items()
    }


async def load_program_sources(
    db: Database,
    program: ProgramDetail,
    extra_ids: set[str] | None = None,
) -> dict[str, Source]:
    """Load all referenced Source models in one database query."""
    needed = needed_source_ids(program, extra_ids)
    all_sources = await db.run(db.list_sources)
    return {src.id: src for src in all_sources if src.id in needed}


async def list_files_safe(
    resolver: SourceResolver, source: Source
) -> list[str]:
    """List NAS files (filtered for Music Content), returning [] on error."""
    try:
        return await resolver.list_source_files(source)
    except SourceResolveError:
        return []


async def fetch_eps_safe(
    resolver: SourceResolver,
    source: Source,
) -> list[EpisodeInfo]:
    """Fetch RSS episodes for source using cache, [] on failure."""
    try:
        return await resolver.rss.fetch(source.url)
    except RssFetchError:
        return []


async def _fetch_podcast_maps(
    db: Database,
    resolver: SourceResolver,
    program_id: str,
    sources: dict[str, Source],
) -> tuple[dict[str, list[EpisodeInfo]], dict[str, set[str]]]:
    """Fetch RSS episodes and played GUIDs for referenced podcast sources."""
    eps_by_src: dict[str, list[EpisodeInfo]] = {}
    played_by_src: dict[str, set[str]] = {}
    for src in sources.values():
        if src.type == "podcast":
            eps_by_src[src.id] = await fetch_eps_safe(resolver, src)
            hist_sid = history_source_id(src)
            if hist_sid not in played_by_src:
                played_by_src[hist_sid] = await db.run(
                    db.history.get_played_guids, program_id, hist_sid
                )
    return eps_by_src, played_by_src


async def fetch_inputs(
    db: Database,
    resolver: SourceResolver,
    program_id: str,
    sources: dict[str, Source],
) -> FetchedInputs:
    """Fetch NAS file lists and podcast episodes outside engine lock."""
    files_by_src = {
        src.id: await list_files_safe(resolver, src)
        for src in sources.values()
        if src.type == "file"
    }
    eps_by_src, played_by_src = await _fetch_podcast_maps(
        db, resolver, program_id, sources
    )
    return FetchedInputs(sources, files_by_src, eps_by_src, played_by_src)


async def require_file_source(
    ctx: UpcomingContext, source_id: str
) -> list[str]:
    """Validate source exists and is type file, returning its NAS files."""
    source = await ctx.db.run(ctx.db.get_source, source_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    if source.type != "file":
        raise ApiError(400, "validation_error")
    return await list_files_safe(ctx.resolver, source)


async def require_source_exists(
    ctx: UpcomingContext,
    source_id: str | None,
) -> None:
    """Raise 404 source_not_found if optional source_id does not exist."""
    if source_id is None:
        return
    src = await ctx.db.run(ctx.db.get_source, source_id)
    if src is None:
        raise ApiError(404, "source_not_found")


def snapshot_consumed(
    runtime: EngineRuntime, program_id: str
) -> dict[tuple[str, str], set[str]]:
    """Copy per-slot consumed source sets for lock-safe projection."""
    cmap = runtime.consumed_map_for(program_id)
    return {k: set(v) for k, v in cmap.items()}
