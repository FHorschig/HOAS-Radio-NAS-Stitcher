import asyncio
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, TypeVar

from app import (
    db_migrations,
    db_programs,
    db_queries,
    db_schema,
    db_settings,
    db_sources,
    db_votes,
)
from app.db_cache import DbCache, DbIoGate
from app.db_conn import ConnectionPool, apply_schema_ddl
from app.db_history import HistoryStore
from app.db_metadata import FileMetadataStore
from app.db_podcast_cache import PodcastCacheStore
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


def _apply_schema(conn: sqlite3.Connection, now: str) -> None:
    """Apply WAL pragma and run DDL, migrations, and seeds in one tx."""
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("BEGIN IMMEDIATE")
    apply_schema_ddl(conn, db_schema.SCHEMA_SQL)
    db_sources.migrate_source_content_columns(conn)
    db_migrations.migrate_slots(conn)
    db_votes.migrate_song_votes_global(conn)
    db_programs.bootstrap_schema(conn, now)


class Database:
    """Thread-safe SQLite persistence layer with WAL and FK enforcement."""

    def __init__(self, db_path: Path) -> None:
        """Initialize SQLite schema and seed presets when empty."""
        self.db_path = db_path
        self.pool = ConnectionPool(db_path)
        self.io_gate = DbIoGate()
        self.cache = DbCache()
        self._init_stores()
        self._init_schema()

    def _init_stores(self) -> None:
        """Initialize typed domain sub-stores sharing lock and connection."""
        self.history = HistoryStore(self._connect, self.pool.lock)
        self.metadata = FileMetadataStore(self._connect, self.pool.lock)
        self.podcast_cache = PodcastCacheStore(self._connect, self.pool.lock)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield persistent thread-local connection, committing on exit."""
        with self.io_gate.shared():
            conn = self.pool.get()
            with conn:
                yield conn

    def _read(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Execute a SQLite read helper inside an atomic WAL snapshot."""
        with self._connect() as conn:
            conn.execute("BEGIN DEFERRED")
            return fn(conn)

    def _write(
        self,
        fn: Callable[[sqlite3.Connection], T],
        invalidate: Callable[[], None],
    ) -> T:
        """Run a locked SQLite write transaction and invalidate cache."""
        with self.pool.lock:
            with self._connect() as conn:
                result = fn(conn)
            invalidate()
            return result

    def _init_schema(self) -> None:
        """Create tables in WAL mode and seed initial presets if empty."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        now = _utc_now_iso()
        try:
            self._write(lambda c: _apply_schema(c, now), self.cache.invalidate)
        except sqlite3.Error:
            self.pool.close()
            raise

    def _get_setting(self, key: str, default: str) -> str:
        """Read a single string value from the settings table."""
        return self._read(lambda c: db_settings.read_setting(c, key, default))

    async def run(self, fn: Callable[..., T], *args: object) -> T:
        """Execute a synchronous DB method off the asyncio event loop."""
        return await asyncio.to_thread(fn, *args)

    def get_language(self) -> Language:
        """Return persisted UI language ('de' or 'en')."""
        return self.cache.get_language(
            lambda: self._read(db_settings.read_language)
        )

    def set_language(self, language: Language) -> Language:
        """Persist UI language setting."""
        return self._write(
            lambda c: db_settings.save_language(c, language),
            self.cache.invalidate_language,
        )

    def get_fade_settings(self) -> FadeSettingsPayload:
        """Return global and same-source crossfade durations."""
        return self.cache.get_fade_settings(
            lambda: self._read(db_settings.fetch_fade_settings)
        )

    def set_fade_settings(
        self, payload: FadeSettingsPayload
    ) -> FadeSettingsPayload:
        """Persist global and same-source crossfade durations."""
        return self._write(
            lambda c: db_settings.save_fade_settings(
                c, payload.crossfade_ms, payload.same_source_crossfade_ms
            ),
            self.cache.invalidate_fade_settings,
        )

    def get_active_program_id(self) -> str:
        """Return the currently active program ID."""
        return self._get_setting(
            "active_program_id", db_schema.DEFAULT_PROGRAM_ID
        )

    def set_active_program_id(self, program_id: str) -> ProgramDetail:
        """Activate an existing program or raise 404."""
        return self._write(
            lambda c: db_queries.set_active_program_row(c, program_id),
            self.cache.invalidate_active_program,
        )

    def list_sources(self) -> list[Source]:
        """Return all saved audio sources and content items."""
        return self.cache.get_sources(
            lambda: self._read(db_sources.list_all_sources)
        )

    def list_root_sources(self) -> list[Source]:
        """Return only root audio sources."""
        return [s for s in self.list_sources() if s.parent_source_id is None]

    def list_contents(
        self, parent_source_id: str | None = None
    ) -> list[Source]:
        """Return content subsets, optionally filtered by parent source."""
        items = self.list_sources()
        if parent_source_id:
            return [s for s in items if s.parent_source_id == parent_source_id]
        return [s for s in items if s.parent_source_id is not None]

    def get_source(self, source_id: str) -> Source | None:
        """Return a source or content item by ID or None."""
        return self.cache.get_source(
            source_id, lambda: self._read(db_sources.list_all_sources)
        )

    def create_source(self, payload: SourcePayload) -> Source:
        """Persist a new audio source."""
        return self._write(
            lambda c: db_queries.insert_source(c, payload, _utc_now_iso()),
            self.cache.invalidate_sources,
        )

    def update_source(self, source_id: str, payload: SourcePayload) -> Source:
        """Update an existing audio source."""
        return self._write(
            lambda c: db_queries.update_source_row(
                c, source_id, payload, _utc_now_iso()
            ),
            self.cache.invalidate_sources,
        )

    def delete_source(self, source_id: str) -> None:
        """Delete an unused source or raise 400 source_in_use / 404."""
        self._write(
            lambda c: db_queries.delete_source_row(c, source_id),
            self.cache.invalidate_sources,
        )

    def list_programs(self) -> ProgramsListResponse:
        """Return active program ID and all program summaries."""
        return self._read(db_programs.fetch_programs_list)

    def get_program(self, program_id: str) -> ProgramDetail:
        """Return a ProgramDetail by ID or raise 404."""
        detail = self._read(
            lambda c: db_queries.fetch_program_detail(c, program_id)
        )
        if detail is None:
            raise ApiError(404, "program_not_found")
        return detail

    def get_active_program(self) -> ProgramDetail:
        """Return the active ProgramDetail, falling back to first program."""
        return self.cache.get_active_program(
            lambda: self._read(db_programs.fetch_active_program)
        )

    def create_program(self, payload: ProgramCreate) -> ProgramDetail:
        """Create a new program with empty slots."""
        return self._write(
            lambda c: db_programs.insert_program(c, payload, _utc_now_iso()),
            self.cache.invalidate_active_program,
        )

    def update_program(
        self, program_id: str, payload: ProgramUpdate
    ) -> ProgramDetail:
        """Atomically update a program and all its slots."""
        return self._write(
            lambda c: db_programs.update_program_txn(
                c, program_id, payload, _utc_now_iso()
            ),
            self.cache.invalidate_active_program,
        )

    def delete_program(self, program_id: str) -> bool:
        """Delete a program; return True if active program switched."""
        return self._write(
            lambda c: db_programs.delete_program_txn(c, program_id),
            self.cache.invalidate_active_program,
        )
