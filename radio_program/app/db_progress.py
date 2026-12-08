import sqlite3
from dataclasses import dataclass

MIN_RESUME_SEC = 2.0
END_MARGIN_SEC = 5.0


@dataclass(frozen=True)
class PodcastProgressRecord:
    """Data required to persist mid-episode podcast playback progress."""

    program_id: str
    source_id: str
    episode_guid: str
    position_sec: float
    duration_sec: float | None = None


def upsert_progress_row(
    conn: sqlite3.Connection,
    rec: PodcastProgressRecord,
    now_iso: str,
) -> None:
    """Insert or update saved playback position for a podcast episode."""
    pos = max(0.0, rec.position_sec)
    if pos < MIN_RESUME_SEC:
        return
    conn.execute(
        "INSERT INTO podcast_episode_progress "
        "(program_id, source_id, episode_guid, position_sec, "
        "duration_sec, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(program_id, source_id, episode_guid) DO UPDATE SET "
        "position_sec = excluded.position_sec, "
        "duration_sec = COALESCE(excluded.duration_sec, "
        "podcast_episode_progress.duration_sec), "
        "updated_at = excluded.updated_at",
        (
            rec.program_id,
            rec.source_id,
            rec.episode_guid,
            pos,
            rec.duration_sec,
            now_iso,
        ),
    )


def fetch_progress_sec(
    conn: sqlite3.Connection,
    program_id: str,
    source_id: str,
    episode_guid: str,
) -> float:
    """Return resumable position_sec or 0.0 if played/missing/near EOF."""
    played = conn.execute(
        "SELECT 1 FROM podcast_played_episodes "
        "WHERE program_id = ? AND source_id = ? AND episode_guid = ?",
        (program_id, source_id, episode_guid),
    ).fetchone()
    if played is not None:
        return 0.0
    row = conn.execute(
        "SELECT position_sec, duration_sec FROM podcast_episode_progress "
        "WHERE program_id = ? AND source_id = ? AND episode_guid = ?",
        (program_id, source_id, episode_guid),
    ).fetchone()
    return _clamp_resume(row)


def _clamp_resume(row: sqlite3.Row | None) -> float:
    """Validate saved position row against minimum and end-margin thresholds."""
    if row is None:
        return 0.0
    pos = float(row["position_sec"])
    dur = float(row["duration_sec"]) if row["duration_sec"] is not None else 0.0
    if pos < MIN_RESUME_SEC or (
        dur > END_MARGIN_SEC and pos >= dur - END_MARGIN_SEC
    ):
        return 0.0
    return pos


def delete_progress_row(
    conn: sqlite3.Connection,
    program_id: str,
    source_id: str,
    episode_guid: str,
) -> None:
    """Delete any saved playback progress for a podcast episode."""
    conn.execute(
        "DELETE FROM podcast_episode_progress "
        "WHERE program_id = ? AND source_id = ? AND episode_guid = ?",
        (program_id, source_id, episode_guid),
    )
