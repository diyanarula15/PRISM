"""SQLite persistence with the built-in sqlite3 module.

One connection per operation: `connect()` hands one out, commits when the block succeeds and rolls back
when it raises. A connection whose block committed cleanly goes back to a small per-thread idle pool keyed
by database file, so the next operation skips SQLite's ~2 ms open + schema parse; a connection whose block
raised is closed, and a pooled one is reopened if its file was replaced. All SQL is parameterized.

The database file is created on backend start (`create_tables()` in the FastAPI lifespan). It holds
user state only; the catalog files under data/catalog are never written.
"""

import os
import sqlite3
import threading
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

from app.config import DB_PATH
from app.prism.migrations import apply_prism_migrations

TABLES = (
    """CREATE TABLE IF NOT EXISTS packages (
    id TEXT PRIMARY KEY,
    request_json TEXT NOT NULL,
    package_json TEXT NOT NULL,
    total_inr INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL
        CHECK (status IN ('PLANNED', 'BOOKED')),
    catalog_fingerprint TEXT,
    validation_mode TEXT NOT NULL DEFAULT 'INITIAL',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    proven_minimum INTEGER NOT NULL DEFAULT 0 CHECK (proven_minimum IN (0, 1))
    )""",

    """CREATE TABLE IF NOT EXISTS reservations (
    reference TEXT PRIMARY KEY,
    package_id TEXT NOT NULL UNIQUE,
    trip_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (package_id) REFERENCES packages(id)
    )""",

    """CREATE TABLE IF NOT EXISTS saved_trips (
    package_id TEXT PRIMARY KEY REFERENCES packages(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
    )""",
)

TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS reservations_no_update
    BEFORE UPDATE ON reservations BEGIN
        SELECT RAISE(ABORT, 'confirmed reservations are immutable');
    END""",
    """CREATE TRIGGER IF NOT EXISTS reservations_no_delete
    BEFORE DELETE ON reservations BEGIN
        SELECT RAISE(ABORT, 'confirmed reservations are retained');
    END""",
    """CREATE TRIGGER IF NOT EXISTS reservations_valid_reference
    BEFORE INSERT ON reservations
    WHEN NEW.reference IS NULL OR length(NEW.reference) != 10 OR NEW.reference GLOB '*[^0-9]*'
    BEGIN SELECT RAISE(ABORT, 'invalid reservation reference'); END""",
    """CREATE TRIGGER IF NOT EXISTS booked_package_no_update
    BEFORE UPDATE ON packages WHEN OLD.status = 'BOOKED'
    BEGIN SELECT RAISE(ABORT, 'booked packages are immutable'); END""",
)


def db_path() -> Path:
    """The database file: $HOLIDAY_DB_PATH when set, else backend/app.db. Read on every call so a
    test can point the app at a temporary file."""
    return Path(os.environ.get("HOLIDAY_DB_PATH") or DB_PATH)


# Idle connections per thread: {database file: (connection, (st_dev, st_ino))}, least recently used first.
_IDLE = threading.local()
_IDLE_MAX_FILES = 2


def _file_identity(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino


def _open_connection(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA cache_size = -65536")
        conn.execute("PRAGMA temp_store = MEMORY")
        try:
            conn.execute("PRAGMA mmap_size = 268435456")
        except sqlite3.OperationalError:
            pass
    except BaseException:
        conn.close()
        raise
    return conn


def _idle_pool() -> "OrderedDict[str, tuple[sqlite3.Connection, tuple[int, int]]]":
    pool = getattr(_IDLE, "pool", None)
    if pool is None:
        pool = _IDLE.pool = OrderedDict()
    return pool


def _checkout(path: Path) -> sqlite3.Connection:
    entry = _idle_pool().pop(str(path), None)
    if entry is not None:
        conn, identity = entry
        if identity == _file_identity(path):
            return conn
        conn.close()  # the file was deleted or replaced: never read through a stale handle
    return _open_connection(path)


def _checkin(path: Path, conn: sqlite3.Connection) -> None:
    pool = _idle_pool()
    key = str(path)
    identity = _file_identity(path)
    if identity is None or key in pool or conn.in_transaction:
        conn.close()
        return
    pool[key] = (conn, identity)
    while len(pool) > _IDLE_MAX_FILES:
        pool.popitem(last=False)[1][0].close()


def close_idle_connections() -> None:
    """Close this thread's pooled connections (e.g. before deleting or replacing a database file)."""
    pool = _idle_pool()
    while pool:
        pool.popitem()[1][0].close()


@contextmanager
def connect(immediate: bool = False):
    """Yield a connection, commit writes on success, roll back on error.

    `immediate=True` takes SQLite's write lock up front (BEGIN IMMEDIATE), so a read-check-write
    sequence inside the block cannot interleave with another writer.
    """
    path = db_path()
    conn = _checkout(path)
    conn.isolation_level = None if immediate else "DEFERRED"
    committed = False
    try:
        if immediate:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
        committed = True
    except BaseException:
        try:
            conn.rollback()
        finally:
            conn.close()
        raise
    finally:
        if committed:
            _checkin(path, conn)


def _configure_wal_mode(target: Path) -> None:
    """Enable WAL mode and refresh SQLite planner statistics (`PRAGMA optimize`)."""
    if str(target) == ":memory:":
        return
    conn = sqlite3.connect(target, timeout=5.0)
    try:
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()
        if mode and str(mode[0]).lower() == "wal":
            conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA optimize")
    except sqlite3.OperationalError:
        pass
    finally:
        conn.close()


def create_tables() -> None:
    """Initialize or migrate the database in one atomic transaction. Safe to call repeatedly."""
    target = db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with connect(immediate=True) as conn:
        for statement in TABLES:
            conn.execute(statement)
        apply_prism_migrations(conn)
        for statement in TRIGGERS:
            conn.execute(statement)
    _configure_wal_mode(target)
