"""A fake STT-B gateway for tests (model-interfaces.md section 8): GET /health, POST
/v1/audio/transcriptions (verbose_json), POST /v1beta/interactions (word annotations and speaker
vectors) and the /v1/listen WebSocket (Status, partial and final Results, Finalize, CloseStream,
Metadata, Reconnect, close codes). Runs on a real port, so the adapters are tested at the
production boundary.

The text is fixed: each final is "final <n>" (n counts the finals of 1 connection); each batch
file gives 1 segment per started 10 s of audio, "batch <i>" (interactions: the 2 words "batch", "<i>").
Batch audio is WAV or Ogg Opus.
"""

import base64
import io
import json
import socket
import threading
import time
import uuid
import wave

import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

GOOD_KEY = "good-stt-key"
BYTES_PER_SECOND = 32000


def audio_seconds(data: bytes) -> float | None:
    """The length of a WAV or Ogg Opus file; None when it does not decode."""
    if data.startswith(b"OggS") and b"OpusHead" in data:
        pre_skip = int.from_bytes(data[data.index(b"OpusHead") + 10:][:2], "little")
        last = data.rindex(b"OggS")  # the granule position of the last page: 48 kHz samples
        samples = int.from_bytes(data[last + 6:last + 14], "little", signed=True) - pre_skip
        return round(samples / 48000, 1)  # without the few ms of encoder padding at the end
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError):
        return None


VOICES = ("voice-a", "voice-b")
LIBRARY_ID = "11111111-1111-1111-1111-111111111111"  # the seeded library speaker, "Anna" (voice-a)
MAX_SAMPLES, MAX_SAMPLE_BYTES = 10, 961044


def wav_bytes(seconds: float) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * seconds))
    return buf.getvalue()


def seed_library(s) -> None:
    """The library of a fresh gateway: Anna with 1 sample whose voice is voice-a."""
    s.library = {LIBRARY_ID: {"id": LIBRARY_ID, "name": "Anna", "created": "2026-01-01T00:00:00Z", "samples": [
        {"id": "s1", "speaker_id": LIBRARY_ID, "seconds": 1.0, "created": "2026-01-01T00:00:00Z"}]}}
    s.sample_audio = {"s1": wav_bytes(1.0)}
    s.sample_voice = {"s1": "voice-a"}  # sample id -> fake voice vector (default voice-a)
    s.library_down = False
    s.library_malformed = False  # GET /v1beta/speakers answers a body of the wrong shape
    s.reject_known = False  # interactions answer 400 when known_speakers has a speaker without label
    s.echo_only_heard = False  # interactions answer only the speakers heard in the chunk
    s.reject_samples = False  # POST .../samples answers 400
    s.library_paths = []  # raw request paths of the DELETE library calls


def make_app() -> FastAPI:
    app = FastAPI()
    s = app.state
    s.cold_health = 0  # number of /health calls that answer 503 (cold start)
    s.cold_batch = 0  # number of batch calls that answer 503
    s.warming_closes = 0  # number of live connections closed with 1013 after the upgrade
    s.reject_live_429 = 0  # number of live upgrades refused with HTTP 429
    s.drop_after_bytes = None  # close the 1st connection with 1011 after this much audio
    s.reconnect_after_bytes = None  # send Reconnect after this much audio on a connection
    s.connections = 0
    s.batch_calls = []  # (language, diarize, seconds) of each batch call
    s.interaction_calls = []  # (language codes, speaker_vectors, known labels, embedding_model, seconds)
    s.live_queries = []
    s.audio_bytes = 0  # audio received on all live connections
    s.sessions = set()  # session ids of /v1/listen/speakers
    s.forget_sessions = False  # True: the next connections are not resumed (as after a model restart)
    s.configures = []  # embedding_model of each Configure message
    s.library_calls = 0
    seed_library(s)

    def now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def authorized(headers) -> bool:
        return headers.get("authorization") == f"Bearer {GOOD_KEY}"

    @app.get("/modal/health")
    async def health(request: Request):
        if not authorized(request.headers):
            return JSONResponse({"error": {"message": "invalid_api_key"}}, status_code=401)
        if s.cold_health > 0:
            s.cold_health -= 1
            return JSONResponse({"status": "loading"}, status_code=503)
        return {"status": "ok"}

    @app.post("/modal/v1/audio/transcriptions")
    async def transcriptions(request: Request):
        if not authorized(request.headers):
            return JSONResponse({"error": {"message": "invalid api key", "type": "auth"}}, status_code=401)
        if s.cold_batch > 0:
            s.cold_batch -= 1
            return JSONResponse({"error": {"message": "models loading"}}, status_code=503)
        form = await request.form()
        seconds = audio_seconds(await form["file"].read())
        if seconds is None:
            return JSONResponse({"error": {"message": "audio does not decode", "code": "bad_audio"}}, status_code=400)
        s.batch_calls.append((form.get("language"), form.get("diarize"), seconds))
        segments = []
        start, i = 0.0, 0
        while start < seconds:
            end = min(start + 10.0, seconds)
            if seconds >= 1.5:  # 1 s of silence (the connection test) gives no text
                segments.append({"id": i, "start": start, "end": end, "text": f" batch {i}"})
                if form.get("diarize") == "true":  # 2 voices that take turns
                    segments[-1]["speaker"] = f"SPEAKER_{i % 2:02d}"
            start, i = end, i + 1
        return {"task": "transcribe", "language": form.get("language") or "en", "duration": seconds,
                "text": "".join(x["text"] for x in segments), "segments": segments}

    @app.post("/modal/v1beta/interactions")
    async def interactions(request: Request):
        """2 voices take turns every 10 s. Chunk n starts with voice n % 2, so a client that does not
        send the speakers of the chunk before back as known_speakers gets swapped labels."""
        if not authorized(request.headers):
            return JSONResponse({"error": {"message": "invalid api key", "type": "auth"}}, status_code=401)
        body = await request.json()
        config = body["generation_config"]["transcription_config"]
        seconds = audio_seconds(base64.b64decode(body["input"][0]["data"]))
        if seconds is None:
            return JSONResponse({"error": {"message": "audio does not decode", "code": "bad_audio"}}, status_code=400)
        known = config.get("known_speakers") or []
        if s.reject_known and any(not k.get("label") for k in known):
            return JSONResponse({"error": {"message": "known_speakers refused"}}, status_code=400)
        s.interaction_calls.append((config.get("language_codes"), config.get("speaker_vectors"),
                                    [k.get("label") or f"known:{k['id']}" for k in known], config.get("embedding_model"), seconds))
        first = (len(s.interaction_calls) - 1) % 2
        speakers = [{**k, "label": k.get("label") or f"known:{k['id']}"} for k in known]
        label_of = {k["samples"][0]["embedding"]: k["label"] for k in speakers}
        new = 0
        words, start, i = [], 0.0, 0
        while start < seconds:
            end = min(start + 10.0, seconds)
            voice = VOICES[(first + i) % 2]
            if voice not in label_of:
                new += 1
                label_of[voice] = f"spk_{new}"
                speakers.append({"label": label_of[voice], "id": f"id-{voice}",
                                 "samples": [{"id": f"s-{voice}", "embedding": voice}]})
            mid = (start + end) / 2
            for text, a, b in (("batch", start, mid), (f"{i}", mid, end)):
                words.append({"type": "word_info", "text": text, "speaker": label_of[voice],
                              "start_offset": f"{a:.3f}s", "end_offset": f"{b:.3f}s"})
            start, i = end, i + 1
        if s.echo_only_heard:
            speakers = [k for k in speakers if k["label"] in {w["speaker"] for w in words}]
        text = " ".join(w["text"] for w in words)
        return {"id": "fake", "status": "completed", "output_text": text, "audio_seconds": seconds,
                "steps": [{"type": "model_output", "content": [{"type": "text", "text": text, "annotations": words}]}],
                "speakers": speakers, "setup": {"diarization": "fake-embedding"}}

    @app.middleware("http")
    async def record_library_deletes(request: Request, call_next):
        if request.method == "DELETE" and "/v1beta/speakers/" in request.url.path:
            s.library_paths.append(request.scope["raw_path"].decode())
        return await call_next(request)

    def library_error(request: Request):
        if request.headers.get("x-api-key") != GOOD_KEY:
            return JSONResponse({"error": {"message": "invalid api key"}}, status_code=401)
        if s.library_down:
            return JSONResponse({"error": {"message": "library unavailable"}}, status_code=503)
        return None

    def not_found():
        return JSONResponse({"error": {"message": "not found"}}, status_code=404)

    @app.post("/modal/v1beta/speakers/known")
    async def known(request: Request):
        if (err := library_error(request)):
            return err
        s.library_calls += 1
        return {"known_speakers": [{"id": sp["id"], "samples": [{"id": x["id"], "embedding": s.sample_voice.get(x["id"], "voice-a")}
                                                                  for x in sp["samples"]]}
                                   for sp in s.library.values() if sp["samples"]],
                "embedding_model": "fake-embedding"}

    @app.get("/modal/v1beta/speakers")
    async def library(request: Request):
        if s.library_malformed:
            return {"speakers": ["x"]}
        return library_error(request) or {"speakers": list(s.library.values())}

    @app.post("/modal/v1beta/speakers")
    async def create_speaker(request: Request):
        if (err := library_error(request)):
            return err
        sp = {"id": str(uuid.uuid4()), "name": (await request.json())["name"], "created": now(), "samples": []}
        s.library[sp["id"]] = sp
        return JSONResponse(sp, status_code=201)

    @app.put("/modal/v1beta/speakers/{sid}")
    async def rename_speaker(sid: str, request: Request):
        if (err := library_error(request)):
            return err
        if sid not in s.library:
            return not_found()
        s.library[sid]["name"] = (await request.json())["name"]
        return s.library[sid]

    @app.delete("/modal/v1beta/speakers/{sid}")
    async def delete_speaker(sid: str, request: Request):
        if (err := library_error(request)):
            return err
        sp = s.library.pop(sid, None)
        for x in (sp or {}).get("samples", []):
            s.sample_audio.pop(x["id"], None)
        return Response(status_code=204) if sp else not_found()

    @app.post("/modal/v1beta/speakers/{sid}/samples")
    async def add_sample(sid: str, request: Request):
        if (err := library_error(request)):
            return err
        if sid not in s.library:
            return not_found()
        data = await request.body()
        seconds = audio_seconds(data) if len(data) <= MAX_SAMPLE_BYTES else None
        if s.reject_samples or seconds is None or len(s.library[sid]["samples"]) >= MAX_SAMPLES:
            return JSONResponse({"error": {"message": "sample refused"}}, status_code=400)
        sample = {"id": str(uuid.uuid4()), "speaker_id": sid, "seconds": seconds, "created": now()}
        s.library[sid]["samples"].append(sample)
        s.sample_audio[sample["id"]] = data
        return JSONResponse({"sample": sample}, status_code=201)

    @app.delete("/modal/v1beta/speakers/{sid}/samples/{xid}")
    async def delete_sample(sid: str, xid: str, request: Request):
        if (err := library_error(request)):
            return err
        samples = s.library.get(sid, {}).get("samples", [])
        if not any(x["id"] == xid for x in samples):
            return not_found()
        samples[:] = [x for x in samples if x["id"] != xid]
        s.sample_audio.pop(xid, None)
        return Response(status_code=204)

    @app.get("/modal/v1beta/speakers/{sid}/samples/{xid}/audio")
    async def sample_audio(sid: str, xid: str, request: Request):
        if (err := library_error(request)):
            return err
        if xid not in s.sample_audio:
            return not_found()
        return Response(s.sample_audio[xid], media_type="audio/wav")

    @app.websocket("/modal/v1/listen")
    async def listen(ws: WebSocket):
        await serve_listen(ws, speakers=False)

    @app.websocket("/modal/v1/listen/speakers")
    async def listen_speakers(ws: WebSocket):
        await serve_listen(ws, speakers=True)

    async def serve_listen(ws: WebSocket, speakers: bool):
        if not authorized(ws.headers):
            await ws.send_denial_response(Response(status_code=401))
            return
        if s.reject_live_429 > 0:
            s.reject_live_429 -= 1
            await ws.send_denial_response(Response(status_code=429))
            return
        s.live_queries.append(dict(ws.query_params))
        await ws.accept()
        s.connections += 1
        number = s.connections
        if s.warming_closes > 0:
            s.warming_closes -= 1
            await ws.close(code=1013)
            return
        status = {"type": "Status", "state": "ready"}
        configured = False
        if speakers:  # 2 voices per final: word 1 is speaker 0, word 2 is speaker 1; numbers kept per session
            asked = ws.query_params.get("session", "")
            resumed = asked in s.sessions and not s.forget_sessions
            sid = asked if resumed else f"session-{number}"
            s.sessions.add(sid)
            status |= {"session": sid, "resumed": resumed}
            configured = resumed
        await ws.send_text(json.dumps(status))
        received = 0  # bytes on this connection
        final_end = 0.0  # connection time of the end of the last final
        finals = 0
        partial_sent_at = 0

        def results(is_final: bool, start: float, end: float, text: str) -> str:
            words = []
            if speakers and is_final:
                mid = (start + end) / 2
                words = [{"word": w, "punctuated_word": w, "start": a, "end": b, "confidence": 1.0, "speaker": n}
                         for w, a, b, n in zip(text.split(), (start, mid), (mid, end), (0, 1))]
            return json.dumps({
                "type": "Results", "is_final": is_final, "speech_final": is_final, "from_finalize": is_final,
                "start": start, "duration": end - start,
                "channel": {"alternatives": [{"transcript": text, "confidence": 0.9, "language": "en",
                                              "words": words}]},
            })

        async def final() -> None:
            nonlocal final_end, finals
            end = received / BYTES_PER_SECOND
            if end > final_end:
                finals += 1
                if configured and finals == 2:  # the library voice is speaker 1, matched after some speech
                    await ws.send_text(json.dumps({"type": "SpeakerMatch", "speaker": 1, "known": LIBRARY_ID,
                                                   "similarity": 0.8}))
                await ws.send_text(results(True, final_end, end, f"final {finals}"))
                final_end = end

        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    received += len(msg["bytes"])
                    s.audio_bytes += len(msg["bytes"])
                    if number == 1 and s.drop_after_bytes is not None and received >= s.drop_after_bytes:
                        await ws.close(code=1011)
                        return
                    if received - partial_sent_at >= BYTES_PER_SECOND:  # a partial about every 1 s
                        partial_sent_at = received
                        await ws.send_text(results(False, final_end, received / BYTES_PER_SECOND, "partial"))
                    if s.reconnect_after_bytes is not None and received >= s.reconnect_after_bytes:
                        await final()
                        await ws.send_text(json.dumps({"type": "Reconnect"}))
                        await ws.close(code=1000)
                        return
                    continue
                body = json.loads(msg["text"])
                kind = body.get("type")
                if kind == "Configure" and speakers:
                    s.configures.append(body.get("embedding_model"))
                    configured = True
                elif kind == "Finalize":
                    await final()
                elif kind == "CloseStream":
                    await final()
                    await ws.send_text(json.dumps({"type": "Metadata", "request_id": "fake", "created": time.time(),
                                                   "duration": received / BYTES_PER_SECOND, "channels": 1}))
                    await ws.close(code=1000)
                    return
        except WebSocketDisconnect:
            return

    return app


class FakeSttServer:
    def __init__(self):
        self.app = make_app()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/modal"
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def state(self):
        return self.app.state

    def __enter__(self):
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(5)
