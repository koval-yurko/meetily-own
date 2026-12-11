import hashlib
import sqlite3

import pytest
from fastapi.testclient import TestClient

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
    assert len(load_migrations()) == 10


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
    assert client.get("/settings/transcript").json() == {"provider": "parakeet", "model": "parakeet-tdt-0.6b-v3-int8", "apiKey": None}

    model = {"provider": "openai", "model": "gpt-4o", "whisperModel": "large-v3", "apiKey": "sk-1", "ollamaEndpoint": None}
    assert client.put("/settings/model", json=model).status_code == 200
    assert client.get("/settings/model").json() == model
    assert client.get("/settings/api-key/openai").json() == "sk-1"
    assert client.get("/settings/api-key/groq").json() == ""
    assert client.get("/settings/api-key/nope").status_code == 400

    assert client.put("/settings/transcript", json={"provider": "deepgram", "model": "nova", "apiKey": "dg"}).status_code == 200
    assert client.get("/settings/transcript").json() == {"provider": "deepgram", "model": "nova", "apiKey": "dg"}
    assert client.get("/settings/transcript/api-key/deepgram").json() == "dg"

    assert client.get("/settings/custom-openai").json() is None
    bad = {"endpoint": "ftp://x", "model": "m"}
    assert client.put("/settings/custom-openai", json=bad).status_code == 400
    assert client.put("/settings/custom-openai", json={"endpoint": "http://x", "model": "m", "temperature": 3}).status_code == 422
    custom = {"endpoint": " http://llm/v1 ", "apiKey": "ck", "model": "m", "maxTokens": 100, "temperature": 0.2, "topP": None}
    assert client.put("/settings/custom-openai", json=custom).status_code == 200
    assert client.get("/settings/custom-openai").json() == {**custom, "endpoint": "http://llm/v1"}
    assert client.get("/settings/api-key/custom-openai").json() == "ck"


def test_migrate_route_creates_the_schema_in_a_new_file(tmp_path):
    c = TestClient(create_app(TOKEN, tmp_path), headers=AUTH)
    assert c.post("/database/migrate").status_code == 503  # no file yet
    (tmp_path / DB_NAME).touch()  # the Rust app creates the empty file
    assert c.post("/database/migrate").json() == {"status": "ok"}
    assert c.get("/meetings").json() == []
