import os
import sqlite3
import threading
from pathlib import Path


def sync_pragma() -> str:
    """Return synchronous PRAGMA matching runtime or test environment."""
    if os.environ.get("RADIO_DB_SYNC_OFF") == "1":
        return "PRAGMA synchronous=OFF;"
    return "PRAGMA synchronous=NORMAL;"


def open_connection(db_path: Path) -> sqlite3.Connection:
    """Open SQLite connection with row factory, FK enforcement, and sync."""
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute(sync_pragma())
    return conn


def apply_schema_ddl(conn: sqlite3.Connection, schema_sql: str) -> None:
    """Execute DDL statements inside the caller's active transaction."""
    for raw in schema_sql.split(";"):
        stmt = raw.strip()
        if stmt:
            conn.execute(stmt)


class ConnectionPool:
    """Thread-keyed persistent SQLite connection manager with safe drain."""

    def __init__(self, db_path: Path) -> None:
        """Initialize pool targeting db_path with write and pool locks."""
        self._db_path = db_path
        self._pool_lock = threading.Lock()
        self._conns: dict[int, sqlite3.Connection] = {}
        self.lock = threading.Lock()

    def get(self) -> sqlite3.Connection:
        """Return cached connection for the current thread or open one."""
        tid = threading.get_ident()
        with self._pool_lock:
            conn = self._conns.get(tid)
            if conn is None:
                conn = open_connection(self._db_path)
                self._conns[tid] = conn
            return conn

    def close(self) -> None:
        """Close all pooled SQLite connections across all threads."""
        with self._pool_lock:
            conns = list(self._conns.values())
            self._conns.clear()
        for conn in conns:
            conn.close()
