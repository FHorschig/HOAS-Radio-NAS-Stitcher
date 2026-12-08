import sqlite3
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from app import db_progress
from app.db_progress import PodcastProgressRecord
from app.errors import ApiError
from app.models_api import (
    MusicPlayCountEntry,
    PodcastPlayedEntry,
    ProgramHistoryResponse,
    RadioHistoryEntry,
    VoteRequest,
)

ConnFactory = Callable[[], AbstractContextManager[sqlite3.Connection]]


@dataclass(frozen=True)
class PodcastPlayedRecord:
    """Data required to persist a played podcast episode."""

    program_id: str
    source_id: str
    episode_guid: str
    episode_title: str | None
    episode_url: str | None
    published_at: str | None


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _fetch_radio(
    conn: sqlite3.Connection,
    program_id: str,
) -> list[RadioHistoryEntry]:
    """Fetch recent radio history entries for a program."""
    rows = conn.execute(
        "SELECT source_id, started_at, ended_at FROM radio_history "
        "WHERE program_id = ? ORDER BY started_at DESC LIMIT 50",
        (program_id,),
    ).fetchall()
    return [RadioHistoryEntry(**dict(row)) for row in rows]


def _fetch_music(
    conn: sqlite3.Connection,
    program_id: str,
) -> list[MusicPlayCountEntry]:
    """Fetch top music play counts for a program."""
    rows = conn.execute(
        "SELECT file_path, source_id, play_count, last_played_at "
        "FROM music_play_counts WHERE program_id = ? "
        "ORDER BY play_count DESC, last_played_at DESC LIMIT 50",
        (program_id,),
    ).fetchall()
    return [MusicPlayCountEntry(**dict(row)) for row in rows]


def _fetch_podcasts(
    conn: sqlite3.Connection,
    program_id: str,
) -> list[PodcastPlayedEntry]:
    """Fetch recently played podcast episodes for a program."""
    rows = conn.execute(
        "SELECT source_id, episode_guid, episode_title, episode_url, "
        "published_at, played_at FROM podcast_played_episodes "
        "WHERE program_id = ? ORDER BY played_at DESC LIMIT 50",
        (program_id,),
    ).fetchall()
    return [PodcastPlayedEntry(**dict(row)) for row in rows]


class HistoryStore:
    """Thread-safe SQLite repository for play history and song votes."""

    def __init__(self, connect: ConnFactory, lock: threading.Lock) -> None:
        """Bind connection factory and write lock from Database."""
        self._connect = connect
        self._lock = lock

    def start_radio(self, program_id: str, source_id: str) -> int:
        """Insert a new radio history row and return its row ID."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO radio_history "
                "(program_id, source_id, started_at, ended_at) "
                "VALUES (?, ?, ?, ?)",
                (program_id, source_id, now, now),
            )
            return int(cur.lastrowid or 0)

    def update_radio(self, row_id: int) -> None:
        """Update ended_at on an active radio history row."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE radio_history SET ended_at = ? WHERE id = ?",
                (now, row_id),
            )

    def increment_music(
        self,
        program_id: str,
        source_id: str | None,
        file_path: str,
    ) -> None:
        """Increment per-program play count for a local music file."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO music_play_counts "
                "(program_id, source_id, file_path, play_count, "
                "last_played_at) VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(program_id, file_path) DO UPDATE SET "
                "source_id = excluded.source_id, "
                "play_count = music_play_counts.play_count + 1, "
                "last_played_at = excluded.last_played_at",
                (program_id, source_id, file_path, now),
            )

    def record_podcast(self, record: PodcastPlayedRecord) -> None:
        """Idempotently record a played podcast episode and clear progress."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO podcast_played_episodes "
                "(program_id, source_id, episode_guid, episode_title, "
                "episode_url, published_at, played_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    record.program_id,
                    record.source_id,
                    record.episode_guid,
                    record.episode_title,
                    record.episode_url,
                    record.published_at,
                    now,
                ),
            )
            db_progress.delete_progress_row(
                conn,
                record.program_id,
                record.source_id,
                record.episode_guid,
            )

    def upsert_podcast_progress(self, record: PodcastProgressRecord) -> None:
        """Persist mid-episode playback position for a podcast episode."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            db_progress.upsert_progress_row(conn, record, now)

    def get_podcast_progress(
        self,
        program_id: str,
        source_id: str,
        episode_guid: str,
    ) -> float:
        """Return resumable position_sec or 0.0 if played/missing."""
        with self._connect() as conn:
            return db_progress.fetch_progress_sec(
                conn, program_id, source_id, episode_guid
            )

    def get_played_guids(self, program_id: str, source_id: str) -> set[str]:
        """Return played episode GUIDs for a program and podcast source."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT episode_guid FROM podcast_played_episodes "
                "WHERE program_id = ? AND source_id = ?",
                (program_id, source_id),
            ).fetchall()
        return {str(row["episode_guid"]) for row in rows}

    def upsert_vote(self, req: VoteRequest) -> None:
        """Insert or update a per-program vote for a local music file."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO song_votes "
                    "(program_id, file_path, source_id, vote, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(program_id, file_path) DO UPDATE SET "
                    "source_id = excluded.source_id, "
                    "vote = excluded.vote, "
                    "updated_at = excluded.updated_at",
                    (
                        req.program_id,
                        req.file_path,
                        req.source_id,
                        req.vote,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ApiError(404, "program_not_found") from exc

    def get_vote(
        self,
        program_id: str,
        file_path: str,
    ) -> Literal[-1, 0, 1]:
        """Return saved vote (-1, 0, or 1) for a program and file path."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT vote FROM song_votes "
                "WHERE program_id = ? AND file_path = ?",
                (program_id, file_path),
            ).fetchone()
        if row is None:
            return 0
        val = int(row["vote"])
        return -1 if val < 0 else (1 if val > 0 else 0)

    def get_program_history(self, program_id: str) -> ProgramHistoryResponse:
        """Return combined radio, music, and podcast history for a program."""
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM programs WHERE id = ?",
                (program_id,),
            ).fetchone()
            if exists is None:
                raise ApiError(404, "program_not_found")
            return ProgramHistoryResponse(
                radio=_fetch_radio(conn, program_id),
                music=_fetch_music(conn, program_id),
                podcasts=_fetch_podcasts(conn, program_id),
            )
