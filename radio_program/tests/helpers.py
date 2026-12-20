import asyncio
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TypeVar
from zoneinfo import ZoneInfo

import pytest

from app.config import AppConfig
from app.db import Database
from app.models import ProgramSlot, ProgramSlotInput, ProgramUpdate, Source

_T = TypeVar("_T")

HTTP_OK = 200
HTTP_CREATED = 201
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_CONFLICT = 409
BERLIN_TZ = ZoneInfo("Europe/Berlin")


def berlin_dt(
    year: int,
    month: int,
    day: int,
    hour: int = 0,
    minute: int = 0,
) -> datetime:
    """Construct a timezone-aware Europe/Berlin datetime."""
    return datetime(year, month, day, hour, minute, tzinfo=BERLIN_TZ)


def make_test_config(tmp_path: Path, media: Path) -> AppConfig:
    """Create isolated AppConfig pointing at tmp_path/data and media."""
    opts = tmp_path / "options.json"
    return AppConfig(
        data_dir=tmp_path / "data",
        media_dir=media,
        options_file=opts,
        timezone="Europe/Berlin",
        lan_host="127.0.0.1",
        supervisor_token=None,
    )


def update_program_slots(db: Database, slot: ProgramSlotInput) -> None:
    """Replace active program slots with a single slot."""
    prog = db.get_active_program()
    payload = ProgramUpdate(
        name=prog.name,
        default_source_id=prog.default_source_id,
        fallback_source_id=prog.fallback_source_id,
        slots=[slot],
    )
    db.update_program(prog.id, payload)


def make_source(
    source_id: str,
    source_type: str = "radio",
    url: str | None = "https://example.com/live.mp3",
    path: str | None = None,
) -> Source:
    """Build a typed Source fixture for unit tests."""
    return Source(
        id=source_id,
        name=source_id,
        type=source_type,  # type: ignore[arg-type]
        url=url if source_type != "file" else None,
        path=path if source_type == "file" else None,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )


def make_slot(
    slot_id: str,
    start_min: int,
    end_min: int,
    source_ids: list[str],
    repeat_hourly: bool = False,
) -> ProgramSlot:
    """Build a typed ProgramSlot fixture for unit tests."""
    return ProgramSlot(
        id=slot_id,
        name=slot_id,
        enabled=True,
        selection_mode="queue",
        start_minute=start_min,
        end_minute=end_min,
        repeat_hourly=repeat_hourly,
        weekdays=[0, 1, 2, 3, 4, 5, 6],
        soft_end=True,
        source_fill_modes={},
        sort_order=0,
        source_ids=source_ids,
    )


def make_hourly_slot(
    slot_id: str,
    start_min: int,
    end_min: int,
    source_ids: list[str],
    repeat_until: int | None = None,
) -> ProgramSlot:
    """Build an hourly ProgramSlot fixture with optional repeat_until cutoff."""
    return make_slot(
        slot_id, start_min, end_min, source_ids, repeat_hourly=True
    ).model_copy(update={"repeat_until_minute": repeat_until})


class FakeStdin:
    """In-memory stdin writer matching asyncio.StreamWriter subset."""

    def __init__(self, target: asyncio.StreamReader | None = None) -> None:
        """Initialize fake stdin optionally echoing into stdout reader."""
        self.written = bytearray()
        self._target = target
        self.fail_next = False

    def write(self, data: bytes) -> None:
        """Record written PCM and optionally emit synthetic MP3 bytes."""
        if self.fail_next:
            self.fail_next = False
            raise BrokenPipeError("simulated encoder crash")
        self.written.extend(data)
        if self._target is not None:
            self._target.feed_data(b"ID3_FAKE_MP3")

    async def drain(self) -> None:
        """Yield to event loop cleanly."""
        await asyncio.sleep(0)


class FakeProcess:
    """In-memory fake subprocess implementing AsyncProcess protocol."""

    def __init__(
        self,
        chunks: list[bytes] | None = None,
        exit_code: int = 0,
        stall: bool = False,
        is_encoder: bool = False,
    ) -> None:
        """Initialize fake process with optional PCM chunks or stall mode."""
        self.returncode: int | None = None
        self.stdout: asyncio.StreamReader = asyncio.StreamReader()
        self.stderr: asyncio.StreamReader = asyncio.StreamReader()
        self.stdin: FakeStdin | None = (
            FakeStdin(self.stdout) if is_encoder else None
        )
        self._done = asyncio.Event()
        self._exit_code = exit_code
        self.terminated = False
        if not is_encoder and not stall:
            self._feed_chunks(chunks or [], exit_code)

    def _feed_chunks(self, chunks: list[bytes], exit_code: int) -> None:
        """Preload stdout chunks and optionally close EOF."""
        for chunk in chunks:
            self.stdout.feed_data(chunk)
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self.returncode = exit_code
        self._done.set()

    def push_pcm(self, chunk: bytes) -> None:
        """Feed live PCM bytes into stdout."""
        self.stdout.feed_data(chunk)

    def finish(self, exit_code: int = 0) -> None:
        """Close stdout/stderr and resolve wait()."""
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self.returncode = exit_code
        self._done.set()

    def terminate(self) -> None:
        """Mark process terminated and unblock wait()."""
        self.terminated = True
        self.finish(self._exit_code)

    def kill(self) -> None:
        """Mark process killed and unblock wait()."""
        self.terminated = True
        self.finish(-9)

    async def wait(self) -> int:
        """Wait until process finishes."""
        await self._done.wait()
        return self.returncode if self.returncode is not None else 0

    async def communicate(self) -> tuple[bytes, bytes]:
        """Return buffered stdout and stderr."""
        out = await self.stdout.read()
        err = await self.stderr.read()
        return out, err


def spy_sqlite_opens(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Wrap sqlite3.connect to count connection opens while delegating."""
    opens: list[int] = []
    real_connect = sqlite3.connect

    def _counted(
        database: str | Path, check_same_thread: bool = True
    ) -> sqlite3.Connection:
        opens.append(1)
        return real_connect(database, check_same_thread=check_same_thread)

    monkeypatch.setattr(sqlite3, "connect", _counted)
    return opens


def spy_db_reads(monkeypatch: pytest.MonkeyPatch, db: Database) -> list[int]:
    """Wrap Database._read to count SQLite read transactions."""
    reads: list[int] = []
    orig_read = db._read  # pylint: disable=protected-access

    def _counted(fn: Callable[[sqlite3.Connection], _T]) -> _T:
        reads.append(1)
        return orig_read(fn)

    monkeypatch.setattr(db, "_read", _counted)
    return reads
