import sqlite3
from pathlib import Path

import pytest

from app import db_votes
from app.db import Database
from app.models import ProgramCreate
from app.models_api import VoteRequest

EXPECTED_TWO = 2
EXPECTED_FOUR = 4
EXPECTED_FIVE = 5
WEIGHT_ONE = 2.0


def _raw_conn(db_path: Path) -> sqlite3.Connection:
    """Open raw test sqlite3 connection with synchronous=OFF for speed."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=OFF")
    return conn


def _seed_legacy_votes_db(db_path: Path) -> None:
    """Create a legacy per-program song_votes schema with multi-program rows."""
    ddl = (
        "CREATE TABLE programs (id TEXT PRIMARY KEY, name TEXT NOT NULL,"
        "default_source_id TEXT NOT NULL, fallback_source_id TEXT NOT NULL,"
        "crossfade_ms INTEGER NOT NULL DEFAULT 500,"
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
        "CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT NOT NULL,"
        "type TEXT NOT NULL, url TEXT, path TEXT,"
        "podcast_order TEXT NOT NULL DEFAULT 'newest_first',"
        "podcast_age_filter TEXT NOT NULL DEFAULT 'all',"
        "parent_source_id TEXT, content_config TEXT,"
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
        "CREATE TABLE song_votes (program_id TEXT NOT NULL,"
        "file_path TEXT NOT NULL, source_id TEXT, vote INTEGER NOT NULL,"
        "updated_at TEXT NOT NULL, PRIMARY KEY (program_id, file_path));"
    )
    rows = (
        "INSERT INTO sources VALUES ('nas_default','NAS','file',NULL,'',"
        "'newest_first','all',NULL,NULL,'2025-01-01Z','2025-01-01Z');"
        "INSERT INTO sources VALUES ('br3_live','BR3','radio',"
        "'https://ex.com/b3',NULL,'newest_first','all',NULL,NULL,"
        "'2025-01-01Z','2025-01-01Z');"
        "INSERT INTO programs VALUES ('standardprogramm','Std','nas_default',"
        "'br3_live',500,'2025-01-01Z','2025-01-01Z');"
        "INSERT INTO programs VALUES ('p2','Alt','nas_default','br3_live',"
        "500,'2025-01-02Z','2025-01-02Z');"
        "INSERT INTO song_votes VALUES ('standardprogramm','liked.mp3',"
        "'nas_default',1,'2026-12-01T10:00:00+00:00');"
        "INSERT INTO song_votes VALUES ('p2','liked.mp3','nas_default',1,"
        "'2026-12-01T11:00:00+00:00');"
        "INSERT INTO song_votes VALUES ('standardprogramm','dis.mp3',"
        "'nas_default',1,'2026-12-01T09:00:00+00:00');"
        "INSERT INTO song_votes VALUES ('p2','dis.mp3','nas_default',-1,"
        "'2026-12-01T12:00:00+00:00');"
    )
    with _raw_conn(db_path) as conn:
        conn.executescript(ddl + rows)


def test_global_votes_stack_decay_and_survive_delete(tmp_path: Path) -> None:
    """Global votes stack to cap, decay weekly, and survive deletion."""
    db = Database(tmp_path / "votes.db")
    p2 = db.create_program(ProgramCreate(name="P2", source_ids=["nas_default"]))
    req = VoteRequest(
        program_id=p2.id, file_path="hit.mp3", source_id="nas_default", vote=1
    )
    t0 = "2026-12-01T12:00:00+00:00"
    for _ in range(EXPECTED_FIVE):
        state = db.history.upsert_vote(req, t0)
    assert state.like_count == EXPECTED_FIVE and state.hotness == EXPECTED_FOUR
    decayed = db.history.get_vote_state("hit.mp3", "2026-12-08T12:00:00+00:00")
    assert pytest.approx(WEIGHT_ONE, abs=1e-6) == decayed.effective_hotness
    db.delete_program(p2.id)
    assert db.history.get_vote("hit.mp3") == 1


def test_dislike_resets_hotness_and_toggles_to_neutral(tmp_path: Path) -> None:
    """Dislike resets like_count/hotness and clear returns track to neutral."""
    db = Database(tmp_path / "votes2.db")
    req = VoteRequest(file_path="hit.mp3", source_id="nas_default", vote=1)
    t0 = "2026-12-01T12:00:00+00:00"
    db.history.upsert_vote(req, t0)
    dis = db.history.upsert_vote(req.model_copy(update={"vote": -1}), t0)
    assert dis.vote == -1 and dis.like_count == 0 and dis.hotness == 0.0
    cleared = db.history.upsert_vote(req.model_copy(update={"vote": 0}), t0)
    assert cleared.vote == 0 and cleared.like_count == 0


def test_legacy_song_votes_migrate_to_global_idempotently(
    tmp_path: Path,
) -> None:
    """Legacy per-program song_votes collapse cleanly per file_path."""
    db_path = tmp_path / "legacy_votes.db"
    _seed_legacy_votes_db(db_path)
    db = Database(db_path)
    liked = db.history.get_vote_state("liked.mp3", "2026-12-01T11:00:00+00:00")
    assert liked.like_count == EXPECTED_TWO
    assert liked.hotness == float(EXPECTED_TWO)
    assert db.history.get_vote("dis.mp3") == -1
    reopened = Database(db_path)
    assert len(reopened.history.list_votes()) == EXPECTED_TWO
    assert reopened.history.get_vote("dis.mp3") == -1


def test_vote_migration_recovers_from_stale_temp_table(tmp_path: Path) -> None:
    """Global migration cleans up leftover song_votes_new from crash."""
    db_path = tmp_path / "stale_mig.db"
    _seed_legacy_votes_db(db_path)
    with _raw_conn(db_path) as conn:
        conn.execute("CREATE TABLE song_votes_new (stale INT)")
    db = Database(db_path)
    liked = db.history.get_vote_state("liked.mp3", "2026-12-01T11:00:00+00:00")
    assert liked.like_count == EXPECTED_TWO
    with _raw_conn(db_path) as conn:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE name='song_votes_new'"
        ).fetchone()
    assert row is None


def test_vote_migration_rolls_back_atomically_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed song_votes migration rolls back DDL without leaving temp."""
    db_path = tmp_path / "fail_mig.db"
    _seed_legacy_votes_db(db_path)
    monkeypatch.setattr(
        db_votes,
        "_INSERT_NEW_SQL",
        "INSERT INTO nonexistent_table VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
    conn = _raw_conn(db_path)
    with pytest.raises(sqlite3.Error):
        db_votes.migrate_song_votes_global(conn)
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE name='song_votes_new'"
    ).fetchone()
    legacy_cnt = conn.execute("SELECT COUNT(*) FROM song_votes").fetchone()[0]
    conn.close()
    assert row is None and legacy_cnt == EXPECTED_FOUR
