import sqlite3


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return column names declared on table via PRAGMA table_info."""
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(r["name"]) for r in rows}


def migrate_slot_repeat_until(conn: sqlite3.Connection) -> None:
    """Add program_slots.repeat_until_minute column idempotently."""
    if "repeat_until_minute" not in _table_columns(conn, "program_slots"):
        conn.execute(
            "ALTER TABLE program_slots ADD COLUMN repeat_until_minute INTEGER"
        )


def _migrate_slot_soft_end(conn: sqlite3.Connection) -> None:
    """Add and backfill program_slots.soft_end from legacy column."""
    if "soft_end" in _table_columns(conn, "program_slots"):
        return
    conn.execute(
        "ALTER TABLE program_slots "
        "ADD COLUMN soft_end INTEGER NOT NULL DEFAULT 1"
    )
    conn.execute(
        "UPDATE program_slots SET soft_end = CASE "
        "WHEN end_on_episode_conclude = 1 AND EXISTS ("
        "    SELECT 1 FROM program_slot_sources pss "
        "    JOIN sources s ON s.id = pss.source_id "
        "    LEFT JOIN sources p ON s.parent_source_id = p.id "
        "    WHERE pss.slot_id = program_slots.id "
        "      AND COALESCE(p.type, s.type) = 'podcast'"
        ") THEN 1 ELSE 0 END"
    )


def _migrate_slot_fill_mode(conn: sqlite3.Connection) -> None:
    """Add and backfill program_slot_sources.podcast_fill_mode."""
    if "podcast_fill_mode" in _table_columns(conn, "program_slot_sources"):
        return
    conn.execute(
        "ALTER TABLE program_slot_sources "
        "ADD COLUMN podcast_fill_mode TEXT NOT NULL DEFAULT 'next_source' "
        "CHECK (podcast_fill_mode IN "
        "('next_source', 'play_another', 'end_early'))"
    )
    conn.execute(
        "UPDATE program_slot_sources SET podcast_fill_mode = CASE "
        "WHEN COALESCE(("
        "    SELECT ps.end_on_episode_conclude FROM program_slots ps "
        "    WHERE ps.id = program_slot_sources.slot_id"
        "), 1) = 1 THEN 'end_early' ELSE 'play_another' END"
    )


def migrate_slot_fill_and_soft_end(conn: sqlite3.Connection) -> None:
    """Losslessly migrate legacy end_on_episode_conclude slot columns."""
    _migrate_slot_soft_end(conn)
    _migrate_slot_fill_mode(conn)


def migrate_slots(conn: sqlite3.Connection) -> None:
    """Run all program slot schema migrations idempotently."""
    migrate_slot_repeat_until(conn)
    migrate_slot_fill_and_soft_end(conn)
