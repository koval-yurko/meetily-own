"""Speaker labels ("Me" from mic_activity.json, "Speaker N" from diarization, "Others") and speaker names."""
# ruff: noqa: F811 (the tests take the fixtures imported from test_transcription as arguments)

import json

import pytest
from fakes.fake_stt_server import GOOD_KEY, LIBRARY_ID
from test_transcription import client, job_events, needs_ffmpeg, reset, server, tone_wav  # noqa: F401 (fixtures)

from meetily_backend import speakers, transcription_jobs
from meetily_backend.stt import words_to_segments


def configure(c, server, diarize=False):
    r = c.put("/settings/stt", json={"baseUrl": server.url, "apiKey": GOOD_KEY, "language": "en", "diarize": diarize})
    assert r.status_code == 200, r.text


def recording(tmp_path, intervals=None, seconds=None):
    folder = tmp_path / "rec"
    folder.mkdir()
    if intervals is not None:
        (folder / "mic_activity.json").write_text(json.dumps({"frame_ms": 20, "intervals": intervals}))
    if seconds:
        tone_wav(folder / "audio.wav", seconds)
    return folder


def live_meeting(c, folder, times):
    segments = [{"text": f"t{i}", "timestamp": "10:00", "audio_start_time": a, "audio_end_time": b}
                for i, (a, b) in enumerate(times)]
    c.post("/meetings", json={"meeting_title": "Live", "folder_path": str(folder) if folder else None, "transcripts": segments})
    return c.get("/meetings").json()[0]["id"]


def transcript(c, meeting_id):
    rows = c.get(f"/meetings/{meeting_id}/transcripts", params={"limit": 100}).json()["transcripts"]
    return [(r["text"], r.get("speaker"), r.get("speaker_name")) for r in rows]


# --- labels ------------------------------------------------------------------------------------

@pytest.mark.parametrize(("start", "end", "diarized", "intervals", "expected"), [
    (0.0, 4.0, None, [(1.0, 3.0)], "Me"),  # half of the segment: own voice
    (0.0, 4.0, "Speaker 1", [(1.0, 2.9)], "Speaker 1"),  # less than half: the diarization label
    (0.0, 4.0, None, [(0.0, 1.0), (3.0, 3.5)], "Others"),
    (0.0, 4.0, None, [], "Others"),  # the microphone was silent the whole time
    (2.0, 2.0, None, [(1.0, 3.0)], "Me"),  # a segment without length: its time is in an interval
    (0.0, 4.0, "Speaker 2", None, "Speaker 2"),  # no microphone data (import)
    (0.0, 4.0, None, None, None),
    (None, None, None, [(0.0, 9.0)], "Others"),  # no audio times: no own-voice match
])
def test_label(start, end, diarized, intervals, expected):
    assert speakers.label(start, end, diarized, intervals) == expected


def test_load_mic_intervals(tmp_path):
    assert speakers.load_mic_intervals(None) is None
    assert speakers.load_mic_intervals(tmp_path) is None
    (tmp_path / "mic_activity.json").write_text("{not json")
    assert speakers.load_mic_intervals(tmp_path) is None
    (tmp_path / "mic_activity.json").write_text(json.dumps({"intervals": [[0.5, 1.25]]}))
    assert speakers.load_mic_intervals(tmp_path) == [(0.5, 1.25)]


# --- live recordings ---------------------------------------------------------------------------

def test_live_meeting_gets_me_and_others(client, tmp_path):
    folder = recording(tmp_path, [[0.0, 5.0]])
    meeting_id = live_meeting(client, folder, [(0.0, 4.0), (6.0, 10.0)])
    assert transcript(client, meeting_id) == [("t0", "Me", "Me"), ("t1", "Others", "Others")]


def test_live_meeting_without_mic_data_has_no_labels(client):
    meeting_id = live_meeting(client, None, [(0.0, 4.0)])
    assert transcript(client, meeting_id) == [("t0", None, None)]
    assert client.get(f"/meetings/{meeting_id}/speakers").json() == {"has_audio": False, "speakers": []}


def test_names_show_in_transcript_and_export(client, tmp_path):
    folder = recording(tmp_path, [[0.0, 5.0]])
    meeting_id = live_meeting(client, folder, [(0.0, 4.0), (6.0, 10.0), (11.0, 20.0)])
    r = client.put(f"/meetings/{meeting_id}/speakers", json={"names": {"Me": " Yurii ", "Others": "Team"}})
    assert r.status_code == 200, r.text
    assert [(s["label"], s["name"], s["segments"]) for s in r.json()["speakers"]] == [("Me", "Yurii", 1), ("Others", "Team", 2)]
    assert transcript(client, meeting_id)[0] == ("t0", "Me", "Yurii")
    assert [t["speaker_name"] for t in client.get(f"/meetings/{meeting_id}").json()["transcripts"]] == ["Yurii", "Team", "Team"]
    export = client.get(f"/meetings/{meeting_id}/export").text
    assert "[00:00] Yurii: t0" in export and "[00:06] Team: t1" in export
    # an empty name, or the label itself, removes the name (the Undo of the dialog sends the old names)
    r = client.put(f"/meetings/{meeting_id}/speakers", json={"names": {"Me": "", "Others": "Others"}})
    assert [s["name"] for s in r.json()["speakers"]] == ["Me", "Others"]


def test_unknown_speaker_and_meeting_are_refused(client, tmp_path):
    meeting_id = live_meeting(client, recording(tmp_path, []), [(0.0, 4.0)])
    assert client.put(f"/meetings/{meeting_id}/speakers", json={"names": {"Speaker 9": "x"}}).status_code == 400
    assert client.put("/meetings/none/speakers", json={"names": {}}).status_code == 404
    assert client.get("/meetings/none/speakers").status_code == 404


def test_speakers_list_their_chunks(client, tmp_path):
    folder = recording(tmp_path, [[0.0, 20.0]])
    meeting_id = live_meeting(client, folder, [(0.0, 4.0), (6.0, 10.0)])
    [row] = client.get(f"/meetings/{meeting_id}/speakers").json()["speakers"]
    assert row == {"label": "Me", "name": "Me", "segments": 2,
                   "chunks": [{"start": 0.0, "end": 4.0, "text": "t0"}, {"start": 6.0, "end": 10.0, "text": "t1"}]}


def test_live_speakers_and_library_names_are_saved(client, tmp_path):
    folder = recording(tmp_path, [[0.0, 4.5]])  # the microphone is active for the first line only
    segments = [
        {"text": "hi", "timestamp": "10:00", "audio_start_time": 0.0, "audio_end_time": 4.0, "speaker": "Speaker 1"},
        {"text": "hello", "timestamp": "10:00", "audio_start_time": 5.0, "audio_end_time": 8.0, "speaker": "Speaker 2"},
        {"text": "so", "timestamp": "10:00", "audio_start_time": 9.0, "audio_end_time": 12.0, "speaker": "Speaker 2",
         "speaker_name": "Anna"},  # matched to the library later: the name holds for the earlier line too
        {"text": "yes", "timestamp": "10:00", "audio_start_time": 13.0, "audio_end_time": 14.0, "speaker": "Speaker 3"},
    ]
    client.post("/meetings", json={"meeting_title": "Live", "folder_path": str(folder), "transcripts": segments})
    meeting_id = client.get("/meetings").json()[0]["id"]
    assert transcript(client, meeting_id) == [("hi", "Me", "Me"), ("hello", "Speaker 2", "Anna"),
                                              ("so", "Speaker 2", "Anna"), ("yes", "Speaker 3", "Speaker 3")]
    names = {s["label"]: s["name"] for s in client.get(f"/meetings/{meeting_id}/speakers").json()["speakers"]}
    assert names == {"Me": "Me", "Speaker 2": "Anna", "Speaker 3": "Speaker 3"}


def test_live_save_without_speakers_still_works(client, tmp_path):
    folder = recording(tmp_path, [[0.0, 4.5]])
    live_meeting(client, folder, [(0.0, 4.0), (5.0, 8.0)])  # old clients send no speaker
    meeting_id = client.get("/meetings").json()[0]["id"]
    assert [r[1] for r in transcript(client, meeting_id)] == ["Me", "Others"]


# --- batch -------------------------------------------------------------------------------------

@needs_ffmpeg
def test_import_up_to_2_hours_is_1_compressed_request(client, server, tmp_path):
    server.state.library = {}
    configure(client, server, diarize=True)
    source = tmp_path / "meeting.wav"
    tone_wav(source, 25.0)
    job = client.post("/imports", json={"source_path": str(source), "title": "Call"}).json()["job_id"]
    done = job_events(client, job)[-1]
    assert done["type"] == "complete", done
    [(_, diarize, seconds)] = server.state.batch_calls  # 1 request for the whole file: 1 diarization
    assert diarize == "true" and round(seconds) == 25
    assert server.state.interaction_calls == []
    assert transcript(client, done["meeting_id"]) == [
        ("batch 0", "Speaker 1", "Speaker 1"), ("batch 1", "Speaker 2", "Speaker 2"), ("batch 2", "Speaker 1", "Speaker 1")]


@needs_ffmpeg
def test_import_over_2_hours_keeps_the_speakers_across_chunks(client, server, tmp_path, monkeypatch):
    server.state.library = {}
    monkeypatch.setattr(transcription_jobs, "PART_SECONDS", 15)  # 2 chunks for a 25 s file
    configure(client, server, diarize=True)
    source = tmp_path / "meeting.wav"
    tone_wav(source, 25.0)
    job = client.post("/imports", json={"source_path": str(source), "title": "Call"}).json()["job_id"]
    done = job_events(client, job)[-1]
    assert done["type"] == "complete", done
    assert server.state.batch_calls == []
    first, second = server.state.interaction_calls
    assert first[:4] == (["en"], True, [], None)
    assert second[:4] == (["en"], True, ["spk_1", "spk_2"], "fake-embedding")  # the speakers of chunk 1 go back
    # chunk 2 (15-25 s) starts with the voice of 10-15 s: it keeps its number
    assert transcript(client, done["meeting_id"]) == [
        ("batch 0", "Speaker 1", "Speaker 1"), ("batch 1", "Speaker 2", "Speaker 2"), ("batch 0", "Speaker 2", "Speaker 2")]


@needs_ffmpeg
def test_chunks_without_speakers_use_the_openai_route(client, server, tmp_path, monkeypatch):
    monkeypatch.setattr(transcription_jobs, "PART_SECONDS", 15)
    configure(client, server, diarize=False)
    source = tmp_path / "meeting.wav"
    tone_wav(source, 25.0)
    job = client.post("/imports", json={"source_path": str(source), "title": "Call"}).json()["job_id"]
    assert job_events(client, job)[-1]["type"] == "complete"
    assert [c[1] for c in server.state.batch_calls] == ["false", "false"] and server.state.interaction_calls == []


def test_words_become_lines_at_a_speaker_change_a_pause_or_30_s():
    words = [("Hello", 0.0, 0.5, "spk_1"), ("there", 0.6, 1.0, "spk_1"),  # 1 line
             ("Hi", 1.1, 1.4, "spk_2"),  # speaker change
             ("again", 2.5, 3.0, "spk_2"),  # pause of 1.1 s
             ("", 3.1, 3.2, "spk_2")]  # empty words are dropped
    words += [(f"w{i}", 4.0 + i, 4.5 + i, "spk_1") for i in range(40)]  # 4-43.5 s: a new line before 30 s
    lines = words_to_segments(words)
    assert [(x.text, x.start_s, x.end_s, x.speaker) for x in lines[:3]] == [
        ("Hello there", 0.0, 1.0, "spk_1"), ("Hi", 1.1, 1.4, "spk_2"), ("again", 2.5, 3.0, "spk_2")]
    assert [(x.text.split()[0], x.start_s, x.end_s) for x in lines[3:]] == [("w0", 4.0, 33.5), ("w30", 34.0, 43.5)]


@needs_ffmpeg
def test_retranscription_labels_own_voice_and_keeps_only_me_names(client, server, tmp_path):
    server.state.library = {}
    configure(client, server, diarize=True)
    folder = recording(tmp_path, [[0.0, 9.0]], seconds=12.0)
    meeting_id = live_meeting(client, folder, [(0.0, 4.0), (6.0, 10.0)])
    client.put(f"/meetings/{meeting_id}/speakers", json={"names": {"Me": "Yurii"}})
    client.post("/retranscriptions", json={"meeting_id": meeting_id})
    assert job_events(client, meeting_id)[-1]["type"] == "complete"
    assert transcript(client, meeting_id) == [("batch 0", "Me", "Yurii"), ("batch 1", "Speaker 2", "Speaker 2")]
    client.put(f"/meetings/{meeting_id}/speakers", json={"names": {"Me": "Yurii", "Speaker 2": "Anna"}})
    client.post("/retranscriptions", json={"meeting_id": meeting_id})
    assert job_events(client, meeting_id)[-1]["type"] == "complete"
    assert [s["name"] for s in client.get(f"/meetings/{meeting_id}/speakers").json()["speakers"]] == ["Yurii", "Speaker 2"]


@needs_ffmpeg
def test_clip_is_at_most_30_s(client, tmp_path):
    folder = recording(tmp_path, [[0.0, 5.0]], seconds=40.0)
    meeting_id = live_meeting(client, folder, [(0.0, 4.0)])
    assert client.get(f"/meetings/{meeting_id}/speakers").json()["has_audio"] is True
    r = client.get(f"/meetings/{meeting_id}/speakers/clip", params={"start": 1.0, "end": 39.0})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF"
    assert len(r.content) <= 44 + 16000 * 2 * 30 + 1024
    assert client.get(f"/meetings/{meeting_id}/speakers/clip", params={"start": 3.0, "end": 2.0}).status_code == 400


def test_clip_without_audio_is_404(client, tmp_path):
    meeting_id = live_meeting(client, recording(tmp_path, []), [(0.0, 4.0)])
    assert client.get(f"/meetings/{meeting_id}/speakers/clip", params={"start": 0, "end": 1}).status_code == 404


# --- save to library ---------------------------------------------------------------------------

def diarized_meeting(c, tmp_path, seconds=12.0, lines=((0.0, 4.0, "Speaker 1"), (6.0, 10.0, "Speaker 2"))):
    folder = recording(tmp_path, seconds=seconds)
    segments = [{"text": f"t{i}", "timestamp": "10:00", "audio_start_time": a, "audio_end_time": b, "speaker": who}
                for i, (a, b, who) in enumerate(lines)]
    c.post("/meetings", json={"meeting_title": "Live", "folder_path": str(folder), "transcripts": segments})
    return c.get("/meetings").json()[0]["id"]


def save(c, meeting_id, name="Petro", labels=("Speaker 2",), start=6.0, end=10.0):
    return c.post(f"/meetings/{meeting_id}/speakers/library",
                  json={"labels": list(labels), "start": start, "end": end, "name": name})


def library_names(server):
    return {sp["name"]: sp for sp in server.state.library.values()}


def speaker_names(c, meeting_id):
    return {s["label"]: s["name"] for s in c.get(f"/meetings/{meeting_id}/speakers").json()["speakers"]}


@needs_ffmpeg
def test_save_to_library_makes_a_new_speaker(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path)
    r = save(client, meeting_id)
    assert r.status_code == 200, r.text
    petro = library_names(server)["Petro"]
    assert r.json() == {"speaker_id": petro["id"], "sample_id": petro["samples"][0]["id"], "name": "Petro"}
    assert len(petro["samples"]) == 1 and abs(petro["samples"][0]["seconds"] - 4.0) < 0.2
    assert speaker_names(client, meeting_id) == {"Speaker 1": "Speaker 1", "Speaker 2": "Petro"}


@needs_ffmpeg
def test_save_to_library_matches_the_name_without_case_and_spaces(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path)
    r = save(client, meeting_id, name=" anna ")
    assert r.status_code == 200 and r.json()["name"] == "Anna"
    assert len(server.state.library) == 1 and len(server.state.library[LIBRARY_ID]["samples"]) == 2
    assert speaker_names(client, meeting_id)["Speaker 2"] == "Anna"


@needs_ffmpeg
def test_save_to_library_keeps_the_first_30_s(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path, seconds=45.0, lines=((0.0, 40.0, "Speaker 1"),))
    assert save(client, meeting_id, labels=("Speaker 1",), start=0.0, end=40.0).status_code == 200
    assert library_names(server)["Petro"]["samples"][0]["seconds"] == 30


@needs_ffmpeg
def test_save_to_library_refuses_a_chunk_outside_the_labels(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path)
    assert save(client, meeting_id, start=0.0, end=4.0).status_code == 400  # a line of another label
    assert save(client, meeting_id, labels=("Speaker 9",)).status_code == 400
    assert save(client, meeting_id, start=6.0, end=6.5).status_code == 400  # shorter than 1 s
    assert save(client, meeting_id, name="  ").status_code == 400
    assert list(library_names(server)) == ["Anna"] and len(server.state.library[LIBRARY_ID]["samples"]) == 1


def test_save_to_library_refuses_without_audio(client, server, tmp_path):
    configure(client, server)
    meeting_id = live_meeting(client, recording(tmp_path, [[0.0, 20.0]]), [(0.0, 4.0)])
    r = save(client, meeting_id, labels=("Me",), start=0.0, end=4.0)
    assert r.status_code == 404 and r.json()["detail"] == "This meeting has no audio file"


@needs_ffmpeg
def test_save_to_library_reports_the_10_sample_limit(client, server, tmp_path):
    configure(client, server)
    server.state.library[LIBRARY_ID]["samples"] = [
        {"id": f"s{i}", "speaker_id": LIBRARY_ID, "seconds": 1.0, "created": "2026-01-01"} for i in range(10)]
    meeting_id = diarized_meeting(client, tmp_path)
    r = save(client, meeting_id, name="Anna")
    assert r.status_code == 400 and "Anna" in r.json()["detail"] and "Settings → Speakers" in r.json()["detail"]
    assert len(server.state.library[LIBRARY_ID]["samples"]) == 10


@needs_ffmpeg
def test_save_to_library_with_the_library_down(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path)
    server.state.library_down = True
    assert save(client, meeting_id).status_code == 502
    assert speaker_names(client, meeting_id) == {"Speaker 1": "Speaker 1", "Speaker 2": "Speaker 2"}


@needs_ffmpeg
def test_failed_sample_removes_the_new_speaker_but_not_a_matched_one(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path)
    server.state.reject_samples = True
    assert save(client, meeting_id).status_code == 400
    assert list(library_names(server)) == ["Anna"]  # no empty "Petro"
    assert save(client, meeting_id, name="anna").status_code == 400
    assert list(library_names(server)) == ["Anna"]  # the matched speaker stays


def run_import(client, server, tmp_path, diarize=True, seconds=25.0):
    configure(client, server, diarize=diarize)
    source = tmp_path / "meeting.wav"
    tone_wav(source, seconds)
    job = client.post("/imports", json={"source_path": str(source), "title": "Call"}).json()["job_id"]
    done = job_events(client, job)[-1]
    assert done["type"] == "complete", done
    return done["meeting_id"]


@needs_ffmpeg
def test_import_gives_library_names(client, server, tmp_path):
    meeting_id = run_import(client, server, tmp_path)
    assert server.state.batch_calls == []
    [call] = server.state.interaction_calls
    assert call[2] == [f"known:{LIBRARY_ID}"]
    assert transcript(client, meeting_id) == [
        ("batch 0", "Speaker 1", "Anna"), ("batch 1", "Speaker 2", "Speaker 2"), ("batch 2", "Speaker 1", "Anna")]
    assert speaker_names(client, meeting_id) == {"Speaker 1": "Anna", "Speaker 2": "Speaker 2"}


@needs_ffmpeg
def test_import_with_an_empty_library_uses_the_openai_route(client, server, tmp_path):
    server.state.library = {}
    run_import(client, server, tmp_path)
    assert len(server.state.batch_calls) == 1 and server.state.interaction_calls == []


@needs_ffmpeg
def test_import_without_a_reachable_library_keeps_numbers(client, server, tmp_path):
    server.state.library_down = True
    meeting_id = run_import(client, server, tmp_path)
    assert [(r[1], r[2]) for r in transcript(client, meeting_id)] == [
        ("Speaker 1", "Speaker 1"), ("Speaker 2", "Speaker 2"), ("Speaker 1", "Speaker 1")]
    assert speaker_names(client, meeting_id) == {"Speaker 1": "Speaker 1", "Speaker 2": "Speaker 2"}


@needs_ffmpeg
def test_import_without_speakers_does_not_read_the_library(client, server, tmp_path):
    run_import(client, server, tmp_path, diarize=False)
    assert server.state.library_calls == 0


@needs_ffmpeg
def test_retranscription_gets_library_names_and_keeps_me(client, server, tmp_path):
    configure(client, server, diarize=True)
    folder = recording(tmp_path, [[10.0, 12.0]], seconds=12.0)  # voice b is the own voice, voice a is Anna
    meeting_id = live_meeting(client, folder, [(0.0, 4.0), (10.0, 12.0)])
    client.put(f"/meetings/{meeting_id}/speakers", json={"names": {"Me": "Yurii"}})
    client.post("/retranscriptions", json={"meeting_id": meeting_id})
    assert job_events(client, meeting_id)[-1]["type"] == "complete"
    assert speaker_names(client, meeting_id) == {"Me": "Yurii", "Speaker 1": "Anna"}


@needs_ffmpeg
def test_library_path_uses_16k_parts(client, server, tmp_path, monkeypatch):
    rates, real = [], transcription_jobs.split_to_parts

    async def spy(ffmpeg, source, workdir, bitrate=transcription_jobs.OPUS_BITRATE):
        rates.append(bitrate)
        return await real(ffmpeg, source, workdir, bitrate)

    monkeypatch.setattr(transcription_jobs, "split_to_parts", spy)
    run_import(client, server, tmp_path)
    server.state.library = {}
    run_import(client, server, tmp_path)
    assert rates == ["16k", "20k"]


@needs_ffmpeg
def test_import_over_2_hours_with_the_library_keeps_names_in_all_parts(client, server, tmp_path, monkeypatch):
    monkeypatch.setattr(transcription_jobs, "PART_SECONDS", 20)
    meeting_id = run_import(client, server, tmp_path, seconds=35.0)  # part 2 (20-35 s) has voice b, then voice a
    assert server.state.batch_calls == []
    first, second = server.state.interaction_calls
    assert first[2] == [f"known:{LIBRARY_ID}"] and f"known:{LIBRARY_ID}" in second[2]
    rows = transcript(client, meeting_id)
    assert [r[2] for r in rows if r[1] == "Speaker 1"] and {r[2] for r in rows if r[1] == "Speaker 1"} == {"Anna"}
    assert len([r for r in rows if r[2] == "Anna"]) >= 2  # Anna speaks in both parts


@needs_ffmpeg
def test_library_voice_first_heard_after_part_1_is_still_sent(client, server, tmp_path, monkeypatch):
    monkeypatch.setattr(transcription_jobs, "PART_SECONDS", 10)
    server.state.echo_only_heard = True
    server.state.sample_voice["s1"] = "voice-b"  # part 1 has only voice a
    run_import(client, server, tmp_path, seconds=25.0)
    first, second = server.state.interaction_calls[:2]
    assert first[2] == [f"known:{LIBRARY_ID}"] and f"known:{LIBRARY_ID}" in second[2]


@needs_ffmpeg
def test_save_to_library_survives_a_library_speaker_without_name(client, server, tmp_path):
    configure(client, server)
    meeting_id = diarized_meeting(client, tmp_path)
    server.state.library["nameless"] = {"id": "nameless", "created": "2026-01-01T00:00:00Z", "samples": []}
    r = save(client, meeting_id, name="Petro")
    assert r.status_code == 200 and r.json()["name"] == "Petro"
    assert save(client, meeting_id, name=" anna ").json()["name"] == "Anna"


@needs_ffmpeg
def test_import_with_a_malformed_library_keeps_numbers(client, server, tmp_path):
    server.state.library_malformed = True
    meeting_id = run_import(client, server, tmp_path)
    assert {r[2] for r in transcript(client, meeting_id)} == {"Speaker 1", "Speaker 2"}


@needs_ffmpeg
def test_import_goes_on_without_a_library_the_service_refuses(client, server, tmp_path):
    server.state.reject_known = True
    meeting_id = run_import(client, server, tmp_path)
    assert len(server.state.batch_calls) == 1
    assert {r[2] for r in transcript(client, meeting_id)} == {"Speaker 1", "Speaker 2"}
