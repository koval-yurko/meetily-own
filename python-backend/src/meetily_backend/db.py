"""SQLite database of the app: <data-dir>/meeting_minutes.sqlite, the file the Rust app used before.

The schema migrations are the former sqlx migrations. They keep the sqlx history table
`_sqlx_migrations` (same version, description and SHA-384 checksum), so a database from an
older app version opens without change.
"""

import hashlib
import logging
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

DB_NAME = "meeting_minutes.sqlite"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_HISTORY_TABLE = """CREATE TABLE IF NOT EXISTS _sqlx_migrations (
    version BIGINT PRIMARY KEY,
    description TEXT NOT NULL,
    installed_on TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    success BOOLEAN NOT NULL,
    checksum BLOB NOT NULL,
    execution_time BIGINT NOT NULL
)"""


class DatabaseNotReady(Exception):
    """The database file does not exist yet: the Rust app creates it after onboarding or a legacy import."""


def load_migrations(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, str, bytes]]:
    """(version, description, sql) sorted by version, named like sqlx: <version>_<description>.sql."""
    result = []
    for path in sorted(directory.glob("*.sql")):
        version, _, name = path.stem.partition("_")
        result.append((int(version), name.replace("_", " "), path.read_bytes()))
    return sorted(result)


def migrate(conn: sqlite3.Connection, migrations: list[tuple[int, str, bytes]] | None = None) -> list[int]:
    """Applies the pending migrations in 1 transaction and returns their versions.

    The connection must be in autocommit mode (autocommit=True), so executescript() does not commit early.
    """
    migrations = load_migrations() if migrations is None else migrations
    conn.execute("BEGIN IMMEDIATE")  # write lock first: a 2nd process waits, then sees the new history
    try:
        conn.execute(_HISTORY_TABLE)
        applied = {v: (ok, bytes(c)) for v, ok, c in conn.execute("SELECT version, success, checksum FROM _sqlx_migrations")}
        done = []
        for version, description, sql in migrations:
            checksum = hashlib.sha384(sql).digest()
            if version in applied:
                ok, old = applied[version]
                if not ok:
                    raise RuntimeError(f"migration {version} is partially applied (dirty)")
                if old != checksum:
                    raise RuntimeError(f"migration {version} was applied with another checksum")
                continue
            started = time.perf_counter_ns()
            conn.executescript(sql.decode())
            conn.execute(
                "INSERT INTO _sqlx_migrations (version, description, success, checksum, execution_time) VALUES (?, ?, 1, ?, ?)",
                (version, description, checksum, time.perf_counter_ns() - started),
            )
            done.append(version)
        # Versions in the history that this app does not know come from a newer app: no downgrade (refactor-plan rule 5).
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return done


class Database:
    def __init__(self, data_dir: Path | None, after_migrate=None):
        self.path = data_dir / DB_NAME if data_dir else None
        self.after_migrate = after_migrate  # called once with the connection after the migrations
        self._migrated = False
        self._lock = threading.Lock()

    def connect(self) -> sqlite3.Connection:
        """A new connection (1 per request). Runs the migrations on the first call."""
        if self.path is None or not self.path.exists():
            # Do not create the file: the Rust app detects the first launch from its absence.
            raise DatabaseNotReady()
        conn = sqlite3.connect(self.path, timeout=10, autocommit=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if not self._migrated:
            with self._lock:
                if not self._migrated:
                    applied = migrate(conn)
                    if applied:
                        log.info("Applied database migrations %s", applied)
                    if self.after_migrate:
                        self.after_migrate(conn)
                    self._migrated = True
        return conn


def now() -> str:
    """The time format the Rust app wrote (chrono DateTime<Utc>): RFC 3339 with +00:00."""
    return datetime.now(UTC).isoformat()


def to_rfc3339(value: str) -> str:
    """Stored times come in 2 formats (RFC 3339, or 'YYYY-MM-DD HH:MM:SS.f' from naive UTC); return RFC 3339."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.isoformat()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """BEGIN ... COMMIT, ROLLBACK on error (the connections are in autocommit mode)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
