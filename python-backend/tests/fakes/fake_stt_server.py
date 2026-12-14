"""A fake STT-B gateway for tests (model-interfaces.md section 8): GET /health, POST
/v1/audio/transcriptions (verbose_json) and the /v1/listen WebSocket (Status, partial and final
Results, Finalize, CloseStream, Metadata, Reconnect, close codes). Runs on a real port, so the
adapters are tested at the production boundary.

The text is fixed: each final is "final <n>" (n counts the finals of 1 connection); each batch
file gives 1 segment per started 10 s of audio, "batch <i>".
"""

import io
import json
import socket
import threading
import time
import wave

import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

GOOD_KEY = "good-stt-key"
BYTES_PER_SECOND = 32000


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
    s.live_queries = []
    s.audio_bytes = 0  # audio received on all live connections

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
        data = await form["file"].read()
        try:
            with wave.open(io.BytesIO(data)) as w:
                seconds = w.getnframes() / w.getframerate()
        except (wave.Error, EOFError):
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

    @app.websocket("/modal/v1/listen")
    async def listen(ws: WebSocket):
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
        await ws.send_text(json.dumps({"type": "Status", "state": "ready"}))
        received = 0  # bytes on this connection
        final_end = 0.0  # connection time of the end of the last final
        finals = 0
        partial_sent_at = 0

        def results(is_final: bool, start: float, end: float, text: str) -> str:
            return json.dumps({
                "type": "Results", "is_final": is_final, "speech_final": is_final, "from_finalize": is_final,
                "start": start, "duration": end - start,
                "channel": {"alternatives": [{"transcript": text, "confidence": 0.9, "language": "en",
                                              "words": []}]},
            })

        async def final() -> None:
            nonlocal final_end, finals
            end = received / BYTES_PER_SECOND
            if end > final_end:
                finals += 1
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
                kind = json.loads(msg["text"]).get("type")
                if kind == "Finalize":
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
