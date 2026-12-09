import json
import sqlite3
import uuid

from app.db_sources import (
    fetch_source,
    insert_source,
    row_to_source,
    update_source_row,
)
from app.errors import ApiError
from app.models import (
    ProgramDetail,
    ProgramSlot,
    ProgramSlotInput,
    ProgramSummary,
)
from app.models_api import FadeSettingsPayload

DEFAULT_CROSSFADE_MS = 500
MAX_CROSSFADE_MS = 5000

__all__ = [
    "ensure_sources_exist",
    "fetch_fade_settings",
    "fetch_program_detail",
    "fetch_program_summaries",
    "fetch_source",
    "insert_source",
    "replace_program_slots",
    "row_to_source",
    "save_fade_settings",
    "update_source_row",
]


def ensure_sources_exist(
    conn: sqlite3.Connection,
    source_ids: list[str],
) -> None:
    """Raise 400 ApiError if any referenced source ID does not exist."""
    unique = set(source_ids)
    if not unique:
        return
    placeholders = ",".join("?" for _ in unique)
    rows = conn.execute(
        f"SELECT id FROM sources WHERE id IN ({placeholders})",
        tuple(unique),
    ).fetchall()
    if len(rows) != len(unique):
        raise ApiError(400, "source_not_found")


def _slot_sources(conn: sqlite3.Connection, slot_id: str) -> list[str]:
    """Fetch ordered source IDs belonging to a slot."""
    rows = conn.execute(
        "SELECT source_id FROM program_slot_sources "
        "WHERE slot_id = ? ORDER BY position ASC, id ASC",
        (slot_id,),
    ).fetchall()
    return [str(row["source_id"]) for row in rows]


def _row_to_slot(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
) -> ProgramSlot:
    """Convert a program_slots row and its joined source IDs to ProgramSlot."""
    slot_id = str(row["id"])
    return ProgramSlot(
        id=slot_id,
        name=str(row["name"]),
        enabled=bool(row["enabled"]),
        selection_mode=row["selection_mode"],
        start_minute=int(row["start_minute"]),
        end_minute=int(row["end_minute"]),
        repeat_hourly=bool(row["repeat_hourly"]),
        weekdays=json.loads(str(row["weekdays"])),
        end_on_episode_conclude=bool(row["end_on_episode_conclude"]),
        sort_order=int(row["sort_order"]),
        source_ids=_slot_sources(conn, slot_id),
    )


def _program_sources(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
) -> list[str]:
    """Fetch ordered source IDs belonging to a program."""
    rows = conn.execute(
        "SELECT source_id FROM program_sources "
        "WHERE program_id = ? ORDER BY position ASC, id ASC",
        (str(row["id"]),),
    ).fetchall()
    if rows:
        return [str(r["source_id"]) for r in rows]
    def_id = str(row["default_source_id"])
    fb_id = str(row["fallback_source_id"])
    return [def_id, fb_id] if fb_id and fb_id != def_id else [def_id]


def fetch_program_detail(
    conn: sqlite3.Connection,
    program_id: str,
) -> ProgramDetail | None:
    """Fetch full ProgramDetail including ordered slots or None."""
    row = conn.execute(
        "SELECT * FROM programs WHERE id = ?",
        (program_id,),
    ).fetchone()
    if row is None:
        return None
    slot_rows = conn.execute(
        "SELECT * FROM program_slots WHERE program_id = ? "
        "ORDER BY sort_order ASC, start_minute ASC, id ASC",
        (program_id,),
    ).fetchall()
    slots = [_row_to_slot(conn, srow) for srow in slot_rows]
    return ProgramDetail(
        id=str(row["id"]),
        name=str(row["name"]),
        default_source_id=str(row["default_source_id"]),
        fallback_source_id=str(row["fallback_source_id"]),
        source_ids=_program_sources(conn, row),
        crossfade_ms=int(row["crossfade_ms"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        slots=slots,
    )


def fetch_program_summaries(conn: sqlite3.Connection) -> list[ProgramSummary]:
    """Fetch all programs with slot counts and ordered source lists."""
    rows = conn.execute(
        "SELECT p.id, p.name, p.default_source_id, p.fallback_source_id, "
        "p.crossfade_ms, COUNT(s.id) AS slot_count "
        "FROM programs p LEFT JOIN program_slots s ON s.program_id = p.id "
        "GROUP BY p.id ORDER BY p.created_at ASC, p.name ASC"
    ).fetchall()
    return [
        ProgramSummary(**dict(row), source_ids=_program_sources(conn, row))
        for row in rows
    ]


def _insert_slot(
    conn: sqlite3.Connection,
    program_id: str,
    slot: ProgramSlotInput,
    index: int,
) -> None:
    """Insert one program slot and its ordered source mappings."""
    slot_id = slot.id if slot.id else str(uuid.uuid4())
    conn.execute(
        "INSERT INTO program_slots (id, program_id, name, enabled, "
        "selection_mode, start_minute, end_minute, repeat_hourly, weekdays, "
        "end_on_episode_conclude, sort_order) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            slot_id,
            program_id,
            slot.name,
            int(slot.enabled),
            slot.selection_mode,
            slot.start_minute,
            slot.end_minute,
            int(slot.repeat_hourly),
            json.dumps(slot.weekdays),
            int(slot.end_on_episode_conclude),
            slot.sort_order if slot.sort_order else index,
        ),
    )
    for pos, src_id in enumerate(slot.source_ids):
        conn.execute(
            "INSERT INTO program_slot_sources (slot_id, source_id, position) "
            "VALUES (?, ?, ?)",
            (slot_id, src_id, pos),
        )


def replace_program_slots(
    conn: sqlite3.Connection,
    program_id: str,
    slots: list[ProgramSlotInput],
) -> None:
    """Replace all slots for a program while preserving client-supplied IDs."""
    conn.execute(
        "DELETE FROM program_slots WHERE program_id = ?", (program_id,)
    )
    for idx, slot in enumerate(slots):
        _insert_slot(conn, program_id, slot, idx)


def _read_fade_ms(conn: sqlite3.Connection, key: str) -> int:
    """Read and clamp an integer fade setting from SQLite."""
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?",
        (key,),
    ).fetchone()
    raw = str(row["value"]) if row is not None else str(DEFAULT_CROSSFADE_MS)
    try:
        val = int(raw)
    except ValueError:
        val = DEFAULT_CROSSFADE_MS
    return max(0, min(MAX_CROSSFADE_MS, val))


def fetch_fade_settings(conn: sqlite3.Connection) -> FadeSettingsPayload:
    """Return global and same-source crossfade durations from SQLite."""
    return FadeSettingsPayload(
        crossfade_ms=_read_fade_ms(conn, "crossfade_ms"),
        same_source_crossfade_ms=_read_fade_ms(
            conn, "same_source_crossfade_ms"
        ),
    )


def save_fade_settings(
    conn: sqlite3.Connection,
    crossfade_ms: int,
    same_source_crossfade_ms: int,
) -> FadeSettingsPayload:
    """Clamp and persist global and same-source crossfade durations."""
    glob_ms = max(0, min(MAX_CROSSFADE_MS, crossfade_ms))
    song_ms = max(0, min(MAX_CROSSFADE_MS, same_source_crossfade_ms))
    pairs = (
        ("crossfade_ms", str(glob_ms)),
        ("same_source_crossfade_ms", str(song_ms)),
    )
    conn.executemany(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        pairs,
    )
    return FadeSettingsPayload(
        crossfade_ms=glob_ms,
        same_source_crossfade_ms=song_ms,
    )
