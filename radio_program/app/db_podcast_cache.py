import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

from app import db_settings
from app.db_history import ConnFactory
from app.models_cache import CachedEpisodeItem, PodcastCacheKey
from app.scheduler import EpisodeInfo

_CACHE_SELECT_SQL = (
    "SELECT c.source_id, COALESCE(s.name, c.source_id) AS source_name, "
    "c.episode_guid, c.file_name, c.episode_title, c.episode_url, "
    "c.published_at, c.duration_sec, c.file_size_bytes, c.downloaded_at, "
    "EXISTS(SELECT 1 FROM podcast_played_episodes p "
    "WHERE p.source_id = c.source_id AND p.episode_guid = c.episode_guid) "
    "AS is_played "
    "FROM podcast_episode_cache c "
    "LEFT JOIN sources s ON s.id = c.source_id"
)

_UPSERT_SQL = (
    "INSERT INTO podcast_episode_cache "
    "(source_id, episode_guid, file_name, episode_title, episode_url, "
    "published_at, duration_sec, file_size_bytes, downloaded_at) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(source_id, episode_guid) DO UPDATE SET "
    "file_name = excluded.file_name, "
    "episode_title = excluded.episode_title, "
    "episode_url = excluded.episode_url, "
    "published_at = excluded.published_at, "
    "duration_sec = COALESCE(excluded.duration_sec, "
    "podcast_episode_cache.duration_sec), "
    "file_size_bytes = excluded.file_size_bytes, "
    "downloaded_at = excluded.downloaded_at"
)


@dataclass(frozen=True)
class CachedEpisodeUpsert:
    """Typed parameter record for upserting a cached podcast episode."""

    source_id: str
    file_name: str
    file_size_bytes: int
    episode: EpisodeInfo


def _row_to_item(row: sqlite3.Row) -> CachedEpisodeItem:
    """Convert a SQLite podcast_episode_cache row into CachedEpisodeItem."""
    dur = row["duration_sec"]
    return CachedEpisodeItem(
        source_id=str(row["source_id"]),
        source_name=str(row["source_name"]),
        episode_guid=str(row["episode_guid"]),
        file_name=str(row["file_name"]),
        episode_title=str(row["episode_title"]),
        episode_url=str(row["episode_url"]),
        published_at=row["published_at"],
        duration_sec=float(dur) if dur is not None else None,
        file_size_bytes=int(row["file_size_bytes"]),
        downloaded_at=str(row["downloaded_at"]),
        is_played=bool(row["is_played"]),
    )


def _delete_one_key(
    conn: sqlite3.Connection, key: PodcastCacheKey
) -> str | None:
    """Delete a single cached episode row, returning its file_name if found."""
    row = conn.execute(
        "SELECT file_name FROM podcast_episode_cache "
        "WHERE source_id = ? AND episode_guid = ?",
        (key.source_id, key.episode_guid),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "DELETE FROM podcast_episode_cache "
        "WHERE source_id = ? AND episode_guid = ?",
        (key.source_id, key.episode_guid),
    )
    return str(row[0])


def _upsert_args(record: CachedEpisodeUpsert) -> tuple[object, ...]:
    """Build SQL parameter tuple for podcast_episode_cache upsert."""
    ep = record.episode
    pub_iso = ep.published_at.isoformat() if ep.published_at else None
    now = datetime.now(timezone.utc).isoformat()
    return (
        record.source_id,
        ep.guid,
        record.file_name,
        ep.title,
        ep.url,
        pub_iso,
        ep.duration_sec,
        max(0, record.file_size_bytes),
        now,
    )


class PodcastCacheStore:
    """Thread-safe SQLite store for cached podcast audio metadata."""

    def __init__(self, connect: ConnFactory, lock: threading.Lock) -> None:
        """Bind connection factory and write lock from Database."""
        self._connect = connect
        self._lock = lock

    def get(
        self, source_id: str, episode_guid: str
    ) -> CachedEpisodeItem | None:
        """Fetch one cached podcast episode entry or None."""
        with self._connect() as conn:
            row = conn.execute(
                f"{_CACHE_SELECT_SQL} "
                "WHERE c.source_id = ? AND c.episode_guid = ?",
                (source_id, episode_guid),
            ).fetchone()
        return _row_to_item(row) if row is not None else None

    def upsert(self, record: CachedEpisodeUpsert) -> CachedEpisodeItem:
        """Insert or update a cached podcast episode record."""
        args = _upsert_args(record)
        with self._lock, self._connect() as conn:
            conn.execute(_UPSERT_SQL, args)
        item = self.get(record.source_id, record.episode.guid)
        assert item is not None
        return item

    def list_all(self) -> list[CachedEpisodeItem]:
        """List all cached podcast episodes newest-downloaded first."""
        with self._connect() as conn:
            rows = conn.execute(
                f"{_CACHE_SELECT_SQL} "
                "ORDER BY c.downloaded_at DESC, c.episode_title ASC"
            ).fetchall()
        return [_row_to_item(r) for r in rows]

    def delete_many(self, keys: list[PodcastCacheKey]) -> list[str]:
        """Delete matching rows atomically and return removed file_names."""
        if not keys:
            return []
        deleted: list[str] = []
        with self._lock, self._connect() as conn:
            for key in keys:
                fname = _delete_one_key(conn, key)
                if fname is not None:
                    deleted.append(fname)
        return deleted

    def list_played_guids(self, source_id: str) -> set[str]:
        """Return all episode GUIDs played for source_id across programs."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT episode_guid FROM podcast_played_episodes "
                "WHERE source_id = ?",
                (source_id,),
            ).fetchall()
        return {str(r[0]) for r in rows}

    def get_auto_delete(self) -> bool:
        """Return whether played podcast episodes are auto-deleted."""
        with self._connect() as conn:
            return db_settings.read_auto_delete_played(conn)

    def set_auto_delete(self, enabled: bool) -> bool:
        """Persist auto_delete_played_episodes flag cleanly."""
        with self._lock, self._connect() as conn:
            return db_settings.save_auto_delete_played(conn, enabled)
