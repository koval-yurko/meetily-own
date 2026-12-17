"""The fake STT gateway's speaker library, tested directly (the sidecar tests build on it)."""

import base64

import httpx
from fakes.fake_stt_server import GOOD_KEY, LIBRARY_ID, wav_bytes
from test_transcription import reset, server  # noqa: F401 (fixtures)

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
