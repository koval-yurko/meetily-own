# ruff: noqa: F811 (the tests take the fixtures imported from test_transcription as arguments)
"""The fake STT gateway's speaker library, tested directly (the sidecar tests build on it)."""

import asyncio
import base64

import httpx
import pytest
from fakes.fake_stt_server import GOOD_KEY, LIBRARY_ID, wav_bytes
from fastapi import HTTPException
from test_speakers import configure
from test_transcription import client, reset, server  # noqa: F401 (fixtures)

from meetily_backend import speaker_library
from meetily_backend.stt import MESSAGES, SttConfig, SttError

KEY = {"x-api-key": GOOD_KEY}


def test_fake_library_create_sample_and_list(server):
    c = httpx.Client(base_url=server.url, headers=KEY)
    petro = c.post("/v1beta/speakers", json={"name": "Petro"})
    assert petro.status_code == 201
    wav = wav_bytes(4)
    r = c.post(f"/v1beta/speakers/{petro.json()['id']}/samples", content=wav, headers={"content-type": "audio/wav"})
    assert r.status_code == 201
    sample = r.json()["sample"]
    listed = {x["name"]: x for x in c.get("/v1beta/speakers").json()["speakers"]}
    assert listed["Petro"]["samples"][0]["seconds"] == 4
    assert listed["Anna"]["id"] == LIBRARY_ID
    audio = c.get(f"/v1beta/speakers/{petro.json()['id']}/samples/{sample['id']}/audio")
    assert audio.content == wav and audio.headers["content-type"] == "audio/wav"


def test_fake_library_refuses_bearer(server):
    r = httpx.get(f"{server.url}/v1beta/speakers", headers={"Authorization": f"Bearer {GOOD_KEY}"})
    assert r.status_code == 401


def test_fake_interactions_label_library_speakers(server):
    known = httpx.post(f"{server.url}/v1beta/speakers/known", headers=KEY).json()["known_speakers"]
    body = {"generation_config": {"transcription_config": {"known_speakers": known}},
            "input": [{"data": base64.b64encode(wav_bytes(20)).decode()}]}
    r = httpx.post(f"{server.url}/v1beta/interactions", json=body, headers={"Authorization": f"Bearer {GOOD_KEY}"})
    words = r.json()["steps"][0]["content"][0]["annotations"]
    assert {w["speaker"] for w in words} == {f"known:{LIBRARY_ID}", "spk_1"}
    assert server.state.interaction_calls[-1][2] == [f"known:{LIBRARY_ID}"]


def test_library_list_rename_delete(client, server):
    configure(client, server)
    [anna] = client.get("/speaker-library").json()["speakers"]
    assert anna["name"] == "Anna" and len(anna["samples"]) == 1
    assert client.put(f"/speaker-library/{LIBRARY_ID}", json={"name": " Anna K "}).json() == {"ok": True}
    assert client.get("/speaker-library").json()["speakers"][0]["name"] == "Anna K"
    assert client.delete(f"/speaker-library/{LIBRARY_ID}/samples/s1").status_code == 200
    assert client.get("/speaker-library").json()["speakers"][0]["samples"] == []
    assert client.delete(f"/speaker-library/{LIBRARY_ID}").status_code == 200
    assert client.get("/speaker-library").json()["speakers"] == []


def test_sample_audio_is_the_uploaded_wav(client, server):
    configure(client, server)
    r = client.get(f"/speaker-library/{LIBRARY_ID}/samples/s1/audio")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content == server.state.sample_audio["s1"]


def test_rename_validates_the_name(client, server):
    configure(client, server)
    for bad in ("", "   ", "x" * 41):
        assert client.put(f"/speaker-library/{LIBRARY_ID}", json={"name": bad}).status_code == 400
    assert server.state.library[LIBRARY_ID]["name"] == "Anna"


def test_library_route_answers_only_id_name_and_samples(client, server):
    configure(client, server)
    server.state.library[LIBRARY_ID]["embedding"] = "secret"
    server.state.library[LIBRARY_ID]["samples"][0]["embedding"] = "secret"
    assert client.get("/speaker-library").json() == {"speakers": [{"id": LIBRARY_ID, "name": "Anna", "samples": [
        {"id": "s1", "seconds": 1.0, "created": "2026-01-01T00:00:00Z"}]}]}


def test_library_errors_are_readable(client, server):
    configure(client, server)
    client.put("/settings/stt", json={"baseUrl": server.url, "apiKey": "wrong", "language": "en", "diarize": False})
    r = client.get("/speaker-library")
    assert r.status_code == 502 and r.json()["detail"] == MESSAGES["auth"]
    configure(client, server)
    server.state.library_down = True
    assert client.get("/speaker-library").status_code == 502


def test_ids_are_quoted_in_the_gateway_path(server):
    cfg = SttConfig(base_url=server.url, api_key=GOOD_KEY)
    with pytest.raises(SttError):
        asyncio.run(speaker_library.delete_speaker(cfg, "a/b"))
    assert server.state.library_paths[-1].endswith("/v1beta/speakers/a%2Fb")
    assert LIBRARY_ID in server.state.library


@pytest.mark.parametrize("bad", [".", "..", ""])
def test_dot_and_empty_ids_never_reach_the_gateway(client, server, bad):
    cfg = SttConfig(base_url=server.url, api_key=GOOD_KEY)
    for call in (lambda: speaker_library.delete_speaker(cfg, bad), lambda: speaker_library.delete_sample(cfg, LIBRARY_ID, bad)):
        with pytest.raises(HTTPException) as e:
            asyncio.run(call())
        assert e.value.status_code == 400 and e.value.detail == "Unknown speaker or sample id."
    assert server.state.library_paths == [] and LIBRARY_ID in server.state.library
