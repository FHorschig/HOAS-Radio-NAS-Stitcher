import asyncio
import sqlite3
import threading
import warnings
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TypeVar

import httpx
import pytest
from pydantic import ValidationError

from app import db_schema
from app.content_helpers import ContentConfig, RadioTimeWindow
from app.db import Database
from app.db_cache import DbCache, DbIoGate
from app.db_history import PodcastPlayedRecord
from app.engine_actions import ClockPair, ControllerDeps
from app.engine_controller import PlaybackController
from app.engine_history import HistoryRecorder
from app.engine_mixer import PcmMixer
from app.engine_resolve import PlaybackPlanner
from app.engine_state import EngineConfig
from app.errors import ApiError
from app.models import (
    ProgramCreate,
    ProgramSlotInput,
    ProgramUpdate,
    SourcePayload,
)
from app.models_api import FadeSettingsPayload, VoteRequest
from app.pcm import CHUNK_BYTES
from app.sources import SourceResolver
from app.sources_media import ProbeResult
from tests.helpers import BERLIN_TZ, HTTP_BAD_REQUEST, FakeProcess, berlin_dt

EXPECTED_SEED_SOURCES = 6
EXPECTED_TWO = 2
EXPECTED_FOUR = 4
EXPECTED_FIVE = 5
EXPECTED_SLOT_START = 480
EXPECTED_SLOT_END = 495
FADE_DEFAULT = 500
FADE_100 = 100
FADE_250 = 250
FADE_300 = 300
FADE_1100 = 1100
FADE_1500 = 1500
FADE_1800 = 1800
FADE_2400 = 2400
FADE_3000 = 3000
FADE_4000 = 4000
FADE_MAX = 5000
FADE_OVER = 5001
FADE_LEGACY_NEG = -50
FADE_LEGACY_HIGH = 9000
FADE_LEGACY_OLD_MAX = 10000
FADE_LEGACY_64BIT = 999_999_999_999
WARM_READ_ITERS = 5
CONTROLLER_STEP_TICKS = 10
EOF_BUFFER_CHUNKS = 30
SYNC_TIMEOUT = 1.0
WAIT_PROBE_SEC = 0.03
READER_THREAD_NAME = "snapshot-reader"
DEF_PID = db_schema.DEFAULT_PROGRAM_ID
DEL_FADE_SQL = (
    "DELETE FROM settings "
    "WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')"
)
SET_PROG_FADE_SQL = "UPDATE programs SET crossfade_ms = ? WHERE id = ?"
SET_SETTING_SQL = "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)"
T = TypeVar("T")


def _fade(glob_ms: int, same_ms: int | None = None) -> FadeSettingsPayload:
    """Build a FadeSettingsPayload shorthand for tests."""
    return FadeSettingsPayload(
        crossfade_ms=glob_ms,
        same_source_crossfade_ms=glob_ms if same_ms is None else same_ms,
    )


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
        _slot_input("fixed-slot-1", "br24_live"),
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


def _exec_sql(
    db_path: Path, statements: list[tuple[str, tuple[object, ...]]]
) -> None:
    """Execute raw SQLite statements inside a transaction on db_path."""
    with sqlite3.connect(db_path) as conn:
        for sql, params in statements:
            conn.execute(sql, params)


def _read_fade_rows(db_path: Path) -> dict[str, str]:
    """Read raw fade setting rows directly from SQLite settings table."""
    sql = (
        "SELECT key, value FROM settings "
        "WHERE key IN ('crossfade_ms', 'same_source_crossfade_ms')"
    )
    with sqlite3.connect(db_path) as conn:
        return {str(k): str(v) for k, v in conn.execute(sql).fetchall()}


def _read_program_crossfade(db_path: Path, program_id: str) -> int:
    """Read raw crossfade_ms column for one program directly from SQLite."""
    sql = "SELECT crossfade_ms FROM programs WHERE id = ?"
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(sql, (program_id,)).fetchone()
    assert row is not None
    return int(row[0])


def _spy_sqlite_opens(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Wrap sqlite3.connect to count connection opens while delegating."""
    opens: list[int] = []
    real_connect = sqlite3.connect

    def _counted(database: str | Path) -> sqlite3.Connection:
        opens.append(1)
        return real_connect(database)

    monkeypatch.setattr(sqlite3, "connect", _counted)
    return opens


def _assert_invalid_fade(value: int) -> None:
    """Assert FadeSettingsPayload, ProgramCreate, ProgramUpdate reject value."""
    with pytest.raises(ValidationError):
        FadeSettingsPayload(crossfade_ms=value, same_source_crossfade_ms=0)
    with pytest.raises(ValidationError):
        FadeSettingsPayload(crossfade_ms=0, same_source_crossfade_ms=value)
    with pytest.raises(ValidationError):
        ProgramCreate(name="Bad", source_ids=["br3_live"], crossfade_ms=value)
    with pytest.raises(ValidationError):
        ProgramUpdate(name="Bad", source_ids=["br3_live"], crossfade_ms=value)


def test_fade_settings_split_and_bounds(tmp_path: Path) -> None:
    """Verify N1 get/set split and N5 0..5000 crossfade validation bounds."""
    db = Database(tmp_path / "radio.db")
    assert not hasattr(db, "fade_settings") and not hasattr(db, "get_setting")
    assert db.get_fade_settings() == _fade(FADE_DEFAULT)
    updated = _fade(FADE_1500, FADE_250)
    assert db.set_fade_settings(updated) == updated
    assert db.get_fade_settings() == updated
    for ok_val in (0, FADE_MAX):
        _fade(ok_val)
        ProgramCreate(name="Ok", source_ids=["br3_live"], crossfade_ms=ok_val)
        ProgramUpdate(name="Ok", source_ids=["br3_live"], crossfade_ms=ok_val)
    for bad_val in (-1, FADE_OVER, FADE_LEGACY_OLD_MAX):
        _assert_invalid_fade(bad_val)


def _exercise_warm_reads(db: Database, child_id: str) -> None:
    """Invoke every cached read method repeatedly to verify 0 DB opens."""
    for _ in range(WARM_READ_ITERS):
        assert db.get_active_program().id == db_schema.DEFAULT_PROGRAM_ID
        assert len(db.list_sources()) == EXPECTED_SEED_SOURCES + 1
        assert len(db.list_root_sources()) == EXPECTED_SEED_SOURCES
        assert [c.id for c in db.list_contents()] == [child_id]
        assert [c.id for c in db.list_contents("br3_live")] == [child_id]
        assert db.get_source("nas_default") is not None
        assert db.get_source("missing") is None
        assert db.get_fade_settings().crossfade_ms == FADE_DEFAULT
        assert db.get_language() == "de"


def test_cache_cold_opens_and_steady_state_zero_opens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cold reads open SQLite once; warm steady-state reads open 0 times."""
    db = Database(tmp_path / "radio.db")
    child = db.create_source(
        SourcePayload(name="Morning", parent_source_id="br3_live")
    )
    db.cache.invalidate()
    opens = _spy_sqlite_opens(monkeypatch)
    assert db.get_active_program().id == db_schema.DEFAULT_PROGRAM_ID
    assert len(opens) == 1
    assert len(db.list_sources()) == EXPECTED_SEED_SOURCES + 1
    assert db.get_fade_settings().crossfade_ms == FADE_DEFAULT
    assert db.get_language() == "de" and len(opens) == EXPECTED_FOUR
    opens.clear()
    _exercise_warm_reads(db, child.id)
    assert not opens


def _seed_nested_cache_models(db: Database) -> tuple[str, str]:
    """Create a scheduled slot and nested radio/file content items."""
    slot = _slot_input("slot-news", "br24_live")
    db.update_program(
        DEF_PID,
        ProgramUpdate(name="Base", source_ids=["nas_default"], slots=[slot]),
    )
    r_cfg = ContentConfig(
        radio_window=RadioTimeWindow(
            start_minute=0, end_minute=60, weekdays=[0, 1]
        )
    )
    r_child = db.create_source(
        SourcePayload(
            name="R", parent_source_id="br3_live", content_config=r_cfg
        )
    )
    f_child = db.create_source(
        SourcePayload(
            name="F",
            parent_source_id="nas_default",
            content_config=ContentConfig(selected_files=["song.mp3"]),
        )
    )
    return r_child.id, f_child.id


def _mutate_program_and_sources(db: Database) -> None:
    """Mutate returned ProgramDetail and Source list snapshots."""
    prog = db.get_active_program()
    prog.name = "Mutated"
    prog.source_ids.append("injected")
    prog.slots[0].name = "MutatedSlot"
    prog.slots[0].source_ids.append("injected")
    prog.slots[0].weekdays.clear()
    sources = db.list_sources()
    sources[0].name = "MutatedSource"
    sources.clear()


def _mutate_content_and_fade(db: Database, radio_id: str, file_id: str) -> None:
    """Mutate returned ContentConfig and FadeSettingsPayload snapshots."""
    radio_content = db.get_source(radio_id)
    file_content = db.get_source(file_id)
    assert radio_content and radio_content.content_config
    assert radio_content.content_config.radio_window
    assert file_content and file_content.content_config
    radio_content.content_config.radio_window.weekdays.clear()
    file_content.content_config.selected_files.append("injected.mp3")
    db.get_fade_settings().crossfade_ms = 0


def _assert_nested_cache_intact(
    db: Database, radio_id: str, file_id: str
) -> None:
    """Assert cached snapshots remain intact after caller mutations."""
    prog = db.get_active_program()
    r_fresh, f_fresh = db.get_source(radio_id), db.get_source(file_id)
    assert prog.name == "Base" and prog.slots[0].name == "slot-news"
    assert prog.slots[0].weekdays == [0, 1, 2, 3, 4, 5, 6]
    assert r_fresh and r_fresh.content_config
    assert r_fresh.content_config.radio_window
    assert r_fresh.content_config.radio_window.weekdays == [0, 1]
    assert f_fresh and f_fresh.content_config
    assert f_fresh.content_config.selected_files == ["song.mp3"]
    assert db.get_fade_settings().crossfade_ms == FADE_DEFAULT


def test_cache_deep_copy_mutation_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutating returned models cannot corrupt cached Database snapshots."""
    db = Database(tmp_path / "radio.db")
    r_id, f_id = _seed_nested_cache_models(db)
    db.get_active_program()
    db.list_sources()
    db.get_fade_settings()
    opens = _spy_sqlite_opens(monkeypatch)
    _mutate_program_and_sources(db)
    _mutate_content_and_fade(db, r_id, f_id)
    _assert_nested_cache_intact(db, r_id, f_id)
    assert not opens


def test_cache_invalidates_on_settings_and_manual(tmp_path: Path) -> None:
    """Settings writes and manual cache.invalidate refresh cached values."""
    db_path = tmp_path / "radio.db"
    db = Database(db_path)
    assert db.get_fade_settings().crossfade_ms == FADE_DEFAULT
    assert db.get_language() == "de"
    db.set_fade_settings(_fade(FADE_1500, FADE_250))
    db.set_language("en")
    assert db.get_fade_settings().crossfade_ms == FADE_1500
    assert db.get_language() == "en"
    _exec_sql(db_path, [(SET_SETTING_SQL, ("crossfade_ms", str(FADE_1800)))])
    assert db.get_fade_settings().crossfade_ms == FADE_1500
    db.cache.invalidate()
    assert db.get_fade_settings().crossfade_ms == FADE_1800


def test_cache_invalidates_on_source_crud_and_inheritance(
    tmp_path: Path,
) -> None:
    """Source CRUD refreshes cache including parent-to-content inheritance."""
    db = Database(tmp_path / "radio.db")
    child = db.create_source(
        SourcePayload(name="BR3Morning", parent_source_id="br3_live")
    )
    assert db.get_source(child.id) is not None
    extra = db.create_source(
        SourcePayload(name="Temp", type="radio", url="https://ex.com/t.mp3")
    )
    assert db.get_source(extra.id) is not None
    db.update_source(
        "br3_live",
        SourcePayload(name="BR3", type="radio", url="https://ex.com/new.mp3"),
    )
    inherited = db.get_source(child.id)
    assert inherited and inherited.url == "https://ex.com/new.mp3"
    assert db.list_contents("br3_live")[0].url == "https://ex.com/new.mp3"
    db.delete_source(extra.id)
    assert db.get_source(extra.id) is None


def _assert_failed_writes_preserve_cache(db: Database, first_id: str) -> None:
    """Assert failing mutations raise ApiError without corrupting cache."""
    with pytest.raises(ApiError):
        db.delete_source("nas_default")
    with pytest.raises(ApiError):
        db.delete_program(first_id)
    with pytest.raises(ApiError):
        db.set_active_program_id("missing")
    assert db.get_active_program().id == first_id


def test_cache_invalidates_on_program_writes_and_failed_writes(
    tmp_path: Path,
) -> None:
    """Program writes invalidate cache; failed writes do not corrupt cache."""
    db = Database(tmp_path / "radio.db")
    first = db.get_active_program()
    assert len(db.list_sources()) == EXPECTED_SEED_SOURCES
    _assert_failed_writes_preserve_cache(db, first.id)
    second = db.create_program(
        ProgramCreate(name="Second", source_ids=["br3_live"])
    )
    db.update_program(
        first.id, ProgramUpdate(name="Renamed", source_ids=["nas_default"])
    )
    assert db.get_active_program().name == "Renamed"
    db.set_active_program_id(second.id)
    assert db.get_active_program().id == second.id
    assert db.delete_program(second.id) is True
    assert db.get_active_program().id == first.id


def _start_blocked_fade_reader(
    cache: DbCache,
    barriers: tuple[threading.Barrier, threading.Barrier],
    stale: FadeSettingsPayload,
    out: list[FadeSettingsPayload],
) -> threading.Thread:
    """Spawn a thread performing a cache miss paused between two barriers."""
    entered, release = barriers

    def _slow_loader() -> FadeSettingsPayload:
        entered.wait(timeout=0.5)
        release.wait(timeout=0.5)
        return stale

    worker = threading.Thread(
        target=lambda: out.append(cache.get_fade_settings(_slow_loader))
    )
    worker.start()
    return worker


def _counted_loader(
    calls: list[int], value: FadeSettingsPayload
) -> FadeSettingsPayload:
    """Record one loader call and return value."""
    calls.append(1)
    return value


def _assert_fresh_cache_reload(
    cache: DbCache, fresh: FadeSettingsPayload
) -> None:
    """Assert cache reloads fresh once, serves hits, and isolates loader."""
    calls: list[int] = []
    first = cache.get_fade_settings(lambda: _counted_loader(calls, fresh))
    assert first == fresh
    fresh.crossfade_ms = 0
    second = cache.get_fade_settings(lambda: _counted_loader(calls, fresh))
    assert second == first and len(calls) == 1


def test_db_cache_concurrent_stale_fill_prevented() -> None:
    """In-flight cache miss invalidated concurrently must not store stale."""
    cache = DbCache()
    barriers = (
        threading.Barrier(EXPECTED_TWO),
        threading.Barrier(EXPECTED_TWO),
    )
    stale, fresh = _fade(FADE_1100), _fade(FADE_2400)
    out: list[FadeSettingsPayload] = []
    worker = _start_blocked_fade_reader(cache, barriers, stale, out)
    barriers[0].wait(timeout=0.5)
    cache.invalidate_fade_settings()
    barriers[1].wait(timeout=0.5)
    worker.join(timeout=0.5)
    assert out == [stale]
    _assert_fresh_cache_reload(cache, fresh)


def _build_hot_path_controller(
    tmp_path: Path, http_client: httpx.AsyncClient
) -> tuple[Database, PlaybackController]:
    """Create a PlaybackController with frozen clocks and buffered file."""
    media = tmp_path / "media"
    media.mkdir()
    (media / "song.mp3").write_bytes(b"mp3")
    db = Database(tmp_path / "ctrl.db")
    pcm_chunk = b"\x01\x00" * (CHUNK_BYTES // EXPECTED_TWO)

    async def _probe(_t: str, _to: float, _h: bool) -> ProbeResult:
        return ProbeResult(ok=True, duration_sec=120.0)

    async def _spawn(_cmd: list[str], _stdin: bool) -> FakeProcess:
        return FakeProcess(chunks=[pcm_chunk] * EOF_BUFFER_CHUNKS)

    resolver = SourceResolver(media, BERLIN_TZ, http_client, probe_fn=_probe)
    clocks = ClockPair(lambda: berlin_dt(2026, 6, 1, 10, 0), lambda: 100.0)
    deps = ControllerDeps(
        db,
        PlaybackPlanner(db, resolver),
        HistoryRecorder(db, resolver, clocks.mono_fn),
        PcmMixer(),
        _spawn,
        EngineConfig(),
        clocks,
    )
    return db, PlaybackController(deps)


async def test_controller_step_hot_path_zero_sqlite_opens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Steady-state PlaybackController.step() ticks make 0 SQLite opens."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200))
    ) as http_client:
        db, ctrl = _build_hot_path_controller(tmp_path, http_client)
        await ctrl.switch_to_planned(db.get_active_program(), crossfade=False)
        assert ctrl.active is not None
        while not ctrl.active.worker.eof:
            await asyncio.sleep(0)
        await ctrl.step()
        opens = _spy_sqlite_opens(monkeypatch)
        for _ in range(CONTROLLER_STEP_TICKS):
            await ctrl.step()
        assert ctrl.state == "playing" and ctrl.active.worker.eof
        assert not opens
        await ctrl.teardown(clean_eof=False)


def test_m4_fresh_db_persists_default_fade_settings(tmp_path: Path) -> None:
    """Fresh DB bootstrap persists both default fade settings in SQLite."""
    db_path = tmp_path / "fresh.db"
    db = Database(db_path)
    assert _read_fade_rows(db_path) == {
        "crossfade_ms": str(FADE_DEFAULT),
        "same_source_crossfade_ms": str(FADE_DEFAULT),
    }
    assert db.get_fade_settings() == _fade(FADE_DEFAULT)


def test_m4_legacy_upgrade_seeding_zero_and_idempotency(tmp_path: Path) -> None:
    """M4 seeds missing fade keys from active program, keeps 0, idempotent."""
    db_path = tmp_path / "legacy.db"
    Database(db_path)
    upd = "UPDATE programs SET crossfade_ms = ?"
    _exec_sql(db_path, [(upd, (FADE_2400,)), (DEL_FADE_SQL, ())])
    assert Database(db_path).get_fade_settings() == _fade(FADE_2400)
    _exec_sql(db_path, [(upd, (0,)), (DEL_FADE_SQL, ())])
    reopened = Database(db_path)
    assert reopened.get_fade_settings() == _fade(0)
    custom = _fade(FADE_1500, FADE_250)
    reopened.set_fade_settings(custom)
    _exec_sql(db_path, [(upd, (FADE_3000,))])
    assert Database(db_path).get_fade_settings() == custom


def test_m4_legacy_clamping_extremes_and_update_program(tmp_path: Path) -> None:
    """M4 clamps negative/high/64-bit program crossfade and seeds fade keys."""
    db_path = tmp_path / "clamp.db"
    db = Database(db_path)
    p2 = db.create_program(ProgramCreate(name="Neg", source_ids=["br3_live"]))
    p3 = db.create_program(ProgramCreate(name="Big", source_ids=["br3_live"]))
    _exec_sql(
        db_path,
        [
            (SET_PROG_FADE_SQL, (FADE_LEGACY_HIGH, DEF_PID)),
            (SET_PROG_FADE_SQL, (FADE_LEGACY_NEG, p2.id)),
            (SET_PROG_FADE_SQL, (FADE_LEGACY_64BIT, p3.id)),
            (DEL_FADE_SQL, ()),
        ],
    )
    reopened = Database(db_path)
    assert reopened.get_fade_settings() == _fade(FADE_MAX)
    assert _read_program_crossfade(db_path, DEF_PID) == FADE_MAX
    assert _read_program_crossfade(db_path, p2.id) == 0
    assert _read_program_crossfade(db_path, p3.id) == FADE_MAX
    reopened.update_program(
        DEF_PID,
        ProgramUpdate(
            name="Clamped", source_ids=["nas_default"], crossfade_ms=FADE_MAX
        ),
    )


def test_m4_clamps_legacy_programs_even_when_fade_keys_exist(
    tmp_path: Path,
) -> None:
    """M4 clamps out-of-range programs even if both fade settings exist."""
    db_path = tmp_path / "clamp_existing.db"
    db = Database(db_path)
    p2 = db.create_program(ProgramCreate(name="Neg", source_ids=["br3_live"]))
    kept = _fade(FADE_1100, FADE_300)
    db.set_fade_settings(kept)
    _exec_sql(
        db_path,
        [
            (SET_PROG_FADE_SQL, (FADE_LEGACY_HIGH, DEF_PID)),
            (SET_PROG_FADE_SQL, (FADE_LEGACY_NEG, p2.id)),
        ],
    )
    reopened = Database(db_path)
    assert _read_program_crossfade(db_path, DEF_PID) == FADE_MAX
    assert _read_program_crossfade(db_path, p2.id) == 0
    assert reopened.get_fade_settings() == kept


def test_m4_partial_single_key_preservation_both_directions(
    tmp_path: Path,
) -> None:
    """INSERT OR IGNORE preserves whichever fade key already exists."""
    db_path = tmp_path / "partial.db"
    Database(db_path)
    _exec_sql(
        db_path,
        [
            ("UPDATE programs SET crossfade_ms = ?", (FADE_1800,)),
            (SET_SETTING_SQL, ("crossfade_ms", str(FADE_300))),
            ("DELETE FROM settings WHERE key = 'same_source_crossfade_ms'", ()),
        ],
    )
    assert Database(db_path).get_fade_settings() == _fade(FADE_300, FADE_1800)
    _exec_sql(
        db_path,
        [
            ("DELETE FROM settings WHERE key = 'crossfade_ms'", ()),
            (SET_SETTING_SQL, ("same_source_crossfade_ms", "0")),
        ],
    )
    assert Database(db_path).get_fade_settings() == _fade(FADE_1800, 0)


def _setup_tiebreak_db(db_path: Path) -> None:
    """Seed three programs with identical created_at for tie-break testing."""
    Database(db_path)
    ts = "2026-01-01T00:00:00+00:00"
    ins = (
        "INSERT INTO programs (id, name, default_source_id, "
        "fallback_source_id, crossfade_ms, created_at, updated_at) "
        "VALUES (?, ?, 'nas_default', 'br3_live', ?, ?, ?)"
    )
    rows = [
        ("id-z", "Alpha", FADE_2400, ts, ts),
        ("id-a", "Alpha", FADE_1500, ts, ts),
        ("id-0", "Beta", FADE_3000, ts, ts),
    ]
    _exec_sql(
        db_path, [("DELETE FROM programs", ()), *[(ins, r) for r in rows]]
    )


def test_m4_dangling_blank_missing_active_deterministic_tiebreak(
    tmp_path: Path,
) -> None:
    """Missing/blank/dangling active_program_id uses deterministic tie-break."""
    db_path = tmp_path / "tiebreak.db"
    _setup_tiebreak_db(db_path)
    del_sql = (
        "DELETE FROM settings WHERE key IN "
        "('crossfade_ms', 'same_source_crossfade_ms', 'active_program_id')"
    )
    for active_val in (None, "", "   ", "nonexistent"):
        stmts: list[tuple[str, tuple[object, ...]]] = [(del_sql, ())]
        if active_val is not None:
            stmts.append((SET_SETTING_SQL, ("active_program_id", active_val)))
        _exec_sql(db_path, stmts)
        assert Database(db_path).get_fade_settings() == _fade(FADE_1500)


def test_m4_zero_program_db_and_atomic_trigger_rollback(tmp_path: Path) -> None:
    """Zero-program DB succeeds safely; trigger abort rolls back atomically."""
    p_empty = tmp_path / "empty_progs.db"
    Database(p_empty)
    _exec_sql(p_empty, [("DELETE FROM programs", ()), (DEL_FADE_SQL, ())])
    empty_db = Database(p_empty)
    assert not _read_fade_rows(p_empty)
    assert empty_db.get_fade_settings() == _fade(FADE_DEFAULT)
    p_abort = tmp_path / "abort.db"
    Database(p_abort)
    trig = (
        "CREATE TRIGGER abort_second BEFORE INSERT ON settings "
        "WHEN NEW.key = 'same_source_crossfade_ms' "
        "BEGIN SELECT RAISE(ABORT, 'fail'); END;"
    )
    _exec_sql(
        p_abort,
        [
            ("UPDATE programs SET crossfade_ms = ?", (FADE_LEGACY_HIGH,)),
            (DEL_FADE_SQL, ()),
            (trig, ()),
        ],
    )
    with pytest.raises(sqlite3.IntegrityError):
        Database(p_abort)
    assert _read_program_crossfade(p_abort, DEF_PID) == FADE_LEGACY_HIGH
    assert not _read_fade_rows(p_abort)


def _field_deprecated(model: type[ProgramCreate], name: str) -> object:
    """Return the deprecated metadata flag for one Pydantic model field."""
    return model.model_fields[name].deprecated


def test_m4_program_crossfade_deprecated_and_zero_internal_warnings(
    tmp_path: Path,
) -> None:
    """Program crossfade_ms is deprecated with 0 internal DB write warnings."""
    assert _field_deprecated(ProgramCreate, "crossfade_ms") is True
    assert _field_deprecated(ProgramUpdate, "crossfade_ms") is True
    c_prop = ProgramCreate.model_json_schema()["properties"]["crossfade_ms"]
    u_prop = ProgramUpdate.model_json_schema()["properties"]["crossfade_ms"]
    assert c_prop["deprecated"] is True and u_prop["deprecated"] is True
    db = Database(tmp_path / "warn.db")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        prog = db.create_program(
            ProgramCreate(name="Clean", source_ids=["br3_live"])
        )
        db.update_program(
            prog.id, ProgramUpdate(name="Clean2", source_ids=["br3_live"])
        )
    assert not [w for w in caught if issubclass(w.category, DeprecationWarning)]
    with pytest.warns(DeprecationWarning):
        _ = ProgramCreate(name="Direct", source_ids=["br3_live"]).crossfade_ms


def _install_reader_sql_pause(
    monkeypatch: pytest.MonkeyPatch,
    sql_needle: str,
    target_hit: int,
    sync: tuple[threading.Event, threading.Event],
) -> None:
    """Pause the named reader thread before target_hit-th matching SQL."""
    at_mid, writer_done = sync
    real_connect = sqlite3.connect
    hits = [0]

    def _trace(sql: str) -> None:
        if sql_needle not in sql:
            return
        hits[0] += 1
        if hits[0] == target_hit:
            at_mid.set()
            writer_done.wait(timeout=SYNC_TIMEOUT)

    def _wrapped(database: str | Path) -> sqlite3.Connection:
        conn = real_connect(database)
        if threading.current_thread().name == READER_THREAD_NAME:
            conn.set_trace_callback(_trace)
        return conn

    monkeypatch.setattr(sqlite3, "connect", _wrapped)


def _run_paused_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    pause_spec: tuple[str, int],
    reader_fn: Callable[[], T],
    writer_fn: Callable[[], object],
) -> T:
    """Pause reader_fn mid-SQL, run writer_fn to commit, and return result."""
    at_mid, writer_done = threading.Event(), threading.Event()
    _install_reader_sql_pause(monkeypatch, *pause_spec, (at_mid, writer_done))
    result: list[T | Exception] = []

    def _worker() -> None:
        try:
            result.append(reader_fn())
        except (ValidationError, sqlite3.Error, ApiError) as exc:
            result.append(exc)

    thr = threading.Thread(target=_worker, name=READER_THREAD_NAME)
    thr.start()
    assert at_mid.wait(timeout=SYNC_TIMEOUT)
    writer_fn()
    writer_done.set()
    thr.join(timeout=SYNC_TIMEOUT)
    assert len(result) == 1 and not isinstance(result[0], Exception)
    return result[0]


def _slot_input(slot_id: str, source_id: str) -> ProgramSlotInput:
    """Build a minimal valid ProgramSlotInput for snapshot tests."""
    return ProgramSlotInput(
        id=slot_id,
        name=slot_id,
        start_minute=EXPECTED_SLOT_START,
        end_minute=EXPECTED_SLOT_END,
        source_ids=[source_id],
    )


def _prog_with_slot(name: str, slot_id: str, source_id: str) -> ProgramUpdate:
    """Build a ProgramUpdate carrying a single scheduled slot."""
    return ProgramUpdate(
        name=name,
        source_ids=["nas_default"],
        slots=[_slot_input(slot_id, source_id)],
    )


def test_get_active_program_atomic_wal_snapshot_during_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent update_program never causes ValidationError in active read."""
    db = Database(tmp_path / "snap_prog.db")
    db.update_program(DEF_PID, _prog_with_slot("P1", "slot-old", "br24_live"))
    db.cache.invalidate()
    new_upd = _prog_with_slot("P2", "slot-new", "antenne_bayern")
    snap = _run_paused_snapshot(
        monkeypatch,
        ("FROM program_slot_sources", 1),
        db.get_active_program,
        lambda: db.update_program(DEF_PID, new_upd),
    )
    assert snap.slots[0].id == "slot-old"
    assert snap.slots[0].source_ids == ["br24_live"]
    assert db.get_active_program().slots[0].id == "slot-new"


def test_get_fade_settings_atomic_wal_snapshot_during_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent set_fade_settings never causes torn FadeSettingsPayload."""
    db = Database(tmp_path / "snap_fade.db")
    old_fade, new_fade = _fade(FADE_100), _fade(FADE_4000)
    db.set_fade_settings(old_fade)
    db.cache.invalidate()
    snap = _run_paused_snapshot(
        monkeypatch,
        ("FROM settings", EXPECTED_TWO),
        db.get_fade_settings,
        lambda: db.set_fade_settings(new_fade),
    )
    assert snap == old_fade and db.get_fade_settings() == new_fade


def _gate_worker(
    ctx: AbstractContextManager[None],
    entered: threading.Event,
    release: threading.Event | None,
    log: tuple[list[str], str] | None = None,
) -> threading.Thread:
    """Spawn a thread holding a DbIoGate context with optional event log."""

    def _run() -> None:
        with ctx:
            if log is not None:
                log[0].append(f"{log[1]}_in")
            entered.set()
            if release is not None:
                release.wait(timeout=SYNC_TIMEOUT)
                if log is not None:
                    log[0].append(f"{log[1]}_out")

    thr = threading.Thread(target=_run)
    thr.start()
    return thr


def _assert_gate_writer_preference(gate: DbIoGate) -> None:
    """Verify exclusive waits for active shared and blocks late shared."""
    r1_in, r1_go, w_in, w_go, r2_in = (
        threading.Event() for _ in range(EXPECTED_FIVE)
    )
    order: list[str] = []
    t_r1 = _gate_worker(gate.shared(), r1_in, r1_go)
    assert r1_in.wait(timeout=SYNC_TIMEOUT)
    t_w = _gate_worker(gate.exclusive(), w_in, w_go, (order, "w"))
    assert not w_in.wait(timeout=WAIT_PROBE_SEC)
    t_r2 = _gate_worker(gate.shared(), r2_in, None, (order, "r2"))
    assert not r2_in.wait(timeout=WAIT_PROBE_SEC)
    r1_go.set()
    assert w_in.wait(timeout=SYNC_TIMEOUT) and not r2_in.is_set()
    w_go.set()
    assert not any(
        t.join(SYNC_TIMEOUT) or t.is_alive() for t in (t_r1, t_w, t_r2)
    )
    assert order == ["w_in", "w_out", "r2_in"]


def test_db_io_gate_concurrent_shared_and_writer_preference() -> None:
    """DbIoGate allows concurrent shared holders and prefers exclusive."""
    gate = DbIoGate()
    both_in = threading.Barrier(EXPECTED_TWO, timeout=SYNC_TIMEOUT)

    def _pair_reader() -> None:
        with gate.shared():
            both_in.wait()

    t_pair = threading.Thread(target=_pair_reader)
    t_pair.start()
    with gate.shared():
        both_in.wait()
    t_pair.join(timeout=SYNC_TIMEOUT)
    assert not t_pair.is_alive()
    _assert_gate_writer_preference(gate)


def test_db_cache_same_gen_slower_reader_does_not_overwrite() -> None:
    """Slower cold-miss reader on same generation cannot overwrite newer hit."""
    cache = DbCache()
    slow_in, fast_done = threading.Event(), threading.Event()
    slow_val, fast_val = _fade(FADE_100), _fade(FADE_4000)

    def _slow_loader() -> FadeSettingsPayload:
        slow_in.set()
        assert fast_done.wait(timeout=SYNC_TIMEOUT)
        return slow_val

    t_slow = threading.Thread(
        target=cache.get_fade_settings, args=(_slow_loader,)
    )
    t_slow.start()
    assert slow_in.wait(timeout=SYNC_TIMEOUT)
    assert cache.get_fade_settings(lambda: fast_val) == fast_val
    fast_done.set()
    t_slow.join(timeout=SYNC_TIMEOUT)
    assert cache.get_fade_settings(lambda: slow_val) == fast_val
