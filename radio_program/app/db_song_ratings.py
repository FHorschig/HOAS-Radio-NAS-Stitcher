import sqlite3
from dataclasses import dataclass

from app.db import Database
from app.db_votes import UPSERT_SONG_VOTE_SQL
from app.models_songs import SongRateRequest
from app.vote_bridge import TrackVote, compute_vote_level

CHUNK_SIZE = 500


@dataclass(frozen=True)
class SongPlayStats:
    """Global aggregated play count and latest timestamp for one file."""

    file_path: str
    play_count: int = 0
    last_played_at: str | None = None


@dataclass(frozen=True)
class BulkRateOutcome:
    """Result of rating all unrated files inside a folder transaction."""

    rated_count: int
    skipped_count: int
    updated: list[TrackVote]
    votes_gen: int


def _upsert_params(
    state: TrackVote, source_id: str | None, now_iso: str
) -> tuple[str, str | None, int, int, float, str | None, str]:
    """Build SQL parameter tuple for song_votes upsert."""
    return (
        state.file_path,
        source_id,
        state.vote,
        state.like_count,
        state.hotness,
        state.hotness_updated_at,
        now_iso,
    )


def _fetch_rated_chunk(conn: sqlite3.Connection, chunk: list[str]) -> set[str]:
    """Return file paths in chunk that already carry a non-neutral rating."""
    marks = ",".join("?" for _ in chunk)
    rows = conn.execute(
        f"SELECT file_path FROM song_votes "
        f"WHERE file_path IN ({marks}) AND (vote != 0 OR like_count > 0)",
        chunk,
    ).fetchall()
    return {str(row["file_path"]) for row in rows}


def _fetch_rated_paths(conn: sqlite3.Connection, paths: list[str]) -> set[str]:
    """Return subset of paths that are already liked or disliked."""
    rated: set[str] = set()
    for idx in range(0, len(paths), CHUNK_SIZE):
        rated.update(_fetch_rated_chunk(conn, paths[idx : idx + CHUNK_SIZE]))
    return rated


def _dedup_paths(file_paths: list[str]) -> list[str]:
    """Strip blanks and deduplicate relative file paths preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in file_paths:
        cleaned = raw.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def set_song_vote_level(
    db: Database, req: SongRateRequest, now_iso: str
) -> tuple[TrackVote, int]:
    """Persist an exact rating level (-1, 0, 1..4) and bump votes_gen."""
    nxt = compute_vote_level(req.file_path, req.level, now_iso)
    params = _upsert_params(nxt, req.source_id, now_iso)
    with db.pool.lock, db.io_gate.shared():
        conn = db.pool.get()
        with conn:
            conn.execute(UPSERT_SONG_VOTE_SQL, params)
            db.history.votes_gen += 1
            return nxt, db.history.votes_gen


def _partition_unrated(
    unique: list[str], rated: set[str]
) -> tuple[list[str], int]:
    """Split unique paths into unrated list and already-rated skip count."""
    targets = [p for p in unique if p not in rated]
    return targets, len(unique) - len(targets)


def _apply_bulk_in_tx(
    conn: sqlite3.Connection,
    targets: list[str],
    source_id: str | None,
    meta: tuple[int, str],
) -> list[TrackVote]:
    """Compute and upsert rating level for every target path inside tx."""
    level, now_iso = meta
    updated = [compute_vote_level(p, level, now_iso) for p in targets]
    rows = [_upsert_params(st, source_id, now_iso) for st in updated]
    conn.executemany(UPSERT_SONG_VOTE_SQL, rows)
    return updated


def _run_bulk_rate_tx(
    db: Database,
    unique: list[str],
    source_id: str | None,
    meta: tuple[int, str],
) -> BulkRateOutcome:
    """Execute unrated-only bulk rating inside one SQLite transaction."""
    conn = db.pool.get()
    with conn:
        targets, skipped = _partition_unrated(
            unique, _fetch_rated_paths(conn, unique)
        )
        updated = _apply_bulk_in_tx(conn, targets, source_id, meta)
        if updated:
            db.history.votes_gen += 1
        return BulkRateOutcome(
            len(updated), skipped, updated, db.history.votes_gen
        )


def rate_unrated_songs(
    db: Database,
    paths: list[str],
    source_id: str | None,
    level: int,
    now_iso: str,
) -> BulkRateOutcome:
    """Rate only unrated paths in one SQLite transaction and bump gen."""
    unique = _dedup_paths(paths)
    if not unique:
        return BulkRateOutcome(0, 0, [], db.history.votes_gen)
    with db.pool.lock, db.io_gate.shared():
        return _run_bulk_rate_tx(db, unique, source_id, (level, now_iso))


def list_music_play_stats(db: Database) -> dict[str, SongPlayStats]:
    """Return global play counts and latest play timestamps across programs."""
    with db.io_gate.shared():
        conn = db.pool.get()
        rows = conn.execute(
            "SELECT file_path, SUM(play_count) AS total, "
            "MAX(last_played_at) AS latest "
            "FROM music_play_counts GROUP BY file_path"
        ).fetchall()
    return {
        str(r["file_path"]): SongPlayStats(
            file_path=str(r["file_path"]),
            play_count=int(r["total"] or 0),
            last_played_at=str(r["latest"]) if r["latest"] else None,
        )
        for r in rows
    }


def get_music_play_stats(db: Database, file_path: str) -> SongPlayStats:
    """Return aggregated play count and last_played_at for one file path."""
    with db.io_gate.shared():
        conn = db.pool.get()
        row = conn.execute(
            "SELECT COALESCE(SUM(play_count), 0) AS total, "
            "MAX(last_played_at) AS latest "
            "FROM music_play_counts WHERE file_path = ?",
            (file_path,),
        ).fetchone()
    latest = str(row["latest"]) if row and row["latest"] else None
    total = int(row["total"]) if row else 0
    return SongPlayStats(file_path, total, latest)
