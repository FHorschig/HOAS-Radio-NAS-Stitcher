import sqlite3
from datetime import datetime, timezone

from app.models_api import VoteRequest
from app.vote_bridge import (
    TrackVote,
    compute_vote_transition,
    evaluate_vote_state,
)

HOTNESS_MAX = 4.0
LegacyRow = tuple[str | None, int, str]
CollapsedRow = tuple[str, str | None, int, int, float, str | None, str]

_CREATE_NEW_SQL = (
    "CREATE TABLE song_votes_new ("
    "file_path          TEXT PRIMARY KEY,"
    "source_id          TEXT REFERENCES sources(id) ON DELETE SET NULL,"
    "vote               INTEGER NOT NULL DEFAULT 0 CHECK (vote IN (-1, 0, 1)),"
    "like_count         INTEGER NOT NULL DEFAULT 0,"
    "hotness            REAL NOT NULL DEFAULT 0.0,"
    "hotness_updated_at TEXT,"
    "updated_at         TEXT NOT NULL"
    ")"
)
_LEGACY_SELECT_SQL = (
    "SELECT file_path, source_id, vote, updated_at "
    "FROM song_votes ORDER BY updated_at DESC, program_id ASC"
)
_INSERT_NEW_SQL = (
    "INSERT INTO song_votes_new "
    "(file_path, source_id, vote, like_count, hotness, "
    "hotness_updated_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
)
_SELECT_ONE_SQL = (
    "SELECT file_path, vote, like_count, hotness, hotness_updated_at "
    "FROM song_votes WHERE file_path = ?"
)
_SELECT_ALL_SQL = (
    "SELECT file_path, vote, like_count, hotness, hotness_updated_at "
    "FROM song_votes"
)
UPSERT_SONG_VOTE_SQL = (
    "INSERT INTO song_votes "
    "(file_path, source_id, vote, like_count, hotness, "
    "hotness_updated_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(file_path) DO UPDATE SET "
    "source_id = COALESCE(excluded.source_id, song_votes.source_id),"
    "vote = excluded.vote,"
    "like_count = excluded.like_count,"
    "hotness = excluded.hotness,"
    "hotness_updated_at = excluded.hotness_updated_at,"
    "updated_at = excluded.updated_at"
)


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _vote_columns(conn: sqlite3.Connection) -> set[str]:
    """Return column names currently present on song_votes."""
    rows = conn.execute("PRAGMA table_info(song_votes)").fetchall()
    return {str(row[1]) for row in rows}


def _add_missing_columns(conn: sqlite3.Connection, cols: set[str]) -> None:
    """Idempotently add missing hotness columns on global song_votes."""
    if "like_count" not in cols:
        conn.execute(
            "ALTER TABLE song_votes ADD COLUMN like_count "
            "INTEGER NOT NULL DEFAULT 0"
        )
    if "hotness" not in cols:
        conn.execute(
            "ALTER TABLE song_votes "
            "ADD COLUMN hotness REAL NOT NULL DEFAULT 0.0"
        )
    if "hotness_updated_at" not in cols:
        conn.execute(
            "ALTER TABLE song_votes ADD COLUMN hotness_updated_at TEXT"
        )


def _legacy_meta(rows: list[LegacyRow]) -> tuple[str | None, str]:
    """Extract first non-null source_id and latest updated_at from rows."""
    updated_at = rows[0][2] if rows else _utc_now_iso()
    source_id = next((r[0] for r in rows if r[0] is not None), None)
    return source_id, updated_at


def _collapse_likes(
    file_path: str,
    meta: tuple[str | None, str],
    rows: list[LegacyRow],
) -> CollapsedRow:
    """Collapse legacy positive votes for one file_path into global state."""
    likes = [r for r in rows if r[1] > 0]
    count = len(likes)
    hotness = min(HOTNESS_MAX, float(count))
    hot_at = likes[0][2] if likes else meta[1]
    return (file_path, meta[0], 1, count, hotness, hot_at, meta[1])


def _collapse_legacy(file_path: str, rows: list[LegacyRow]) -> CollapsedRow:
    """Collapse ordered legacy rows for one file_path into one global row."""
    meta = _legacy_meta(rows)
    nonzero = next((r[1] for r in rows if r[1] != 0), 0)
    if nonzero < 0:
        return (file_path, meta[0], -1, 0, 0.0, None, meta[1])
    if nonzero > 0:
        return _collapse_likes(file_path, meta, rows)
    return (file_path, meta[0], 0, 0, 0.0, None, meta[1])


def _fetch_legacy_groups(
    conn: sqlite3.Connection,
) -> dict[str, list[LegacyRow]]:
    """Load legacy per-program vote rows grouped cleanly by file_path."""
    rows = conn.execute(_LEGACY_SELECT_SQL).fetchall()
    grouped: dict[str, list[LegacyRow]] = {}
    for row in rows:
        item = (row["source_id"], int(row["vote"]), str(row["updated_at"]))
        grouped.setdefault(str(row["file_path"]), []).append(item)
    return grouped


def _exec_global_migration(conn: sqlite3.Connection) -> None:
    """Execute DDL and backfill steps inside an active transaction."""
    conn.execute("DROP TABLE IF EXISTS song_votes_new")
    conn.execute(_CREATE_NEW_SQL)
    for file_path, items in _fetch_legacy_groups(conn).items():
        conn.execute(_INSERT_NEW_SQL, _collapse_legacy(file_path, items))
    conn.execute("DROP TABLE song_votes")
    conn.execute("ALTER TABLE song_votes_new RENAME TO song_votes")


def _begin_immediate(conn: sqlite3.Connection) -> bool:
    """Start an IMMEDIATE SQLite transaction if not already active."""
    if conn.in_transaction:
        return False
    conn.execute("BEGIN IMMEDIATE")
    return True


def _rollback_if_active(conn: sqlite3.Connection) -> None:
    """Roll back active SQLite transaction if still open."""
    if conn.in_transaction:
        conn.rollback()


def _commit_if_started(conn: sqlite3.Connection, started: bool) -> None:
    """Commit transaction started by migration helper."""
    if started and conn.in_transaction:
        conn.commit()


def _run_global_migration(conn: sqlite3.Connection) -> None:
    """Convert legacy per-program song_votes atomically in place."""
    started = _begin_immediate(conn)
    try:
        _exec_global_migration(conn)
    except sqlite3.Error:
        _rollback_if_active(conn)
        raise
    _commit_if_started(conn, started)


def migrate_song_votes_global(conn: sqlite3.Connection) -> None:
    """Idempotently migrate song_votes to global file_path-keyed schema."""
    cols = _vote_columns(conn)
    if "program_id" not in cols:
        _add_missing_columns(conn, cols)
        return
    _run_global_migration(conn)


def _row_to_vote(row: sqlite3.Row, now_iso: str) -> TrackVote:
    """Hydrate a song_votes SQLite row into decayed TrackVote."""
    raw = TrackVote(
        file_path=str(row["file_path"]),
        vote=-1 if int(row["vote"]) < 0 else (1 if int(row["vote"]) > 0 else 0),
        like_count=int(row["like_count"]),
        hotness=float(row["hotness"]),
        hotness_updated_at=(
            str(row["hotness_updated_at"])
            if row["hotness_updated_at"] is not None
            else None
        ),
    )
    return evaluate_vote_state(raw, now_iso)


def _upsert_params(
    nxt: TrackVote, source_id: str | None, now_iso: str
) -> CollapsedRow:
    """Build ordered SQL parameter tuple for song_votes upsert."""
    return (
        nxt.file_path,
        source_id,
        nxt.vote,
        nxt.like_count,
        nxt.hotness,
        nxt.hotness_updated_at,
        now_iso,
    )


def upsert_vote_row(
    conn: sqlite3.Connection, req: VoteRequest, now_iso: str
) -> TrackVote:
    """Apply and persist a global song vote transition inside transaction."""
    existing = conn.execute(_SELECT_ONE_SQL, (req.file_path,)).fetchone()
    prev = _row_to_vote(existing, now_iso) if existing is not None else None
    nxt = compute_vote_transition(prev, req.file_path, req.vote, now_iso)
    conn.execute(
        UPSERT_SONG_VOTE_SQL, _upsert_params(nxt, req.source_id, now_iso)
    )
    return nxt


def fetch_vote_row(
    conn: sqlite3.Connection, file_path: str, now_iso: str
) -> TrackVote:
    """Return global TrackVote for file_path evaluated at now_iso."""
    row = conn.execute(_SELECT_ONE_SQL, (file_path,)).fetchone()
    if row is None:
        return TrackVote(file_path=file_path)
    return _row_to_vote(row, now_iso)


def list_vote_rows(conn: sqlite3.Connection, now_iso: str) -> list[TrackVote]:
    """Return all persisted global TrackVote rows evaluated at now_iso."""
    rows = conn.execute(_SELECT_ALL_SQL).fetchall()
    return [_row_to_vote(row, now_iso) for row in rows]
