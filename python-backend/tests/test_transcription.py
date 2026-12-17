"""The sidecar routes of Phase 4 against the fake STT gateway: settings, WS /transcribe, import and
re-transcription (ffmpeg must be on the PATH, as on the dev Mac and the CI runner)."""

import json
import shutil
import sqlite3
import struct
import wave

import pytest
from fakes.fake_stt_server import GOOD_KEY, FakeSttServer, seed_library
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from meetily_backend import keychain, stt, stt_settings, transcription_jobs
from meetily_backend.app import create_app
from meetily_backend.db import DB_NAME

TOKEN = "t0ken"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


@pytest.fixture(scope="module")
def server():
    with FakeSttServer() as s:
        yield s


@pytest.fixture(autouse=True)
def reset(server, monkeypatch, tmp_path):
    st = server.state
    st.cold_health = st.cold_batch = st.warming_closes = st.reject_live_429 = 0
    st.drop_after_bytes = st.reconnect_after_bytes = None
    st.batch_calls.clear()
    st.interaction_calls.clear()
    st.sessions.clear()
    st.configures.clear()
    st.forget_sessions, st.library_calls = False, 0
    st.live_queries.clear()
    st.connections = 0
    seed_library(st)
    monkeypatch.setattr(stt, "RETRY_DELAYS", (0.05, 0.05, 0.05))
    monkeypatch.setattr(transcription_jobs, "recordings_dir", lambda: tmp_path / "recordings")


@pytest.fixture
def client(tmp_path):
    (tmp_path / DB_NAME).touch()
    with TestClient(create_app(TOKEN, tmp_path), headers=AUTH) as c:
        yield c


def configure(c, server, key=GOOD_KEY, language="auto"):
    r = c.put("/settings/stt", json={"baseUrl": server.url, "apiKey": key, "language": language})
    assert r.status_code == 200, r.text


def f32_seconds(seconds: float) -> bytes:
    return struct.pack(f"<{int(16000 * seconds)}f", *([0.1] * int(16000 * seconds)))


def tone_wav(path, seconds: float, rate: int = 44100) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x10\x00\x10\x00" * int(rate * seconds))


def job_events(c, job_id):
    with c.stream("GET", f"/transcriptions/{job_id}/events") as r:
        return [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]


# --- settings ----------------------------------------------------------------------------------


def test_stt_settings_keep_the_key_in_the_keychain(client, server, memory_keyring):
    s = client.get("/settings/stt").json()
    assert (s["hasApiKey"], s["language"], s["source"]) == (False, "auto", "settings")
    assert s["baseUrl"] == "https://stt-b.kovalchuk.win"  # the default gateway
    # a stored copy of the earlier default moves to the new default
    assert client.put("/settings/stt", json={"baseUrl": stt_settings.OLD_DEFAULT_BASE_URL}).status_code == 200
    assert client.get("/settings/stt").json()["baseUrl"] == stt_settings.DEFAULT_BASE_URL
    configure(client, server, language="uk")
    assert client.get("/settings/stt").json() == {"baseUrl": server.url, "hasApiKey": True, "language": "uk",
                                                  "diarize": False, "source": "settings"}
    assert memory_keyring.items[(keychain.SERVICE, keychain.STT_ACCOUNT)] == GOOD_KEY
    row = json.loads(_db_value(client, "SELECT sttConfig FROM transcript_settings"))
    assert "apiKey" not in row and GOOD_KEY not in json.dumps(row)
    # apiKey None keeps the key; "" deletes it
    assert client.put("/settings/stt", json={"baseUrl": server.url, "language": "auto"}).status_code == 200
    assert client.get("/settings/stt").json()["hasApiKey"] is True
    assert client.put("/settings/stt", json={"baseUrl": server.url, "apiKey": ""}).status_code == 200
    assert client.get("/settings/stt").json()["hasApiKey"] is False
    assert client.put("/settings/stt", json={"baseUrl": "ftp://x"}).status_code == 400


def _db_value(c, sql):
    import sqlite3

    db = sqlite3.connect(c.app.state.db.path)
    try:
        return db.execute(sql).fetchone()[0]
    finally:
        db.close()


def test_env_overrides_stt_settings(client, server, monkeypatch):
    monkeypatch.setenv("STT_BASE_URL", server.url)
    monkeypatch.setenv("STT_STREAM_API_KEY", GOOD_KEY)
    monkeypatch.setenv("STT_LANGUAGE", "")  # empty counts as not set
    s = client.get("/settings/stt").json()
    assert (s["baseUrl"], s["hasApiKey"], s["language"], s["source"]) == (server.url, True, "auto", "env")


def test_stt_connection_test(client, server):
    assert client.post("/stt/test", json={}).json()["kind"] == "auth"  # no key yet
    r = client.post("/stt/test", json={"baseUrl": server.url, "apiKey": GOOD_KEY}).json()
    assert (r["ok"], r["kind"]) == (True, "ok")
    r = client.post("/stt/test", json={"baseUrl": server.url, "apiKey": "wrong"}).json()
    assert (r["ok"], r["kind"]) == (False, "auth") and "API key" in r["message"]
    server.state.cold_health = 1
    r = client.post("/stt/test", json={"baseUrl": server.url, "apiKey": GOOD_KEY}).json()
    assert (r["ok"], r["kind"]) == (False, "warming")


# --- WS /transcribe ----------------------------------------------------------------------------


def stream_chunks(ws, chunks):
    ws.send_json({"type": "start", "meeting_id": "m1", "language": None, "sample_rate": 16000, "channels": 1,
                  "format": "f32le"})
    for seq, (start, seconds) in enumerate(chunks):
        ws.send_json({"type": "chunk", "seq": seq, "audio_start_time": start, "audio_end_time": start + seconds,
                      "speech_end": True})
        ws.send_bytes(f32_seconds(seconds))
    ws.send_json({"type": "end"})
    messages = []
    while True:
        msg = ws.receive_json()
        messages.append(msg)
        if msg["type"] == "closed":
            return messages


def test_transcribe_maps_stream_time_to_recording_time(client, server):
    configure(client, server)
    with client.websocket_connect("/transcribe", headers=AUTH) as ws:
        messages = stream_chunks(ws, [(12.0, 2.0), (40.5, 1.0)])
    finals = [(m["text"], m["audio_start_time"], m["audio_end_time"], m["sequence_id"], m["speaker"], m["speaker_name"])
              for m in messages if m["type"] == "segment" and not m["is_partial"]]
    # /v1/listen/speakers: each final has 2 voices, so it becomes 2 lines; the library voice gets its name once matched
    assert finals == [("final", 12.0, 13.0, 0, "Speaker 1", None), ("1", 13.0, 14.0, 1, "Speaker 2", None),
                      ("final", 40.5, 41.0, 2, "Speaker 1", None), ("2", 41.0, 41.5, 3, "Speaker 2", "Anna")]
    partials = [m for m in messages if m["type"] == "segment" and m["is_partial"]]
    assert partials and partials[0]["sequence_id"] == 0  # a partial shares the id of the final that replaces it
    assert messages[-1] == {"type": "closed", "segments": 4}
    assert server.state.configures == ["fake-embedding"]  # the speaker library went to the service once


def test_transcribe_keeps_speaker_labels_after_a_reconnect(client, server):
    configure(client, server)
    server.state.reconnect_after_bytes = 32000  # Reconnect after 1 s of audio on each connection
    with client.websocket_connect("/transcribe", headers=AUTH) as ws:
        messages = stream_chunks(ws, [(0.0, 1.0), (10.0, 1.0)])
    labels = [m["speaker"] for m in messages if m["type"] == "segment" and not m["is_partial"]]
    assert labels == ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]  # session resumed: same numbers
    queries = server.state.live_queries
    assert len(queries) >= 2 and "session" not in queries[0] and queries[1]["session"] == "session-1"
    assert server.state.configures == ["fake-embedding"]  # a resumed session keeps its library: no 2nd Configure


def test_transcribe_gives_new_labels_when_the_session_is_lost(client, server):
    configure(client, server)
    server.state.reconnect_after_bytes = 32000
    server.state.forget_sessions = True  # as after a model restart: the numbers start again
    with client.websocket_connect("/transcribe", headers=AUTH) as ws:
        messages = stream_chunks(ws, [(0.0, 1.0), (10.0, 1.0)])
    labels = [m["speaker"] for m in messages if m["type"] == "segment" and not m["is_partial"]]
    assert labels == ["Speaker 1", "Speaker 2", "Speaker 3", "Speaker 4"]  # never 2 people under 1 label
    assert server.state.library_calls == 1  # fetched once, sent again to the new session
    assert server.state.configures == ["fake-embedding", "fake-embedding"]


def test_transcribe_without_a_library_keeps_numbers(client, server, monkeypatch):
    configure(client, server)

    async def no_library(cfg, timeout=0):
        raise stt.SttError("transient")
    monkeypatch.setattr(stt, "speaker_library", no_library)
    with client.websocket_connect("/transcribe", headers=AUTH) as ws:
        messages = stream_chunks(ws, [(0.0, 1.0), (10.0, 1.0)])
    finals = [(m["speaker"], m["speaker_name"]) for m in messages if m["type"] == "segment" and not m["is_partial"]]
    assert finals == [("Speaker 1", None), ("Speaker 2", None)] * 2
    assert not [m for m in messages if m["type"] == "error"]  # names are optional: no error for the user


def test_transcribe_with_a_wrong_key_reports_and_still_closes(client, server):
    configure(client, server, key="wrong")
    with client.websocket_connect("/transcribe", headers=AUTH) as ws:
        messages = stream_chunks(ws, [(0.0, 1.0), (5.0, 1.0)])
    assert [m["kind"] for m in messages if m["type"] == "error"] == ["auth"]
    assert messages[-1] == {"type": "closed", "segments": 0}


def test_transcribe_without_settings_reports_and_still_closes(client):
    with client.websocket_connect("/transcribe", headers=AUTH) as ws:
        messages = stream_chunks(ws, [(0.0, 1.0)])
    assert messages[0]["type"] == "error" and messages[0]["kind"] == "auth"
    assert messages[-1] == {"type": "closed", "segments": 0}


def test_transcribe_needs_the_token(client):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/transcribe", headers={"Authorization": "Bearer wrong"}) as ws:
            ws.receive_json()
    assert e.value.code == 1008


# --- import and re-transcription ---------------------------------------------------------------


@needs_ffmpeg
def test_import_through_the_batch_api(client, server, tmp_path, monkeypatch):
    monkeypatch.setattr(transcription_jobs, "PART_SECONDS", 15)  # 2 parts for a 25 s file
    configure(client, server, language="en")
    source = tmp_path / "meeting.wav"
    tone_wav(source, 25.0)
    r = client.post("/imports", json={"source_path": str(source), "title": "Budget: Q4"})
    assert r.status_code == 202, r.text
    events = job_events(client, r.json()["job_id"])
    assert events[-1]["type"] == "complete", events[-1]
    assert [e["stage"] for e in events if e["type"] == "progress"][-1] == "complete"
    done = events[-1]
    assert (done["title"], done["segments_count"], round(done["duration_seconds"])) == ("Budget: Q4", 3, 25)
    # part 1 (0-15 s): batch 0 at 0-10, batch 1 at 10-15; part 2 (15-25 s): batch 0 at 15-25
    meeting = client.get(f"/meetings/{done['meeting_id']}").json()
    times = sorted((t["audio_start_time"], t["audio_end_time"], t["text"]) for t in meeting["transcripts"])
    assert [(round(a), round(b), t) for a, b, t in times] == [(0, 10, "batch 0"), (10, 15, "batch 1"), (15, 25, "batch 0")]
    folder = tmp_path / "recordings"
    [meeting_folder] = list(folder.iterdir())
    assert meeting_folder.name.startswith("Budget_ Q4_")
    assert (meeting_folder / "audio.wav").exists()
    assert json.loads((meeting_folder / "transcripts.json").read_text())["total_segments"] == 3
    assert json.loads((meeting_folder / "metadata.json").read_text())["source"] == "import"
    assert [c[0] for c in server.state.batch_calls] == ["en", "en"]


@needs_ffmpeg
def test_failed_import_leaves_no_meeting_and_no_folder(client, server, tmp_path):
    configure(client, server, key="wrong")
    source = tmp_path / "meeting.wav"
    tone_wav(source, 3.0)
    r = client.post("/imports", json={"source_path": str(source), "title": "x"})
    events = job_events(client, r.json()["job_id"])
    assert events[-1]["type"] == "error" and events[-1]["kind"] == "auth"
    assert client.get("/meetings").json() == []
    assert list((tmp_path / "recordings").iterdir()) == []


@needs_ffmpeg
def test_second_import_in_the_same_minute_keeps_the_first(client, server, tmp_path):
    configure(client, server)
    source = tmp_path / "call.wav"
    tone_wav(source, 3.0)
    first = client.post("/imports", json={"source_path": str(source), "title": "Call"}).json()["job_id"]
    assert job_events(client, first)[-1]["type"] == "complete"
    configure(client, server, key="wrong")  # the 2nd import fails and removes only its own folder
    second = client.post("/imports", json={"source_path": str(source), "title": "Call"}).json()["job_id"]
    assert job_events(client, second)[-1]["type"] == "error"
    [folder] = list((tmp_path / "recordings").iterdir())
    assert (folder / "audio.wav").exists() and (folder / "transcripts.json").exists()


def test_import_needs_settings_and_a_file(client, server, tmp_path):
    assert client.post("/imports", json={"source_path": str(tmp_path / "none.wav"), "title": "x"}).status_code == 400
    source = tmp_path / "a.wav"
    tone_wav(source, 1.0)
    r = client.post("/imports", json={"source_path": str(source), "title": "x"})
    assert r.status_code == 400 and "API key" in r.json()["detail"]


@needs_ffmpeg
def test_retranscription_replaces_the_transcript(client, server, tmp_path):
    configure(client, server)
    folder = tmp_path / "rec"
    folder.mkdir()
    tone_wav(folder / "audio.wav", 12.0)
    (folder / "metadata.json").write_text(json.dumps({"meeting_id": "x", "detected_summary_language": "en"}))
    client.post("/meetings", json={"meeting_title": "Live", "folder_path": str(folder), "transcripts": []})
    meeting_id = client.get("/meetings").json()[0]["id"]
    r = client.post("/retranscriptions", json={"meeting_id": meeting_id, "language": "auto"})
    assert r.status_code == 202, r.text
    events = job_events(client, meeting_id)
    assert events[-1]["type"] == "complete" and events[-1]["segments_count"] == 2
    assert all(e.get("meeting_id") == meeting_id for e in events if e["type"] == "progress")
    texts = sorted((t["audio_start_time"], t["text"]) for t in client.get(f"/meetings/{meeting_id}").json()["transcripts"])
    assert texts == [(0.0, "batch 0"), (10.0, "batch 1")]
    meta = json.loads((folder / "metadata.json").read_text())
    assert "retranscribed_at" in meta and "detected_summary_language" not in meta


def _completed_summary(tmp_path, meeting_id: str) -> None:
    """A summary finished before now, as summary.py stores it."""
    with sqlite3.connect(tmp_path / DB_NAME) as db:
        t = "2026-01-01T10:00:00+00:00"
        db.execute("INSERT INTO transcript_chunks (meeting_id, transcript_text, model, model_name, created_at)"
                   " VALUES (?, 'x', 'llm', 'm', ?)", (meeting_id, t))
        db.execute("INSERT INTO summary_processes (meeting_id, status, created_at, updated_at, start_time, end_time, result)"
                   " VALUES (?, 'completed', ?, ?, ?, ?, ?)", (meeting_id, t, t, t, t, json.dumps({"markdown": "**Summary**"})))


@needs_ffmpeg
def test_summary_is_outdated_after_a_retranscription(client, server, tmp_path):
    configure(client, server)
    folder = tmp_path / "rec"
    folder.mkdir()
    tone_wav(folder / "audio.wav", 3.0)
    client.post("/meetings", json={"meeting_title": "Live", "folder_path": str(folder),
                                   "transcripts": [{"text": "live", "timestamp": "10:00", "audio_start_time": 0.0}]})
    meeting_id = client.get("/meetings").json()[0]["id"]
    _completed_summary(tmp_path, meeting_id)
    summary = client.get(f"/summaries/{meeting_id}").json()
    assert summary["status"] == "completed" and summary["outdated"] is False  # live rows: clock time, no hint
    client.post("/retranscriptions", json={"meeting_id": meeting_id})
    assert job_events(client, meeting_id)[-1]["type"] == "complete"
    assert client.get(f"/summaries/{meeting_id}").json()["outdated"] is True
    with sqlite3.connect(tmp_path / DB_NAME) as db:  # a summary generated after it: up to date again
        db.execute("UPDATE summary_processes SET end_time = ? WHERE meeting_id = ?", ("2999-01-01T00:00:00+00:00", meeting_id))
    assert client.get(f"/summaries/{meeting_id}").json()["outdated"] is False


@needs_ffmpeg
def test_failed_retranscription_keeps_the_old_transcript(client, server, tmp_path):
    configure(client, server, key="wrong")
    folder = tmp_path / "rec"
    folder.mkdir()
    tone_wav(folder / "audio.wav", 3.0)
    client.post("/meetings", json={"meeting_title": "Live", "folder_path": str(folder),
                                   "transcripts": [{"text": "old", "timestamp": "10:00"}]})
    meeting_id = client.get("/meetings").json()[0]["id"]
    client.post("/retranscriptions", json={"meeting_id": meeting_id})
    assert job_events(client, meeting_id)[-1]["type"] == "error"
    assert [t["text"] for t in client.get(f"/meetings/{meeting_id}").json()["transcripts"]] == ["old"]


def test_merge_library_keys_a_carry_entry_without_id_by_its_label():
    from meetily_backend.transcription_jobs import merge_library
    carry = {"embedding_model": "m", "known_speakers": [{"label": "spk_1"}, {"id": "a"}]}
    library = [{"id": "a"}, {"id": "b"}]
    merged = merge_library(carry, library)
    assert merged["known_speakers"] == [{"label": "spk_1"}, {"id": "a"}, {"id": "b"}] and merged["embedding_model"] == "m"
    assert merge_library(merged, library) == merged


def test_merge_library_ignores_entries_without_id_or_label():
    from meetily_backend.transcription_jobs import merge_library
    # a carry entry with neither id nor label must not block a library voice; a library entry without id is never added
    carry = {"embedding_model": "m", "known_speakers": [{"samples": []}, {"id": None, "label": "spk_2"}]}
    library = [{"samples": []}, {"id": "a"}]
    merged = merge_library(carry, library)
    assert merged["known_speakers"] == [{"samples": []}, {"id": None, "label": "spk_2"}, {"id": "a"}]
    assert merge_library(merged, library) == merged
    # without an id-less carry entry, an id-less library entry is still never added
    plain = {"embedding_model": "m", "known_speakers": [{"label": "spk_1"}]}
    assert merge_library(plain, library)["known_speakers"] == [{"label": "spk_1"}, {"id": "a"}]
