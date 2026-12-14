import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from meetily_backend import database_setup
from meetily_backend.app import create_app
from meetily_backend.db import DB_NAME, load_migrations, migrate

TOKEN = "t0ken"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

# _sqlx_migrations.checksum of the 1st migration in a database that the Rust app (sqlx) migrated.
SQLX_INITIAL_CHECKSUM = (
    "7458FF9FF8C4FC1D0C21FBA3078B72555ED8E7585C05C12F21E92A6406CE2FA5BDB37B1A571D0FD37BE9F1142786685B"
)


def open_db(path):
    conn = sqlite3.connect(path, autocommit=True)
    return conn


def old_database(path, upto: int):
    """A database as an older app version left it: the first `upto` migrations and 1 meeting."""
    conn = open_db(path)
    migrate(conn, load_migrations()[:upto])
    conn.execute(
        "INSERT INTO meetings (id, title, created_at, updated_at) VALUES ('m-old', 'Old meeting', ?, ?)",
        ("2025-09-20 10:00:00.5", "2025-09-20T10:00:00.5+00:00"),
    )
    conn.execute("INSERT INTO transcripts (id, meeting_id, transcript, timestamp) VALUES ('t1', 'm-old', 'Hello budget team', '10:00')")
    conn.close()


@pytest.fixture
def client(tmp_path):
    (tmp_path / DB_NAME).touch()
    return TestClient(create_app(TOKEN, tmp_path), headers=AUTH)


def test_checksums_match_sqlx():
    version, description, sql = load_migrations()[0]
    assert (version, description) == (20250916100000, "initial schema")
    assert hashlib.sha384(sql).hexdigest().upper() == SQLX_INITIAL_CHECKSUM
    assert len(load_migrations()) == 12  # 10 from sqlx, then Phase 4 sttConfig, then keep_title


def test_old_database_opens_and_is_migrated(tmp_path):
    old_database(tmp_path / DB_NAME, upto=2)  # before audio sync fields, speaker, notes, ...
    c = TestClient(create_app(TOKEN, tmp_path), headers=AUTH)
    assert c.get("/meetings").json() == [{"id": "m-old", "title": "Old meeting"}]
    meta = c.get("/meetings/m-old/metadata").json()
    assert meta["created_at"] == "2025-09-20T10:00:00.500000+00:00"
    conn = open_db(tmp_path / DB_NAME)
    history = conn.execute("SELECT version, success, checksum FROM _sqlx_migrations ORDER BY version").fetchall()
    assert [v for v, _, _ in history] == [v for v, _, _ in load_migrations()]
    assert all(ok == 1 for _, ok, _ in history)
    assert history[0][2].hex().upper() == SQLX_INITIAL_CHECKSUM
    assert "speaker" in {r[1] for r in conn.execute("PRAGMA table_info(transcripts)")}
    assert conn.execute("SELECT keep_title FROM meetings WHERE id = 'm-old'").fetchone()[0] == 0
    # A 2nd start finds nothing to do.
    assert migrate(conn) == []


def test_changed_migration_is_refused(tmp_path):
    conn = open_db(tmp_path / DB_NAME)
    migrate(conn, load_migrations()[:1])
    conn.execute("UPDATE _sqlx_migrations SET checksum = x'00'")
    with pytest.raises(RuntimeError, match="checksum"):
        migrate(conn)


def test_failed_migration_rolls_back(tmp_path):
    conn = open_db(tmp_path / DB_NAME)
    with pytest.raises(sqlite3.OperationalError):
        migrate(conn, [(1, "ok", b"CREATE TABLE a (x);"), (2, "bad", b"CREATE TABLE b (x); NOT SQL;")])
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "a" not in tables and "_sqlx_migrations" not in tables


def test_no_database_file_gives_503_and_creates_nothing(tmp_path):
    c = TestClient(create_app(TOKEN, tmp_path), headers=AUTH)
    assert c.get("/meetings").status_code == 503
    assert not (tmp_path / DB_NAME).exists()
    assert c.get("/health").status_code == 200


def test_meeting_lifecycle(client):
    segments = [
        {"id": "x", "text": "second part", "timestamp": "10:01", "audio_start_time": 65.2, "audio_end_time": 67.0, "duration": 1.8},
        {"id": "y", "text": "Budget review starts", "timestamp": "10:00", "audio_start_time": 1.0, "audio_end_time": 3.0, "duration": 2.0},
    ]
    created = client.post("/meetings", json={"meeting_title": "Weekly", "transcripts": segments, "folder_path": "/tmp/w"}).json()
    mid = created["meeting_id"]
    assert mid.startswith("meeting-") and created["status"] == "success"

    assert client.get("/meetings").json() == [{"id": mid, "title": "Weekly"}]
    meeting = client.get(f"/meetings/{mid}").json()
    assert meeting["title"] == "Weekly" and len(meeting["transcripts"]) == 2
    assert client.get(f"/meetings/{mid}/metadata").json()["folder_path"] == "/tmp/w"

    page = client.get(f"/meetings/{mid}/transcripts", params={"limit": 1, "offset": 0}).json()
    assert page["total_count"] == 2 and page["has_more"] is True
    assert page["transcripts"][0]["text"] == "Budget review starts"  # ordered by audio time

    assert client.patch(f"/meetings/{mid}", json={"title": "Renamed"}).status_code == 200
    assert client.get("/meetings").json()[0]["title"] == "Renamed"

    hits = client.get("/search", params={"q": "BUDGET"}).json()
    assert hits == [{"id": mid, "title": "Renamed", "matchContext": "Budget review starts", "timestamp": "10:00"}]
    assert client.get("/search", params={"q": " "}).json() == []

    export = client.get(f"/meetings/{mid}/export")
    assert export.headers["content-type"].startswith("text/markdown")
    assert export.text.startswith(f"# Transcript of the Meeting: {mid} - Renamed\n\n## Date: ")
    assert export.text.endswith("[00:01] Budget review starts  \n[01:05] second part  ")

    assert client.delete(f"/meetings/{mid}").json()["status"] == "success"
    assert client.get("/meetings").json() == []
    assert client.get(f"/meetings/{mid}").status_code == 404
    assert client.delete(f"/meetings/{mid}").status_code == 404
    assert client.patch(f"/meetings/{mid}", json={"title": "x"}).status_code == 404


def test_search_context_is_cut_around_the_match(client):
    text = "a" * 150 + "needle" + "b" * 150
    client.post("/meetings", json={"meeting_title": "T", "transcripts": [{"text": text, "timestamp": "1"}]})
    ctx = client.get("/search", params={"q": "needle"}).json()[0]["matchContext"]
    assert ctx == "..." + "a" * 100 + "needle" + "b" * 100 + "..."


def test_settings_round_trip(client):
    assert client.get("/settings/model").json() is None

    model = {"provider": "custom-openai", "model": "m", "whisperModel": "large-v3", "ollamaEndpoint": None}
    assert client.put("/settings/model", json=model).status_code == 200
    assert client.get("/settings/model").json() == model
    assert client.get("/settings/api-key/openai").status_code == 404  # removed: keys never leave the keychain
    assert client.get("/settings/transcript").status_code == 404  # removed in Phase 4: /settings/stt


@pytest.fixture
def no_homebrew(monkeypatch, tmp_path):
    """The tests never read a real Homebrew database of the developer's Mac."""
    monkeypatch.setattr(database_setup, "HOMEBREW_DBS", [tmp_path / "homebrew" / "meeting_minutes.db"])
    return tmp_path / "homebrew" / "meeting_minutes.db"


def test_setup_creates_a_fresh_database_with_default_settings(tmp_path, no_homebrew):
    data = tmp_path / "data"
    data.mkdir()
    c = TestClient(create_app(TOKEN, data), headers=AUTH)
    assert c.get("/database/status").json() == {"exists": False}
    assert c.get("/meetings").status_code == 503  # first launch: no file yet

    assert c.post("/database/setup").json() == {"status": "created"}
    assert c.get("/database/status").json()["exists"] is True
    assert c.get("/meetings").json() == []
    assert c.get("/settings/model").json() == {
        "provider": "custom-openai", "model": "", "whisperModel": "large-v3", "ollamaEndpoint": None,
    }
    assert c.post("/database/setup").json() == {"status": "exists"}  # a 2nd call changes nothing
    assert sorted(p.name for p in data.iterdir()) == [DB_NAME]  # no .tmp file left


def fastapi_backend_database(path):
    """A database of the old FastAPI backend (its last schema) with 1 meeting, 1 transcript and its settings."""
    conn = open_db(path)
    conn.executescript((Path(__file__).parent / "fixtures" / "legacy_backend_schema.sql").read_text())
    conn.execute(
        "INSERT INTO meetings (id, title, created_at, updated_at, folder_path) VALUES ('m-api', 'API meeting', '2025-09-20 10:00:00.5', '2025-09-20 10:00:00.5', '/tmp/rec')"
    )
    conn.execute(
        "INSERT INTO transcripts (id, meeting_id, transcript, timestamp, audio_start_time) VALUES ('t1', 'm-api', 'Hello budget team', '10:00', 1.5)"
    )
    conn.execute("INSERT INTO settings (id, provider, model, whisperModel, openaiApiKey) VALUES ('1', 'openai', 'gpt-4o', 'large-v3', 'sk-old')")
    conn.execute("INSERT INTO transcript_settings (id, provider, model, deepgramApiKey) VALUES ('1', 'deepgram', 'nova', 'dg-old')")
    conn.close()


@pytest.mark.parametrize("where", ["data_dir", "homebrew"])
def test_setup_imports_a_fastapi_backend_database(tmp_path, no_homebrew, where):
    data = tmp_path / "data"
    data.mkdir()
    legacy = data / database_setup.LEGACY_NAME if where == "data_dir" else no_homebrew
    legacy.parent.mkdir(exist_ok=True)
    fastapi_backend_database(legacy)
    c = TestClient(create_app(TOKEN, data), headers=AUTH)

    assert c.post("/database/setup").json() == {"status": "imported"}
    assert [m["title"] for m in c.get("/meetings").json()] == ["API meeting"]
    assert c.get("/meetings/m-api/metadata").json()["folder_path"] == "/tmp/rec"
    transcript = c.get("/meetings/m-api/transcripts", params={"limit": 10}).json()
    assert "Hello budget team" in str(transcript) and "1.5" in str(transcript)
    assert c.get("/settings/model").json()["model"] == "gpt-4o"
    conn = open_db(data / DB_NAME)
    assert conn.execute("SELECT count(*) FROM _sqlx_migrations").fetchone()[0] == len(load_migrations())
    # No plain-text key survives the import: the old LLM key is removed, the old STT settings are not copied.
    assert conn.execute("SELECT openaiApiKey FROM settings").fetchone() == (None,)
    assert conn.execute("SELECT count(*) FROM transcript_settings").fetchone() == (0,)


def test_setup_imports_a_rust_app_database(tmp_path, no_homebrew):
    data = tmp_path / "data"
    data.mkdir()
    legacy = data / database_setup.LEGACY_NAME
    old_database(legacy, upto=3)  # an older app version: 3 migrations applied by sqlx
    c = TestClient(create_app(TOKEN, data), headers=AUTH)

    assert c.post("/database/setup").json() == {"status": "imported"}
    assert [m["title"] for m in c.get("/meetings").json()] == ["Old meeting"]
    assert c.get("/settings/model").json() is None  # an import keeps the old settings (none here)
    assert legacy.exists()  # the source stays as it was
    conn = open_db(data / DB_NAME)
    assert conn.execute("SELECT count(*) FROM _sqlx_migrations").fetchone()[0] == len(load_migrations())


def test_setup_copies_pages_still_in_the_wal_file(tmp_path, no_homebrew):
    data = tmp_path / "data"
    data.mkdir()
    legacy = data / database_setup.LEGACY_NAME
    old_database(legacy, upto=3)
    writer = open_db(legacy)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("INSERT INTO meetings (id, title, created_at, updated_at) VALUES ('m-wal', 'In WAL', '2025-09-21', '2025-09-21')")
    assert (data / (database_setup.LEGACY_NAME + "-wal")).stat().st_size > 0
    c = TestClient(create_app(TOKEN, data), headers=AUTH)
    assert c.post("/database/setup").json() == {"status": "imported"}
    writer.close()
    assert sorted(m["title"] for m in c.get("/meetings").json()) == ["In WAL", "Old meeting"]


def test_failed_import_leaves_no_file(tmp_path, no_homebrew):
    data = tmp_path / "data"
    data.mkdir()
    (data / database_setup.LEGACY_NAME).write_bytes(b"not a database")
    c = TestClient(create_app(TOKEN, data), headers=AUTH, raise_server_exceptions=False)
    assert c.post("/database/setup").status_code == 500
    assert sorted(p.name for p in data.iterdir()) == [database_setup.LEGACY_NAME]
    assert c.get("/database/status").json()["exists"] is False  # the next start is a first launch again


def test_setup_without_data_dir_is_503():
    assert TestClient(create_app(TOKEN), headers=AUTH).post("/database/setup").status_code == 503


def test_remove_old_models(tmp_path):
    """Installs from before Phase 4 keep local models and their onboarding state; the sidecar deletes them."""
    (tmp_path / "models" / "parakeet").mkdir(parents=True)
    (tmp_path / "models" / "parakeet" / "encoder.onnx").write_bytes(b"x" * 1000)
    (tmp_path / "models" / "summary").mkdir()
    (tmp_path / "recordings").mkdir()
    (tmp_path / "recordings" / "audio.mp4").write_bytes(b"audio")
    status = tmp_path / database_setup.ONBOARDING_FILE
    status.write_text(
        '{"status": {"version": "1.0", "completed": true, "current_step": 4, "last_updated": "2026-12-01T00:00:00Z",'
        ' "model_status": {"parakeet": "downloaded", "selected_summary_model": "qwen3.5:4b"}}}'
    )
    keep = {"status": {"version": "1.0", "completed": True, "current_step": 4, "last_updated": "2026-12-01T00:00:00Z"}}

    database_setup.remove_old_models(tmp_path)
    assert not (tmp_path / "models").exists()
    assert (tmp_path / "recordings" / "audio.mp4").read_bytes() == b"audio"
    assert json.loads(status.read_text()) == keep

    database_setup.remove_old_models(tmp_path)  # the next start: nothing to do
    assert json.loads(status.read_text()) == keep
    assert sorted(p.name for p in tmp_path.iterdir()) == ["onboarding-status.json", "recordings"]


def test_remove_old_models_keeps_bad_or_missing_status(tmp_path):
    database_setup.remove_old_models(tmp_path)  # a fresh install: no models, no status file
    assert list(tmp_path.iterdir()) == []
    (tmp_path / database_setup.ONBOARDING_FILE).write_text("not json")
    database_setup.remove_old_models(tmp_path)
    assert (tmp_path / database_setup.ONBOARDING_FILE).read_text() == "not json"
