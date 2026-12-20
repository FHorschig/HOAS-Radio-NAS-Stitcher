import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import db_schema
from app.db import Database
from app.models import ProgramSlotInput, ProgramUpdate

SLOT_START = 480
SLOT_END = 495
UNTIL_OFFSET = 100


def _recreate_legacy_slots_table(db_path: Path) -> None:
    """Replace program_slots with legacy schema missing repeat_until."""
    ddl = (
        "CREATE TABLE program_slots ("
        "id TEXT PRIMARY KEY, program_id TEXT NOT NULL, name TEXT NOT NULL, "
        "enabled INTEGER NOT NULL, selection_mode TEXT NOT NULL, "
        "start_minute INTEGER NOT NULL, end_minute INTEGER NOT NULL, "
        "repeat_hourly INTEGER NOT NULL, weekdays TEXT NOT NULL, "
        "end_on_episode_conclude INTEGER NOT NULL, "
        "sort_order INTEGER NOT NULL DEFAULT 0)"
    )
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE program_slots")
        conn.execute(ddl)


def test_slot_repeat_until_migration_persistence_and_validation(
    tmp_path: Path,
) -> None:
    """Legacy slot table migrates cleanly and repeat_until validates."""
    db_path = tmp_path / "radio.db"
    Database(db_path)
    _recreate_legacy_slots_table(db_path)
    db = Database(db_path)
    slot = ProgramSlotInput(
        name="Hourly News",
        start_minute=SLOT_START,
        end_minute=SLOT_END,
        repeat_hourly=True,
        repeat_until_minute=SLOT_START + UNTIL_OFFSET,
        source_ids=["ard_0630"],
    )
    prog = db.update_program(
        db_schema.DEFAULT_PROGRAM_ID,
        ProgramUpdate(name="Base", source_ids=["nas_default"], slots=[slot]),
    )
    assert prog.slots[0].repeat_until_minute == SLOT_START + UNTIL_OFFSET
    with pytest.raises(ValidationError):
        ProgramSlotInput(
            name="Bad",
            start_minute=SLOT_START,
            end_minute=SLOT_END,
            repeat_hourly=True,
            repeat_until_minute=SLOT_START - 1,
            source_ids=["ard_0630"],
        )


def _seed_legacy_fill_schema(db_path: Path) -> None:
    """Drop soft_end and podcast_fill_mode columns and seed legacy rows."""
    stmts = [
        "DROP TABLE program_slot_sources",
        "DROP TABLE program_slots",
        (
            "CREATE TABLE program_slots ("
            "id TEXT PRIMARY KEY, program_id TEXT NOT NULL, name TEXT NOT NULL,"
            " enabled INTEGER NOT NULL, selection_mode TEXT NOT NULL,"
            " start_minute INTEGER NOT NULL, end_minute INTEGER NOT NULL,"
            " repeat_hourly INTEGER NOT NULL, repeat_until_minute INTEGER,"
            " weekdays TEXT NOT NULL, end_on_episode_conclude INTEGER NOT NULL,"
            " sort_order INTEGER NOT NULL DEFAULT 0)"
        ),
        (
            "CREATE TABLE program_slot_sources ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, slot_id TEXT NOT NULL,"
            " source_id TEXT NOT NULL, position INTEGER NOT NULL)"
        ),
        (
            "INSERT INTO sources (id, name, type, url, podcast_order,"
            " podcast_age_filter, created_at, updated_at) VALUES"
            " ('pod1', 'Pod', 'podcast', 'https://ex/rss', 'newest_first',"
            " 'all', '2026-01-01', '2026-01-01')"
        ),
        (
            "INSERT INTO sources (id, name, type, parent_source_id,"
            " podcast_order, podcast_age_filter, content_config, created_at,"
            " updated_at) VALUES ('pc1', 'PodC', 'podcast', 'pod1',"
            " 'newest_first', 'all', '{}', '2026-01-01', '2026-01-01')"
        ),
    ]
    with sqlite3.connect(db_path) as conn:
        for sql in stmts:
            conn.execute(sql)
        rows = [
            ("s_pod", "Pod1", 1, "pod1"),
            ("s_pc", "PodC", 1, "pc1"),
            ("s_mus", "Mus1", 1, "nas_default"),
            ("s_pa", "PlayAnother", 0, "pod1"),
        ]
        for sid, name, legacy_flag, src_id in rows:
            conn.execute(
                "INSERT INTO program_slots VALUES (?, ?, ?, 1, 'queue',"
                " 480, 495, 0, NULL, '[0,1,2,3,4,5,6]', ?, 0)",
                (sid, db_schema.DEFAULT_PROGRAM_ID, name, legacy_flag),
            )
            conn.execute(
                "INSERT INTO program_slot_sources (slot_id, source_id,"
                " position) VALUES (?, ?, 0)",
                (sid, src_id),
            )


def test_legacy_end_on_episode_conclude_migrates_losslessly(
    tmp_path: Path,
) -> None:
    """Legacy end_on_episode_conclude migrates soft_end and fill mode."""
    db_path = tmp_path / "legacy.db"
    Database(db_path)
    _seed_legacy_fill_schema(db_path)
    db = Database(db_path)
    slots = {s.id: s for s in db.get_active_program().slots}
    assert slots["s_pod"].soft_end is True
    assert slots["s_pod"].fill_mode_for("pod1") == "end_early"
    assert slots["s_pc"].soft_end is True
    assert slots["s_pc"].fill_mode_for("pc1") == "end_early"
    assert slots["s_mus"].soft_end is False
    assert slots["s_pa"].soft_end is False
    assert slots["s_pa"].fill_mode_for("pod1") == "play_another"
