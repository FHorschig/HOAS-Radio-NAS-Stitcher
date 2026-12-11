import threading
from pathlib import Path

import pytest

from app import db_schema
from app.db import Database
from tests.helpers import spy_sqlite_opens

EXPECTED_REOPENS = 2


def _assert_wal_and_normal_sync(db: Database) -> None:
    """Assert Database opened in WAL mode with synchronous=NORMAL (1)."""
    with db._connect() as conn:  # pylint: disable=protected-access
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        sync_lvl = conn.execute("PRAGMA synchronous;").fetchone()[0]
    assert str(mode).lower() == "wal" and sync_lvl == 1


def _assert_worker_drain(db: Database) -> None:
    """Verify db.pool.close() closes connections cached on worker threads."""
    worker = threading.Thread(target=db.list_programs)
    worker.start()
    worker.join(timeout=1.0)
    assert not worker.is_alive()
    db.pool.close()


def test_sqlite_sync_pragma_defaults_normal_and_pool_reuses_conn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production defaults use WAL+NORMAL and reuse/drain per-thread conns."""
    monkeypatch.delenv("RADIO_DB_SYNC_OFF", raising=False)
    db = Database(tmp_path / "normal.db")
    _assert_wal_and_normal_sync(db)
    opens = spy_sqlite_opens(monkeypatch)
    db.set_language("en")
    db.cache.invalidate()
    assert db.get_language() == "en" and not opens
    _assert_worker_drain(db)
    assert db.set_language("de") == "de" and len(opens) == EXPECTED_REOPENS
    monkeypatch.setenv("RADIO_DB_SYNC_OFF", "1")
    off_conn = db_schema.open_connection(tmp_path / "normal.db")
    assert off_conn.execute("PRAGMA synchronous;").fetchone()[0] == 0
    off_conn.close()
    db.pool.close()
