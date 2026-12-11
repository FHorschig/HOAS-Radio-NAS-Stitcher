import sqlite3

from app.models import Language
from app.models_api import FadeSettingsPayload

DEFAULT_CROSSFADE_MS = 500
MAX_CROSSFADE_MS = 5000
FADE_SETTING_KEYS = ("crossfade_ms", "same_source_crossfade_ms")


def read_setting(conn: sqlite3.Connection, key: str, default: str) -> str:
    """Read a single string value from the settings table."""
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?",
        (key,),
    ).fetchone()
    return str(row[0]) if row is not None else default


def read_language(conn: sqlite3.Connection) -> Language:
    """Read persisted UI language ('de' or 'en') from SQLite."""
    val = read_setting(conn, "language", "de")
    return "en" if val == "en" else "de"


def save_language(conn: sqlite3.Connection, language: Language) -> Language:
    """Persist UI language setting in SQLite."""
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("language", language),
    )
    return language


def read_auto_delete_played(conn: sqlite3.Connection) -> bool:
    """Read auto_delete_played_episodes boolean setting from SQLite."""
    val = read_setting(conn, "auto_delete_played_episodes", "0")
    return val in ("1", "true", "True")


def save_auto_delete_played(conn: sqlite3.Connection, enabled: bool) -> bool:
    """Persist auto_delete_played_episodes boolean setting in SQLite."""
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("auto_delete_played_episodes", "1" if enabled else "0"),
    )
    return enabled


def _clamp_fade_ms(value: int) -> int:
    """Clamp a crossfade duration in milliseconds to 0..MAX_CROSSFADE_MS."""
    return max(0, min(MAX_CROSSFADE_MS, value))


def _read_fade_ms(conn: sqlite3.Connection, key: str) -> int:
    """Read and clamp an integer fade setting from SQLite."""
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?",
        (key,),
    ).fetchone()
    raw = str(row[0]) if row is not None else str(DEFAULT_CROSSFADE_MS)
    try:
        val = int(raw)
    except ValueError:
        val = DEFAULT_CROSSFADE_MS
    return _clamp_fade_ms(val)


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
    glob_ms = _clamp_fade_ms(crossfade_ms)
    song_ms = _clamp_fade_ms(same_source_crossfade_ms)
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


def _clamp_program_crossfade(conn: sqlite3.Connection) -> None:
    """Clamp legacy programs.crossfade_ms values into 0..MAX_CROSSFADE_MS."""
    conn.execute(
        "UPDATE programs SET crossfade_ms = CASE "
        "WHEN crossfade_ms < 0 THEN 0 "
        "WHEN crossfade_ms > :max_ms THEN :max_ms "
        "ELSE crossfade_ms END "
        "WHERE crossfade_ms < 0 OR crossfade_ms > :max_ms",
        {"max_ms": MAX_CROSSFADE_MS},
    )


def _lookup_active_program_crossfade_ms(conn: sqlite3.Connection) -> int | None:
    """Return active program crossfade_ms with deterministic first fallback."""
    row = conn.execute(
        "SELECT p.crossfade_ms FROM settings s "
        "JOIN programs p ON p.id = s.value "
        "WHERE s.key = 'active_program_id'"
    ).fetchone()
    if row is not None:
        return int(row[0])
    fallback = conn.execute(
        "SELECT crossfade_ms FROM programs "
        "ORDER BY created_at ASC, name ASC, id ASC LIMIT 1"
    ).fetchone()
    return int(fallback[0]) if fallback is not None else None


def _seed_missing_fade_settings(conn: sqlite3.Connection) -> None:
    """Seed missing fade settings keys from the active program's crossfade."""
    existing = int(
        conn.execute(
            "SELECT COUNT(*) FROM settings "
            "WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')"
        ).fetchone()[0]
    )
    seed_ms = (
        _lookup_active_program_crossfade_ms(conn)
        if existing < len(FADE_SETTING_KEYS)
        else None
    )
    if seed_ms is None:
        return
    clamped = str(_clamp_fade_ms(seed_ms))
    conn.executemany(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        [(key, clamped) for key in FADE_SETTING_KEYS],
    )


def backfill_fade_settings(conn: sqlite3.Connection) -> None:
    """Clamp legacy program crossfades and backfill missing fade settings."""
    if conn.in_transaction:
        _clamp_program_crossfade(conn)
        _seed_missing_fade_settings(conn)
        return
    with conn:
        _clamp_program_crossfade(conn)
        _seed_missing_fade_settings(conn)
