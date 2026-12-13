"""First launch: onboarding creates the database file, or imports the database of an older Meetily install.

2 kinds of older database: a file of the Rust/sqlx app (it has `_sqlx_migrations`), and a file of the
old FastAPI backend (no migration history; its rows are copied into a new schema).

The file is built as <name>.tmp (copy or new file, then all migrations) and renamed at the end,
so a failed import leaves no file and the next start is a first launch again.
"""

import json
import logging
import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from .db import migrate, transaction

router = APIRouter(prefix="/database")

# Databases of older installs, checked in this order: the Homebrew Python backend (Apple Silicon, Intel),
# then <data-dir>/meeting_minutes.db (the Python backend's file name).
HOMEBREW_DBS = [Path("/opt/homebrew/var/meetily/meeting_minutes.db"), Path("/usr/local/var/meetily/meeting_minutes.db")]
LEGACY_NAME = "meeting_minutes.db"

# Its STT settings are for removed local models and hold plain-text keys (migration 20261212 clears them
# in a migrated file): the user sets up the STT service in onboarding, as on a fresh install.
NOT_COPIED = {"transcript_settings"}

# Left by installs from before Phase 4: local Whisper/Parakeet/summary models (GBs) and their onboarding state.
# The app uses external STT/LLM services now; nothing reads them.
OLD_MODELS_DIR = "models"
ONBOARDING_FILE = "onboarding-status.json"

_lock = threading.Lock()  # 2 setup calls at once (React runs effects twice in dev) must not both build the file


def remove_old_models(data_dir: Path) -> None:
    """Deletes <data-dir>/models/ and status.model_status in onboarding-status.json. Without them it does nothing."""
    log = logging.getLogger(__name__)
    models = data_dir / OLD_MODELS_DIR
    if models.is_dir() and not models.is_symlink():
        size = sum(f.stat().st_size for f in models.rglob("*") if f.is_file() and not f.is_symlink())
        shutil.rmtree(models, ignore_errors=True)
        log.info("Removed old local models: %.1f GB", size / 1e9)
    status = data_dir / ONBOARDING_FILE
    try:
        data = json.loads(status.read_text())
    except (OSError, ValueError):
        return
    entry = data.get("status") if isinstance(data, dict) else None  # a Tauri store: {"status": {...}}
    if isinstance(entry, dict) and entry.pop("model_status", None) is not None:
        tmp = status.with_name(status.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(status)


def legacy_database(data_dir: Path) -> Path | None:
    for path in [*HOMEBREW_DBS, data_dir / LEGACY_NAME]:
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def has_migration_history(path: Path) -> bool:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE name = '_sqlx_migrations'").fetchone() is not None


def copy_rows(conn: sqlite3.Connection, source: Path) -> None:
    """Copies the rows of a database from the old FastAPI backend (no migration history) into the new schema.

    Its schema already has columns that the migrations add again (folder_path, the audio times), so the
    migrations cannot run on the file itself. Only the columns that both schemas have are copied.
    The plain-text LLM keys in `settings` are removed after this by llm_settings.move_keys_to_keychain.
    """
    conn.execute("ATTACH DATABASE ? AS legacy", (str(source),))
    try:
        with transaction(conn):
            tables = [r[0] for r in conn.execute("SELECT name FROM legacy.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
            for table in tables:
                if table in NOT_COPIED:
                    continue
                quoted = '"' + table.replace('"', '""') + '"'
                new_columns = {r[1] for r in conn.execute(f"PRAGMA main.table_info({quoted})")}
                columns = [r[1] for r in conn.execute(f"PRAGMA legacy.table_info({quoted})") if r[1] in new_columns]
                if columns:
                    names = ", ".join('"' + c.replace('"', '""') + '"' for c in columns)
                    conn.execute(f"INSERT INTO main.{quoted} ({names}) SELECT {names} FROM legacy.{quoted}")
    finally:
        conn.execute("DETACH DATABASE legacy")


@router.get("/status")
def status(request: Request):
    """exists=false means first launch."""
    path = request.app.state.db.path
    return {"exists": bool(path and path.exists())}


@router.post("/setup")
def setup(request: Request):
    """Imports the first legacy database found, else creates an empty one with the default settings."""
    db = request.app.state.db
    if db.path is None:
        raise HTTPException(503, "The backend has no data directory")
    with _lock:
        if db.path.exists():
            return {"status": "exists"}
        source = legacy_database(db.path.parent)
        tmp = db.path.with_name(db.path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(tmp, autocommit=True)) as conn:
                if source and has_migration_history(source):
                    # A file of the Rust/sqlx app: copy it whole, then add the newer migrations.
                    # backup() also copies the pages that are still in the source's -wal file; a file copy loses them.
                    with closing(sqlite3.connect(source)) as src:
                        src.backup(conn)
                    migrate(conn)
                else:
                    migrate(conn)
                    if source:
                        copy_rows(conn, source)
                if not source:
                    # The summary LLM is the OpenAI-compatible endpoint, not set up yet (onboarding or Settings).
                    # whisperModel is a required column of the old schema.
                    conn.execute(
                        "INSERT INTO settings (id, provider, model, whisperModel) VALUES ('1', 'custom-openai', '', 'large-v3')"
                    )
            tmp.replace(db.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    db.connect().close()  # the start-up work after the migrations (llm_settings, summary) runs once now
    return {"status": "imported" if source else "created"}
