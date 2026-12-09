import sqlite3
import uuid

from app.content_helpers import (
    ContentConfig,
    dump_content_config,
    normalize_content_config,
    parse_content_config,
)
from app.errors import ApiError
from app.models import (
    PodcastAgeFilter,
    PodcastOrder,
    Source,
    SourcePayload,
    SourceType,
)

SOURCE_SELECT_SQL = (
    "SELECT s.id, s.name, "
    "COALESCE(p.type, s.type) AS type, "
    "COALESCE(p.url, s.url) AS url, "
    "COALESCE(p.path, s.path) AS path, "
    "s.podcast_order, s.podcast_age_filter, "
    "s.parent_source_id, s.content_config, "
    "s.created_at, s.updated_at "
    "FROM sources s LEFT JOIN sources p ON s.parent_source_id = p.id"
)


PreparedRow = tuple[
    str,
    SourceType,
    str | None,
    str | None,
    PodcastOrder,
    PodcastAgeFilter,
    str | None,
    str | None,
]


def migrate_source_content_columns(conn: sqlite3.Connection) -> None:
    """Add parent_source_id and content_config columns idempotently."""
    rows = conn.execute("PRAGMA table_info(sources)").fetchall()
    cols = {str(r["name"]) for r in rows}
    if "parent_source_id" not in cols:
        conn.execute(
            "ALTER TABLE sources ADD COLUMN parent_source_id "
            "TEXT REFERENCES sources(id) ON DELETE RESTRICT"
        )
    if "content_config" not in cols:
        conn.execute("ALTER TABLE sources ADD COLUMN content_config TEXT")


def row_to_source(row: sqlite3.Row) -> Source:
    """Convert a joined SQLite sources row into a typed Source model."""
    return Source(
        id=str(row["id"]),
        name=str(row["name"]),
        type=row["type"],
        url=row["url"],
        path=row["path"],
        podcast_order=row["podcast_order"],
        podcast_age_filter=row["podcast_age_filter"],
        parent_source_id=row["parent_source_id"],
        content_config=parse_content_config(row["content_config"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def fetch_source(conn: sqlite3.Connection, source_id: str) -> Source | None:
    """Return a Source or Content item by ID or None if missing."""
    row = conn.execute(
        f"{SOURCE_SELECT_SQL} WHERE s.id = ?",
        (source_id,),
    ).fetchone()
    return row_to_source(row) if row is not None else None


def list_all_sources(conn: sqlite3.Connection) -> list[Source]:
    """Return all root Sources followed by all Content items."""
    rows = conn.execute(
        f"{SOURCE_SELECT_SQL} "
        "ORDER BY (s.parent_source_id IS NOT NULL) ASC, "
        "s.created_at ASC, s.name ASC"
    ).fetchall()
    return [row_to_source(r) for r in rows]


def list_root_sources(conn: sqlite3.Connection) -> list[Source]:
    """Return only root Sources (parent_source_id IS NULL)."""
    rows = conn.execute(
        f"{SOURCE_SELECT_SQL} WHERE s.parent_source_id IS NULL "
        "ORDER BY s.created_at ASC, s.name ASC"
    ).fetchall()
    return [row_to_source(r) for r in rows]


def list_contents(
    conn: sqlite3.Connection,
    parent_source_id: str | None = None,
) -> list[Source]:
    """Return Content items, optionally filtered by parent_source_id."""
    if parent_source_id:
        rows = conn.execute(
            f"{SOURCE_SELECT_SQL} WHERE s.parent_source_id = ? "
            "ORDER BY s.created_at ASC, s.name ASC",
            (parent_source_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            f"{SOURCE_SELECT_SQL} WHERE s.parent_source_id IS NOT NULL "
            "ORDER BY s.created_at ASC, s.name ASC"
        ).fetchall()
    return [row_to_source(r) for r in rows]


def _child_count(conn: sqlite3.Connection, source_id: str) -> int:
    """Return how many Content rows reference source_id as parent."""
    row = conn.execute(
        "SELECT COUNT(*) FROM sources WHERE parent_source_id = ?",
        (source_id,),
    ).fetchone()
    return int(row[0]) if row else 0


def _check_not_self_or_parent(
    conn: sqlite3.Connection, parent_id: str, updating_id: str | None
) -> None:
    """Reject self-parenting or converting a parent source into content."""
    if updating_id == parent_id:
        raise ApiError(400, "invalid_parent_source")
    if updating_id and _child_count(conn, updating_id) > 0:
        raise ApiError(400, "invalid_parent_source")


def _require_root_parent(
    conn: sqlite3.Connection, parent_id: str, updating_id: str | None
) -> Source:
    """Validate parent_id points to an existing root Source without nesting."""
    _check_not_self_or_parent(conn, parent_id, updating_id)
    parent = fetch_source(conn, parent_id)
    if parent is None:
        raise ApiError(400, "parent_source_not_found")
    if parent.parent_source_id is not None:
        raise ApiError(400, "nested_content_not_allowed")
    return parent


def _check_parent_type_lock(
    conn: sqlite3.Connection,
    updating_id: str | None,
    new_type: SourceType,
) -> None:
    """Block changing a root Source's type while it has Content children."""
    if not updating_id:
        return
    row = conn.execute(
        "SELECT type FROM sources WHERE id = ?", (updating_id,)
    ).fetchone()
    if row and row["type"] != new_type and _child_count(conn, updating_id) > 0:
        raise ApiError(400, "parent_type_locked")


def _prepare_content(
    conn: sqlite3.Connection,
    payload: SourcePayload,
    parent_id: str,
    updating_id: str | None,
) -> PreparedRow:
    """Validate and normalize a Content payload inheriting from its parent."""
    parent = _require_root_parent(conn, parent_id, updating_id)
    cfg: ContentConfig = normalize_content_config(
        parent.type, payload.content_config
    )
    return (
        payload.name.strip(),
        parent.type,
        None,
        None,
        payload.podcast_order,
        payload.podcast_age_filter,
        parent.id,
        dump_content_config(cfg),
    )


def _prepare_source(
    conn: sqlite3.Connection,
    payload: SourcePayload,
    updating_id: str | None,
) -> PreparedRow:
    """Normalize either a root Source or a Content payload."""
    parent_id = (payload.parent_source_id or "").strip() or None
    if parent_id is not None:
        return _prepare_content(conn, payload, parent_id, updating_id)
    _check_parent_type_lock(conn, updating_id, payload.type)
    return (
        payload.name.strip(),
        payload.type,
        payload.url,
        payload.path,
        payload.podcast_order,
        payload.podcast_age_filter,
        None,
        None,
    )


def insert_source(
    conn: sqlite3.Connection,
    payload: SourcePayload,
    now_iso: str,
) -> Source:
    """Insert a new Source or Content row and return the hydrated model."""
    prep = _prepare_source(conn, payload, None)
    source_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO sources (id, name, type, url, path, podcast_order, "
        "podcast_age_filter, parent_source_id, content_config, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (source_id, *prep, now_iso, now_iso),
    )
    return fetch_source(conn, source_id)  # type: ignore[return-value]


def update_source_row(
    conn: sqlite3.Connection,
    source_id: str,
    payload: SourcePayload,
    now_iso: str,
) -> Source:
    """Update an existing Source or Content row or raise 404 ApiError."""
    prep = _prepare_source(conn, payload, source_id)
    cur = conn.execute(
        "UPDATE sources SET name = ?, type = ?, url = ?, path = ?, "
        "podcast_order = ?, podcast_age_filter = ?, parent_source_id = ?, "
        "content_config = ?, updated_at = ? WHERE id = ?",
        (*prep, now_iso, source_id),
    )
    if cur.rowcount == 0:
        raise ApiError(404, "source_not_found")
    return fetch_source(conn, source_id)  # type: ignore[return-value]
