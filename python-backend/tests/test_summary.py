import asyncio
import json
import sqlite3

import pytest
from fakes.fake_llm_server import GOOD_KEY, MODEL, FakeLlmServer
from fastapi.testclient import TestClient

from meetily_backend import keychain
from meetily_backend.app import create_app
from meetily_backend.db import DB_NAME
from meetily_backend.llm import LlmError, OpenAICompatLLM, check_connection
from meetily_backend.summary import chunk_text, clean_markdown, get_template, is_renderable, strip_title
from meetily_backend.summary_language import detect

TOKEN = "t0ken"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TRANSCRIPT = "[00:01] Anna: The budget report is late.\n[00:05] Ben: We ship it on Friday then."


@pytest.fixture(scope="module")
def llm():
    with FakeLlmServer() as server:
        yield server


@pytest.fixture(autouse=True)
def reset_llm(llm):
    llm.app.state.streaming, llm.app.state.delay = True, 0.0
    llm.app.state.requests.clear()


@pytest.fixture
def app_client(tmp_path):
    (tmp_path / DB_NAME).touch()
    with TestClient(create_app(TOKEN, tmp_path), headers=AUTH) as c:  # `with`: background jobs keep their loop
        c.db_path = tmp_path / DB_NAME
        c.post("/meetings", json={"meeting_title": "Untitled", "transcripts": [
            {"text": "The budget report is late.", "timestamp": "10:00", "audio_start_time": 1.0},
            {"text": "We ship it on Friday then.", "timestamp": "10:01", "audio_start_time": 5.0},
        ]})
        c.meeting_id = c.get("/meetings").json()[0]["id"]
        yield c


def configure(c, llm, key=GOOD_KEY):
    r = c.put("/settings/llm", json={"baseUrl": llm.url, "model": MODEL, "apiKey": key})
    assert r.status_code == 200, r.text


def events(c, meeting_id):
    with c.stream("GET", f"/summaries/{meeting_id}/events") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        return [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]


def transcripts(c):
    return [(t["text"], t["timestamp"]) for t in c.get(f"/meetings/{c.meeting_id}").json()["transcripts"]]


def run(c, **extra):
    r = c.post("/summaries", json={"meeting_id": c.meeting_id, "text": TRANSCRIPT, "template_id": "standard_meeting", **extra})
    assert r.status_code == 202, r.text
    return r.json()["process_id"], events(c, c.meeting_id)


# --- LLM adapter -------------------------------------------------------------------------------


def test_adapter_streams_and_falls_back_to_completions(llm):
    client = OpenAICompatLLM(llm.url, GOOD_KEY, MODEL)
    assert asyncio.run(client.list_models()) == [MODEL, "other-model"]
    from meetily_backend.llm import LlmRequest

    req = LlmRequest(system="s", messages=[{"role": "user", "content": "u"}])
    seen = []
    r = asyncio.run(client.generate(req, seen.append))
    assert r.text.startswith("# Weekly budget sync") and client.streaming is True and seen[-1] == len(r.text)

    llm.app.state.streaming = False
    client = OpenAICompatLLM(llm.url, GOOD_KEY, MODEL)
    r = asyncio.run(client.generate(req))
    assert r.text.startswith("# Weekly budget sync") and client.streaming is False
    assert [stream for _, stream in llm.app.state.requests] == [True, True, False]


def test_adapter_maps_errors_without_retrying_auth(llm):
    client = OpenAICompatLLM(llm.url, "wrong", MODEL)
    with pytest.raises(LlmError) as e:
        asyncio.run(client.list_models())
    assert e.value.kind == "auth" and "API key" in str(e.value)
    with pytest.raises(LlmError) as e:  # no network: nothing listens on port 9
        asyncio.run(OpenAICompatLLM("http://127.0.0.1:9/v1", GOOD_KEY, MODEL).list_models())
    assert e.value.kind == "transient"


def test_connection_test_reports_streaming(llm):
    ok = asyncio.run(check_connection(OpenAICompatLLM(llm.url, GOOD_KEY, MODEL)))
    assert (ok.ok, ok.streaming) == (True, True)
    llm.app.state.streaming = False
    ok = asyncio.run(check_connection(OpenAICompatLLM(llm.url, GOOD_KEY, MODEL)))
    assert (ok.ok, ok.streaming) == (True, False)
    bad = asyncio.run(check_connection(OpenAICompatLLM(llm.url, "wrong", MODEL)))
    assert (bad.ok, bad.kind) == (False, "auth")
    missing = asyncio.run(check_connection(OpenAICompatLLM(llm.url, GOOD_KEY, "no-such-model")))
    assert (missing.ok, missing.kind) == (False, "bad_request")


# --- helpers -----------------------------------------------------------------------------------


def test_chunking_covers_the_text_with_overlap():
    text = " ".join(f"Sentence number {i} is here." for i in range(400))
    chunks = chunk_text(text, 200, 20)
    assert len(chunks) > 1 and chunks[0] == text[: len(chunks[0])]
    assert all(len(c) <= 572 for c in chunks)  # 200 tokens / 0.35 = 572 chars
    assert text.endswith(chunks[-1])
    assert chunk_text("short", 200, 20) == ["short"] and chunk_text("", 200, 20) == []


def test_markdown_cleaning_and_validation():
    assert clean_markdown("<think>private</think>```markdown\n# T\nBody\n```") == ("# T\nBody", True)
    assert strip_title("# Title\n## A\nx") == "## A\nx" and strip_title("No title") == "No title"
    assert not is_renderable({"markdown": "   "})
    assert not is_renderable({"summary_json": [{"content": [{"type": "text", "text": "<think>x</think>"}]}]})
    assert is_renderable({"summary_json": [{"content": [{"type": "text", "text": "Visible"}]}]})


def test_language_detection():
    assert detect(["The team agreed to ship the budget report on Friday after the review."]) == {"language": "en", "reason": "detected"}
    assert detect(["ok"]) == {"language": None, "reason": "empty"}


# --- settings and keychain ---------------------------------------------------------------------


def test_llm_settings_keep_the_key_in_the_keychain(app_client, llm, memory_keyring):
    c = app_client
    assert c.get("/settings/llm").json()["baseUrl"] is None
    assert c.put("/settings/llm", json={"baseUrl": "ftp://x", "model": "m"}).status_code == 400
    configure(c, llm)
    got = c.get("/settings/llm").json()
    assert got == {"baseUrl": llm.url, "model": MODEL, "hasApiKey": True, "maxTokens": None, "temperature": None, "topP": None, "source": "settings"}
    assert keychain.get(keychain.LLM_ACCOUNT) == GOOD_KEY
    row = sqlite3.connect(c.db_path).execute("SELECT * FROM settings").fetchone()
    assert GOOD_KEY not in json.dumps(row)  # the database has no key
    # apiKey omitted keeps the key; "" deletes it
    assert c.put("/settings/llm", json={"baseUrl": llm.url, "model": MODEL}).status_code == 200
    assert keychain.get(keychain.LLM_ACCOUNT) == GOOD_KEY
    assert c.post("/llm/models", json={}).json() == {"models": [MODEL, "other-model"]}
    assert c.post("/llm/test", json={}).json()["ok"] is True
    assert c.post("/llm/models", json={"apiKey": "wrong"}).status_code == 502
    c.put("/settings/llm", json={"baseUrl": llm.url, "model": MODEL, "apiKey": ""})
    assert c.get("/settings/llm").json()["hasApiKey"] is False


def test_env_overrides_settings(app_client, monkeypatch):
    monkeypatch.setenv("CLAUDE_OCP_URL", "http://env/v1")
    monkeypatch.setenv("CLAUDE_OCP_MODEL", "env-model")
    got = app_client.get("/settings/llm").json()
    assert (got["baseUrl"], got["model"], got["source"]) == ("http://env/v1", "env-model", "env")


def test_old_plain_text_keys_move_to_the_keychain(tmp_path):
    (tmp_path / DB_NAME).touch()
    app = create_app(TOKEN, tmp_path)
    conn = sqlite3.connect(tmp_path / DB_NAME)
    conn.execute(
        "INSERT INTO settings (id, provider, model, whisperModel, openaiApiKey, customOpenAIConfig) VALUES ('1', 'custom-openai', 'm', 'large-v3', 'sk-old', ?)",
        (json.dumps({"endpoint": "http://llm/v1", "apiKey": "ck-old", "model": "m"}),),
    )
    conn.commit()
    app.state.db._migrated = False  # as at the next app start
    app.state.db.connect().close()
    row = conn.execute("SELECT openaiApiKey, customOpenAIConfig FROM settings").fetchone()
    assert row[0] is None and "ck-old" not in row[1] and json.loads(row[1])["endpoint"] == "http://llm/v1"
    assert keychain.get(keychain.LLM_ACCOUNT) == "ck-old"


# --- summary jobs ------------------------------------------------------------------------------


def test_summary_of_a_short_meeting(app_client, llm):
    c = app_client
    configure(c, llm)
    before = transcripts(c)
    process_id, evs = run(c, summary_language="en")
    assert evs[-1]["status"] == "completed" and evs[-1]["start"] == process_id
    assert any(e.get("progress", {}).get("message", "").startswith("Writing the report") for e in evs)
    data = evs[-1]["data"]
    assert data["markdown"].startswith("**Summary**") and "Friday" in data["markdown"]
    assert evs[-1]["meetingName"] == "Weekly budget sync"  # the summary title renames the meeting
    assert c.get(f"/summaries/{c.meeting_id}").json()["status"] == "completed"
    assert transcripts(c) == before
    # a finished job: the stream sends the state once
    assert [e["status"] for e in events(c, c.meeting_id)] == ["completed"]


def test_summary_keeps_a_kept_title(app_client, llm):
    c = app_client
    configure(c, llm)
    c.post("/meetings", json={"meeting_title": "Zoom call", "keep_title": True, "transcripts": [
        {"text": "The budget report is late.", "timestamp": "10:00", "audio_start_time": 1.0}]})
    c.meeting_id = c.get("/meetings").json()[0]["id"]
    _, evs = run(c, summary_language="en")
    assert evs[-1]["status"] == "completed"
    assert evs[-1]["meetingName"] == "Zoom call"
    assert c.get(f"/meetings/{c.meeting_id}").json()["title"] == "Zoom call"


def test_summary_in_another_language_is_translated(app_client, llm):
    configure(app_client, llm)
    _, evs = run(app_client, summary_language="de")
    assert "Freitag" in evs[-1]["data"]["markdown"]
    assert sum("translator" in system for system, _ in llm.app.state.requests) == 1


def test_wrong_key_fails_keeps_transcript_and_previous_summary(app_client, llm):
    c = app_client
    configure(c, llm)
    run(c, summary_language="en")
    previous = c.get(f"/summaries/{c.meeting_id}").json()["data"]
    before = transcripts(c)
    configure(c, llm, key="wrong")
    _, evs = run(c, summary_language="en")
    assert evs[-1]["status"] == "failed" and "API key" in evs[-1]["error"]
    assert evs[-1]["data"] == previous  # restored from result_backup
    assert transcripts(c) == before


def test_no_network_fails_with_a_message(app_client):
    c = app_client
    c.put("/settings/llm", json={"baseUrl": "http://127.0.0.1:9/v1", "model": MODEL, "apiKey": GOOD_KEY})
    import meetily_backend.llm as llm_module

    llm_module.RETRY_DELAYS, saved = (0.0, 0.0, 0.0), llm_module.RETRY_DELAYS
    try:
        _, evs = run(c, summary_language="en")
    finally:
        llm_module.RETRY_DELAYS = saved
    assert evs[-1]["status"] == "failed" and "not reachable" in evs[-1]["error"]


def test_summary_without_settings_is_refused(app_client):
    r = app_client.post("/summaries", json={"meeting_id": app_client.meeting_id, "text": TRANSCRIPT})
    assert r.status_code == 400 and "Settings" in r.json()["detail"]


def test_cancel(app_client, llm):
    c = app_client
    configure(c, llm)
    llm.app.state.delay = 1.0
    process_id = c.post("/summaries", json={"meeting_id": c.meeting_id, "text": TRANSCRIPT, "summary_language": "en"}).json()["process_id"]
    assert c.post(f"/summaries/{c.meeting_id}/cancel", json={"process_id": "other"}).json()["cancelled"] is False
    assert c.post(f"/summaries/{c.meeting_id}/cancel", json={"process_id": process_id}).json()["cancelled"] is True
    assert c.get(f"/summaries/{c.meeting_id}").json()["status"] == "cancelled"


def test_templates_and_saved_summary(app_client, llm):
    c = app_client
    ids = {t["id"] for t in c.get("/templates").json()}
    assert {"standard_meeting", "daily_standup"} <= ids
    assert get_template("standard_meeting")["sections"][0]["title"] == "Summary"
    with pytest.raises(ValueError):
        get_template("../x")
    assert c.put(f"/meetings/{c.meeting_id}/summary", json={"summary": {"markdown": "x"}}).status_code == 404  # no summary yet
    configure(c, llm)
    run(c, summary_language="en")
    assert c.put(f"/meetings/{c.meeting_id}/summary", json={"summary": {"markdown": " "}}).status_code == 400
    assert c.put(f"/meetings/{c.meeting_id}/summary", json={"summary": {"markdown": "Edited"}}).status_code == 200
    assert c.get(f"/summaries/{c.meeting_id}").json()["data"] == {"markdown": "Edited"}


def test_summary_language_in_meeting_metadata(app_client, tmp_path):
    c = app_client
    assert c.get(f"/meetings/{c.meeting_id}/summary-language").json() == {"language": None, "storage": "local_fallback"}
    folder = tmp_path / "rec"
    folder.mkdir()
    (folder / "metadata.json").write_text(json.dumps({"meeting_id": c.meeting_id}))
    sqlite3.connect(c.db_path, autocommit=True).execute("UPDATE meetings SET folder_path = ?", (str(folder),))
    assert c.put(f"/meetings/{c.meeting_id}/summary-language", json={"summary_language": "pt-BR"}).json() == {"language": "pt", "storage": "metadata"}
    assert c.put(f"/meetings/{c.meeting_id}/summary-language", json={"summary_language": "xx"}).status_code == 400
    assert json.loads((folder / "metadata.json").read_text()) == {"meeting_id": c.meeting_id, "summary_language": "pt"}
    assert c.put(f"/meetings/{c.meeting_id}/detected-summary-language", json={"detected_summary_language": "uk"}).json()["language"] == "uk"
    assert c.post("/summary-language/detect", json={"transcript_texts": ["ok"]}).json() == {"language": None, "reason": "empty"}
