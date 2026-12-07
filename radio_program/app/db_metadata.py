import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

from app.db_history import ConnFactory

CHUNK_SIZE = 500


@dataclass(frozen=True)
class FileMetadataRow:
    """Cached audio duration bound to file mtime_ns and byte size."""

    file_path: str
    mtime_ns: int
    file_size: int
    duration_sec: float | None


def _row_to_model(row: sqlite3.Row) -> FileMetadataRow:
    """Convert a SQLite row into FileMetadataRow."""
    raw_dur = row["duration_sec"]
    return FileMetadataRow(
        file_path=str(row["file_path"]),
        mtime_ns=int(row["mtime_ns"]),
        file_size=int(row["file_size"]),
        duration_sec=float(raw_dur) if raw_dur is not None else None,
    )


def _fetch_chunk(
    conn: sqlite3.Connection,
    chunk: list[str],
) -> dict[str, FileMetadataRow]:
    """Fetch a single SQLite IN-clause batch of file_metadata rows."""
    marks = ",".join("?" for _ in chunk)
    rows = conn.execute(
        f"SELECT file_path, mtime_ns, file_size, duration_sec "
        f"FROM file_metadata WHERE file_path IN ({marks})",
        chunk,
    ).fetchall()
    return {str(row["file_path"]): _row_to_model(row) for row in rows}


_UPSERT_SQL = (
    "INSERT INTO file_metadata "
    "(file_path, mtime_ns, file_size, duration_sec, updated_at) "
    "VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT(file_path) DO UPDATE SET "
    "mtime_ns = excluded.mtime_ns, "
    "file_size = excluded.file_size, "
    "duration_sec = excluded.duration_sec, "
    "updated_at = excluded.updated_at"
)


class FileMetadataStore:
    """Thread-safe SQLite store for probed local track durations."""

    def __init__(self, connect: ConnFactory, lock: threading.Lock) -> None:
        """Bind connection factory and write lock from Database."""
        self._connect = connect
        self._lock = lock

    def get(self, file_path: str) -> FileMetadataRow | None:
        """Fetch cached file metadata by relative file_path or None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT file_path, mtime_ns, file_size, duration_sec "
                "FROM file_metadata WHERE file_path = ?",
                (file_path,),
            ).fetchone()
        return _row_to_model(row) if row is not None else None

    def get_many(self, file_paths: list[str]) -> dict[str, FileMetadataRow]:
        """Fetch cached file metadata for multiple file paths."""
        if not file_paths:
            return {}
        out: dict[str, FileMetadataRow] = {}
        with self._connect() as conn:
            for idx in range(0, len(file_paths), CHUNK_SIZE):
                chunk = file_paths[idx : idx + CHUNK_SIZE]
                out.update(_fetch_chunk(conn, chunk))
        return out

    def upsert(self, row: FileMetadataRow) -> None:
        """Insert or update one file_metadata record."""
        self.upsert_many([row])

    def upsert_many(self, rows: list[FileMetadataRow]) -> None:
        """Insert or update multiple file_metadata records atomically."""
        if not rows:
            return
        now = datetime.now(timezone.utc).isoformat()
        params = [
            (r.file_path, r.mtime_ns, r.file_size, r.duration_sec, now)
            for r in rows
        ]
        with self._lock, self._connect() as conn:
            conn.executemany(_UPSERT_SQL, params)
