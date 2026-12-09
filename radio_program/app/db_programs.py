import sqlite3
import uuid

from app import db_queries, db_schema
from app.errors import ApiError
from app.models import ProgramCreate, ProgramDetail, ProgramUpdate


def seed_if_empty(conn: sqlite3.Connection, now: str) -> None:
    """Seed German starter presets and Standardprogramm on first launch."""
    count = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    if count > 0:
        return
    for row in db_schema.SEED_SOURCES:
        conn.execute(
            "INSERT INTO sources (id, name, type, url, path, podcast_order, "
            "podcast_age_filter, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*row, now, now),
        )
    _seed_program_and_settings(conn, now)


def backfill_seed_urls(conn: sqlite3.Connection, now: str) -> None:
    """Populate missing seed URLs on older existing databases."""
    conn.execute(
        "UPDATE sources SET url = ?, updated_at = ? "
        "WHERE id = 'ard_0630' AND (url IS NULL OR TRIM(url) = '')",
        (db_schema.ARD_0630_URL, now),
    )


def bootstrap_schema(conn: sqlite3.Connection, now: str) -> None:
    """Run seeding and idempotent backfills after table creation."""
    seed_if_empty(conn, now)
    backfill_seed_urls(conn, now)
    backfill_program_sources(conn)


def _seed_program_and_settings(conn: sqlite3.Connection, now: str) -> None:
    """Insert default Standardprogramm and initial settings rows."""
    conn.execute(
        "INSERT INTO programs (id, name, default_source_id, "
        "fallback_source_id, crossfade_ms, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 500, ?, ?)",
        (
            db_schema.DEFAULT_PROGRAM_ID,
            db_schema.DEFAULT_PROGRAM_NAME,
            db_schema.DEFAULT_SOURCE_ID,
            db_schema.FALLBACK_SOURCE_ID,
            now,
            now,
        ),
    )
    replace_program_sources(
        conn,
        db_schema.DEFAULT_PROGRAM_ID,
        [db_schema.DEFAULT_SOURCE_ID, db_schema.FALLBACK_SOURCE_ID],
    )
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("active_program_id", db_schema.DEFAULT_PROGRAM_ID),
    )
    conn.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        ("language", "de"),
    )


def replace_program_sources(
    conn: sqlite3.Connection,
    program_id: str,
    source_ids: list[str],
) -> None:
    """Replace ordered priority sources for a program."""
    conn.execute(
        "DELETE FROM program_sources WHERE program_id = ?", (program_id,)
    )
    for pos, src_id in enumerate(source_ids):
        conn.execute(
            "INSERT INTO program_sources (program_id, source_id, position) "
            "VALUES (?, ?, ?)",
            (program_id, src_id, pos),
        )


def backfill_program_sources(conn: sqlite3.Connection) -> None:
    """Populate program_sources for legacy rows missing priority entries."""
    rows = conn.execute(
        "SELECT id, default_source_id, fallback_source_id FROM programs "
        "WHERE NOT EXISTS (SELECT 1 FROM program_sources ps "
        "WHERE ps.program_id = programs.id)"
    ).fetchall()
    for row in rows:
        def_id = str(row["default_source_id"])
        fb_id = str(row["fallback_source_id"])
        ids = [def_id, fb_id] if fb_id and fb_id != def_id else [def_id]
        replace_program_sources(conn, str(row["id"]), ids)


def insert_program(
    conn: sqlite3.Connection,
    payload: ProgramCreate,
    now_iso: str,
) -> ProgramDetail:
    """Validate source references and insert a new program row."""
    prog_id = str(uuid.uuid4())
    db_queries.ensure_sources_exist(conn, payload.source_ids)
    conn.execute(
        "INSERT INTO programs (id, name, default_source_id, "
        "fallback_source_id, crossfade_ms, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            prog_id,
            payload.name,
            payload.default_source_id,
            payload.fallback_source_id,
            payload.crossfade_ms,
            now_iso,
            now_iso,
        ),
    )
    replace_program_sources(conn, prog_id, payload.source_ids)
    return db_queries.fetch_program_detail(conn, prog_id)  # type: ignore[return-value]


def update_program_txn(
    conn: sqlite3.Connection,
    program_id: str,
    payload: ProgramUpdate,
    now_iso: str,
) -> ProgramDetail:
    """Validate references, update program row, and replace its slots."""
    db_queries.ensure_sources_exist(conn, _referenced_source_ids(payload))
    cur = conn.execute(
        "UPDATE programs SET name = ?, default_source_id = ?, "
        "fallback_source_id = ?, crossfade_ms = ?, updated_at = ? "
        "WHERE id = ?",
        (
            payload.name,
            payload.default_source_id,
            payload.fallback_source_id,
            payload.crossfade_ms,
            now_iso,
            program_id,
        ),
    )
    if cur.rowcount == 0:
        raise ApiError(404, "program_not_found")
    replace_program_sources(conn, program_id, payload.source_ids)
    db_queries.replace_program_slots(conn, program_id, payload.slots)
    return db_queries.fetch_program_detail(conn, program_id)  # type: ignore[return-value]


def _referenced_source_ids(payload: ProgramUpdate) -> list[str]:
    """Collect all source IDs referenced by a program and its slots."""
    refs = list(payload.source_ids)
    for slot in payload.slots:
        refs.extend(slot.source_ids)
    return refs


def delete_program_txn(conn: sqlite3.Connection, program_id: str) -> bool:
    """Delete program row and reassign active_program_id if needed."""
    total = conn.execute("SELECT COUNT(*) FROM programs").fetchone()[0]
    if total <= 1:
        raise ApiError(400, "cannot_delete_last_program")
    cur = conn.execute("DELETE FROM programs WHERE id = ?", (program_id,))
    if cur.rowcount == 0:
        raise ApiError(404, "program_not_found")
    return _reassign_active_if_deleted(conn, program_id)


def _reassign_active_if_deleted(
    conn: sqlite3.Connection,
    deleted_id: str,
) -> bool:
    """Switch active_program_id to another program if deleted_id was active."""
    row = conn.execute(
        "SELECT value FROM settings WHERE key = 'active_program_id'"
    ).fetchone()
    if not row or str(row["value"]) != deleted_id:
        return False
    nxt = conn.execute("SELECT id FROM programs ORDER BY created_at LIMIT 1")
    new_id = str(nxt.fetchone()["id"])
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("active_program_id", new_id),
    )
    return True
