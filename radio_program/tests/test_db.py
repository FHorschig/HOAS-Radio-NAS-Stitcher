from pathlib import Path

import pytest

from app import db_schema
from app.db import Database
from app.db_history import PodcastPlayedRecord
from app.errors import ApiError
from app.models import (
    ProgramCreate,
    ProgramSlotInput,
    ProgramUpdate,
    SourcePayload,
)
from app.models_api import VoteRequest
from tests.helpers import HTTP_BAD_REQUEST

EXPECTED_SEED_SOURCES = 6
EXPECTED_TWO = 2
EXPECTED_SLOT_START = 480
EXPECTED_SLOT_END = 495


def test_seed_presets_language_and_standardprogramm(tmp_path: Path) -> None:
    """First launch seeds 6 German presets, Standardprogramm, and lang=de."""
    db = Database(tmp_path / "radio.db")
    assert db.get_language() == "de"
    assert db.set_language("en") == "en"
    assert db.get_language() == "en"
    sources = db.list_sources()
    assert len(sources) == EXPECTED_SEED_SOURCES
    by_id = {s.id: s for s in sources}
    assert by_id["antenne_bayern"].url == (
        "https://stream.antenne.de/antenne/stream/mp3"
    )
    assert by_id["br3_live"].url == (
        "https://dispatcher.rndfnk.com/br/br3/live/mp3/mid"
    )
    assert (
        by_id["ard_0630"].url == db_schema.ARD_0630_URL
        and by_id["ard_0630"].podcast_order == "newest_first"
    )
    prog = db.get_active_program()
    assert prog.name == "Standardprogramm"
    assert (
        prog.default_source_id == "nas_default"
        and prog.fallback_source_id == "br3_live"
    )


def test_update_program_preserves_slot_ids_and_generates_new(
    tmp_path: Path,
) -> None:
    """PUT preserves submitted slot IDs and generates UUIDs for omitted IDs."""
    db = Database(tmp_path / "radio.db")
    prog = db.get_active_program()
    slots = [
        ProgramSlotInput(
            id="fixed-slot-1",
            name="News",
            start_minute=EXPECTED_SLOT_START,
            end_minute=EXPECTED_SLOT_END,
            source_ids=["br24_live"],
        ),
        ProgramSlotInput(
            name="AutoID",
            start_minute=EXPECTED_SLOT_END,
            end_minute=EXPECTED_SLOT_END + 10,
            source_ids=["antenne_bayern"],
        ),
    ]
    updated = db.update_program(
        prog.id,
        ProgramUpdate(
            name="Updated",
            default_source_id="nas_default",
            fallback_source_id="br3_live",
            slots=slots,
        ),
    )
    assert updated.slots[0].id == "fixed-slot-1"
    assert updated.slots[1].id and updated.slots[1].id != "fixed-slot-1"


def test_delete_program_guards_last_and_switches_active(tmp_path: Path) -> None:
    """Cannot delete last program; deleting active program auto-switches."""
    db = Database(tmp_path / "radio.db")
    first = db.get_active_program()
    with pytest.raises(ApiError) as exc_info:
        db.delete_program(first.id)
    assert exc_info.value.status_code == HTTP_BAD_REQUEST
    assert exc_info.value.code == "cannot_delete_last_program"
    second = db.create_program(
        ProgramCreate(
            name="Weihnachtsradio",
            default_source_id="nas_default",
            fallback_source_id="br3_live",
        )
    )
    assert db.delete_program(first.id) is True
    assert db.get_active_program_id() == second.id


def test_delete_source_in_use_and_set_null_history(tmp_path: Path) -> None:
    """In-use source fails with 400; deleted unused source nulls history FK."""
    db = Database(tmp_path / "radio.db")
    with pytest.raises(ApiError) as exc_info:
        db.delete_source("nas_default")
    assert exc_info.value.code == "source_in_use"
    extra = db.create_source(
        SourcePayload(name="TempNAS", type="file", path="sub")
    )
    prog = db.get_active_program()
    db.history.increment_music(prog.id, extra.id, "sub/song.mp3")
    db.history.upsert_vote(
        VoteRequest(
            program_id=prog.id,
            file_path="sub/song.mp3",
            source_id=extra.id,
            vote=1,
        )
    )
    db.delete_source(extra.id)
    hist = db.history.get_program_history(prog.id)
    assert hist.music[0].source_id is None
    assert db.history.get_vote(prog.id, "sub/song.mp3") == 1


def test_history_and_votes_are_per_program(tmp_path: Path) -> None:
    """Radio, music counts, podcasts, and song votes isolate per program."""
    db = Database(tmp_path / "radio.db")
    prog = db.get_active_program()
    row_id = db.history.start_radio(prog.id, "br3_live")
    db.history.update_radio(row_id)
    db.history.increment_music(prog.id, "nas_default", "a.mp3")
    db.history.increment_music(prog.id, "nas_default", "a.mp3")
    rec = PodcastPlayedRecord(
        prog.id, "ard_0630", "guid-1", "Ep 1", "https://a/1.mp3", None
    )
    db.history.record_podcast(rec)
    db.history.record_podcast(rec)
    hist = db.history.get_program_history(prog.id)
    assert len(hist.radio) == 1
    assert hist.music[0].play_count == EXPECTED_TWO
    assert db.history.get_played_guids(prog.id, "ard_0630") == {"guid-1"}


def test_program_sources_order_backfill_and_in_use(tmp_path: Path) -> None:
    """Multi-source list persists order, blocks delete, and backfills."""
    db_path = tmp_path / "radio.db"
    db = Database(db_path)
    extra = db.create_source(
        SourcePayload(name="B3", type="radio", url="https://ex.com/b3.mp3")
    )
    prog = db.create_program(
        ProgramCreate(
            name="Cascade",
            source_ids=["antenne_bayern", "br3_live", extra.id],
        )
    )
    assert prog.source_ids == ["antenne_bayern", "br3_live", extra.id]
    with pytest.raises(ApiError) as exc_info:
        db.delete_source(extra.id)
    assert exc_info.value.code == "source_in_use"
    with db._connect() as conn:  # pylint: disable=protected-access
        conn.execute(
            "DELETE FROM program_sources WHERE program_id = ?", (prog.id,)
        )
    reopened = Database(db_path)
    assert reopened.get_program(prog.id).source_ids == [
        "antenne_bayern",
        "br3_live",
    ]
    reopened.delete_source(extra.id)
