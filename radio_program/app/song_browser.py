from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING

from app import db_song_ratings
from app.db import Database
from app.db_metadata import FileMetadataRow
from app.errors import ApiError
from app.manual_queue import MAX_MANUAL_QUEUE
from app.models import Source
from app.models_api import VoteResponse
from app.models_songs import (
    FolderRateRequest,
    FolderRateResponse,
    SongBrowserResponse,
    SongDetailsResponse,
    SongRateRequest,
)
from app.song_mappers import (
    compose_song_details,
    to_tree_entry,
    to_vote_response,
)
from app.song_probe import SongAudioInfo, probe_song_info
from app.song_validation import (
    check_folder_path,
    match_folder_files,
    resolve_file_source,
    validate_song_file,
)
from app.sources import SourceResolver
from app.sources_media import SourceResolveError
from app.vote_bridge import TrackVote

if TYPE_CHECKING:
    from app.routes.deps import AppServices

SongProbeFn = Callable[[Path], Awaitable[SongAudioInfo]]

__all__ = [
    "SongProbeFn",
    "apply_folder_rating",
    "apply_single_rating",
    "build_song_browser",
    "build_song_details",
    "match_folder_files",
    "resolve_file_source",
    "validate_song_file",
]


def _load_tree_tables(
    db: Database, files: list[str], now_iso: str
) -> tuple[
    dict[str, TrackVote],
    dict[str, db_song_ratings.SongPlayStats],
    dict[str, FileMetadataRow],
]:
    """Fetch votes, play stats, and cached durations for tree files."""
    votes = {v.file_path: v for v in db.history.list_votes(now_iso)}
    stats = db_song_ratings.list_music_play_stats(db)
    meta = db.metadata.get_many(files)
    return votes, stats, meta


async def _scan_source(
    resolver: SourceResolver, source: Source, refresh: bool
) -> list[str]:
    """List relative audio files for source or translate path errors."""
    try:
        return await resolver.list_nas_files(
            source.path or "", bypass_cache=refresh
        )
    except SourceResolveError as exc:
        raise ApiError(400, exc.code, exc.detail) from exc


async def _manual_count(svc: "AppServices") -> int:
    """Return manual queue item count for the currently active program."""
    prog = await svc.db.run(svc.db.get_active_program)
    return len(svc.engine.upcoming.ctx.runtime.manual_queue_for(prog.id))


async def build_song_browser(
    svc: "AppServices", source_id: str | None, refresh: bool
) -> SongBrowserResponse:
    """Load Song Browser tree rows for a root file source."""
    source = await svc.db.run(resolve_file_source, svc.db, source_id)
    if source is None:
        return SongBrowserResponse(manual_queue_limit=MAX_MANUAL_QUEUE)
    files = await _scan_source(svc.resolver, source, refresh)
    votes, stats, meta = await svc.db.run(
        _load_tree_tables, svc.db, files, svc.engine.now_iso()
    )
    entries = [
        to_tree_entry(
            fp,
            votes.get(fp),
            stats.get(fp),
            meta[fp].duration_sec if fp in meta else None,
        )
        for fp in files
    ]
    return SongBrowserResponse(
        source_id=source.id,
        source_name=source.name,
        source_path=source.path or "",
        songs=entries,
        manual_queue_count=await _manual_count(svc),
        manual_queue_limit=MAX_MANUAL_QUEUE,
    )


def _save_probed_duration(
    db: Database, fp: str, stat_pair: tuple[int, int], dur: float | None
) -> None:
    """Persist probed duration into file_metadata when available."""
    if dur is None or dur <= 0.0:
        return
    mtime_ns, size = stat_pair
    db.metadata.upsert(FileMetadataRow(fp, mtime_ns, size, dur))


async def _require_file_source(
    svc: "AppServices", source_id: str | None
) -> Source:
    """Resolve source_id or raise 404 ApiError if no matching file source."""
    source = await svc.db.run(resolve_file_source, svc.db, source_id)
    if source is None:
        raise ApiError(404, "source_not_found")
    return source


async def _probe_and_cache(
    svc: "AppServices", fp: str, full: Path, probe_fn: SongProbeFn
) -> tuple[int, SongAudioInfo]:
    """Stat file, probe tags/audio info, and persist duration if known."""
    st_info = full.stat()
    info = await probe_fn(full)
    stat_pair = (st_info.st_mtime_ns, st_info.st_size)
    await svc.db.run(
        _save_probed_duration, svc.db, fp, stat_pair, info.duration_sec
    )
    return st_info.st_size, info


async def build_song_details(
    svc: "AppServices",
    source_id: str,
    file_path: str,
    probe_fn: SongProbeFn = probe_song_info,
) -> SongDetailsResponse:
    """Inspect tags, audio properties, vote state, and play stats for song."""
    source = await _require_file_source(svc, source_id)
    fp, full = validate_song_file(svc.resolver, source, file_path)
    size_bytes, info = await _probe_and_cache(svc, fp, full, probe_fn)
    vote = await svc.db.run(
        svc.db.history.get_vote_state, fp, svc.engine.now_iso()
    )
    play = await svc.db.run(db_song_ratings.get_music_play_stats, svc.db, fp)
    return compose_song_details(source, (fp, size_bytes), info, (vote, play))


async def apply_single_rating(
    svc: "AppServices", req: SongRateRequest
) -> VoteResponse:
    """Validate song path, save exact rating level, and sync live decks."""
    source = await _require_file_source(svc, req.source_id)
    fp, _ = validate_song_file(svc.resolver, source, req.file_path)
    clean = req.model_copy(update={"source_id": source.id, "file_path": fp})
    state, gen = await svc.db.run(
        db_song_ratings.set_song_vote_level,
        svc.db,
        clean,
        svc.engine.now_iso(),
    )
    await svc.engine.apply_vote(state, gen)
    return to_vote_response(state)


async def _rate_targets_and_sync(
    svc: "AppServices",
    source: Source,
    targets: list[str],
    req: FolderRateRequest,
) -> db_song_ratings.BulkRateOutcome:
    """Persist bulk folder ratings and notify engine if any changed."""
    spec = db_song_ratings.BulkRateSpec(
        targets, source.id, req.level, svc.engine.now_iso(), req.overwrite_rated
    )
    outcome = await svc.db.run(db_song_ratings.rate_folder_songs, svc.db, spec)
    if outcome.updated:
        await svc.engine.apply_votes_bulk(outcome.updated, outcome.votes_gen)
    return outcome


async def apply_folder_rating(
    svc: "AppServices", req: FolderRateRequest
) -> FolderRateResponse:
    """Rate unrated or all files inside req.folder_path recursively."""
    source = await _require_file_source(svc, req.source_id)
    norm = check_folder_path(svc.resolver, source, req.folder_path)
    files = await _scan_source(svc.resolver, source, refresh=False)
    targets = match_folder_files(files, norm)
    outcome = await _rate_targets_and_sync(svc, source, targets, req)
    return FolderRateResponse(
        source_id=source.id,
        folder_path=norm,
        level=req.level,
        overwrite_rated=req.overwrite_rated,
        rated_count=outcome.rated_count,
        skipped_count=outcome.skipped_count,
        updated_votes=[to_vote_response(st) for st in outcome.updated],
    )
