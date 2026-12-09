import asyncio
import sqlite3
import threading
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, TypeVar

from app import db_programs, db_queries, db_schema, db_sources
from app.db_history import HistoryStore
from app.db_metadata import FileMetadataStore
from app.errors import ApiError
from app.models import (
    Language,
    ProgramCreate,
    ProgramDetail,
    ProgramUpdate,
    Source,
    SourcePayload,
)
from app.models_api import FadeSettingsPayload, ProgramsListResponse

T = TypeVar("T")


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _open_connection(db_path: Path) -> sqlite3.Connection:
    """Open SQLite connection with row factory, FK enforcement, and timeout."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


class Database:
    """Thread-safe SQLite persistence layer with WAL and FK enforcement."""

    def __init__(self, db_path: Path) -> None:
        """Initialize SQLite schema and seed presets when empty."""
        self.db_path = db_path
        self._lock = threading.Lock()
        self.history = HistoryStore(self._connect, self._lock)
        self.metadata = FileMetadataStore(self._connect, self._lock)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection, committing on normal exit."""
        conn = _open_connection(self.db_path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        """Create tables in WAL mode and seed initial presets if empty."""
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(db_schema.SCHEMA_SQL)
            db_sources.migrate_source_content_columns(conn)
            db_programs.bootstrap_schema(conn, now)

    async def run(self, fn: Callable[..., T], *args: object) -> T:
        """Execute a synchronous DB method off the asyncio event loop."""
        return await asyncio.to_thread(fn, *args)

    def get_setting(self, key: str, default: str) -> str:
        """Read a single string value from the settings table."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row["value"]) if row is not None else default

    def get_language(self) -> Language:
        """Return persisted UI language ('de' or 'en')."""
        val = self.get_setting("language", "de")
        return "en" if val == "en" else "de"

    def set_language(self, language: Language) -> Language:
        """Persist UI language setting."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                ("language", language),
            )
        return language

    def fade_settings(
        self, payload: FadeSettingsPayload | None = None
    ) -> FadeSettingsPayload:
        """Read or update global and same-source crossfade durations."""
        if payload is None:
            with self._connect() as conn:
                return db_queries.fetch_fade_settings(conn)
        with self._lock, self._connect() as conn:
            return db_queries.save_fade_settings(
                conn,
                payload.crossfade_ms,
                payload.same_source_crossfade_ms,
            )

    def get_active_program_id(self) -> str:
        """Return the currently active program ID."""
        return self.get_setting(
            "active_program_id",
            db_schema.DEFAULT_PROGRAM_ID,
        )

    def set_active_program_id(self, program_id: str) -> ProgramDetail:
        """Activate an existing program or raise 404."""
        with self._lock, self._connect() as conn:
            program = db_queries.fetch_program_detail(conn, program_id)
            if program is None:
                raise ApiError(404, "program_not_found")
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                ("active_program_id", program_id),
            )
        return program

    def list_sources(self) -> list[Source]:
        """Return all saved audio sources and content items."""
        with self._connect() as conn:
            return db_sources.list_all_sources(conn)

    def list_root_sources(self) -> list[Source]:
        """Return only root audio sources."""
        with self._connect() as conn:
            return db_sources.list_root_sources(conn)

    def list_contents(
        self, parent_source_id: str | None = None
    ) -> list[Source]:
        """Return content subsets, optionally filtered by parent source."""
        with self._connect() as conn:
            return db_sources.list_contents(conn, parent_source_id)

    def get_source(self, source_id: str) -> Source | None:
        """Return a source or content item by ID or None."""
        with self._connect() as conn:
            return db_queries.fetch_source(conn, source_id)

    def create_source(self, payload: SourcePayload) -> Source:
        """Persist a new audio source."""
        with self._lock, self._connect() as conn:
            return db_queries.insert_source(conn, payload, _utc_now_iso())

    def update_source(self, source_id: str, payload: SourcePayload) -> Source:
        """Update an existing audio source."""
        with self._lock, self._connect() as conn:
            return db_queries.update_source_row(
                conn,
                source_id,
                payload,
                _utc_now_iso(),
            )

    def delete_source(self, source_id: str) -> None:
        """Delete an unused source or raise 400 source_in_use / 404."""
        with self._lock, self._connect() as conn:
            try:
                cur = conn.execute(
                    "DELETE FROM sources WHERE id = ?",
                    (source_id,),
                )
            except sqlite3.IntegrityError as exc:
                raise ApiError(400, "source_in_use") from exc
            if cur.rowcount == 0:
                raise ApiError(404, "source_not_found")

    def list_programs(self) -> ProgramsListResponse:
        """Return active program ID and all program summaries."""
        with self._connect() as conn:
            summaries = db_queries.fetch_program_summaries(conn)
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'active_program_id'"
            ).fetchone()
        active_id = str(row["value"]) if row else db_schema.DEFAULT_PROGRAM_ID
        return ProgramsListResponse(
            active_program_id=active_id,
            programs=summaries,
        )

    def get_program(self, program_id: str) -> ProgramDetail:
        """Return a ProgramDetail by ID or raise 404."""
        with self._connect() as conn:
            detail = db_queries.fetch_program_detail(conn, program_id)
        if detail is None:
            raise ApiError(404, "program_not_found")
        return detail

    def get_active_program(self) -> ProgramDetail:
        """Return the active ProgramDetail, falling back to first program."""
        active_id = self.get_active_program_id()
        with self._connect() as conn:
            detail = db_queries.fetch_program_detail(conn, active_id)
            if detail is not None:
                return detail
            row = conn.execute("SELECT id FROM programs LIMIT 1").fetchone()
            if row is None:
                raise ApiError(500, "no_programs_available")
            return db_queries.fetch_program_detail(conn, str(row["id"]))  # type: ignore[return-value]

    def create_program(self, payload: ProgramCreate) -> ProgramDetail:
        """Create a new program with empty slots."""
        with self._lock, self._connect() as conn:
            return db_programs.insert_program(conn, payload, _utc_now_iso())

    def update_program(
        self,
        program_id: str,
        payload: ProgramUpdate,
    ) -> ProgramDetail:
        """Atomically update a program and all its slots."""
        with self._lock, self._connect() as conn:
            return db_programs.update_program_txn(
                conn,
                program_id,
                payload,
                _utc_now_iso(),
            )

    def delete_program(self, program_id: str) -> bool:
        """Delete a program; return True if active program switched."""
        with self._lock, self._connect() as conn:
            return db_programs.delete_program_txn(conn, program_id)
