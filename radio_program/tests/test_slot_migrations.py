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
