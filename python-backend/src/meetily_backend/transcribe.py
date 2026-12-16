"""WS /transcribe (model-interfaces.md section 1): the Rust app sends the VAD speech of 1 recording;
the sidecar streams it to the live STT and sends the segments back in recording time.

Rust -> sidecar: {"type":"start",...}; per chunk {"type":"chunk","seq","audio_start_time",
"audio_end_time","speech_end"} then 1 binary frame (f32 LE, 16 kHz mono); {"type":"end"}.
Sidecar -> Rust: {"type":"segment",...,"speaker","speaker_name"}, {"type":"error","kind","message"}, {"type":"closed","segments"}.

A failure of the STT service never ends the recording: the sidecar reports it and keeps reading
the chunks, so Rust can finish the stop in the normal way.
"""

import asyncio
import hmac
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .db import DatabaseNotReady
from .stt import ListenStream, SttError, SttResult, f32_to_pcm16, wake
from .stt_settings import _language, load_config

log = logging.getLogger(__name__)
router = APIRouter()


def _authorized(ws: WebSocket) -> bool:
    expected = f"Bearer {ws.app.state.token}".encode()
    return hmac.compare_digest(ws.headers.get("authorization", "").encode(), expected)


def _open_config(ws: WebSocket, start: dict):
    conn = ws.app.state.db.connect()
    try:
        cfg = load_config(conn).config()
    finally:
        conn.close()
    if start.get("language"):
        cfg.language = _language(start["language"])
    return cfg


async def _wake(cfg) -> None:
    try:
        await wake(cfg)
    except SttError as e:
        log.info("STT /health at recording start: %s", e.kind)  # the live stream reports the problem


@router.websocket("/transcribe")
async def transcribe(ws: WebSocket):
    if not _authorized(ws):
        await ws.close(code=1008)  # policy violation: the token is wrong
        return
    await ws.accept()
    stream: ListenStream | None = None
    pump: asyncio.Task | None = None
    waker: asyncio.Task | None = None
    count = {"finals": 0, "seq": 0}

    async def send_results(s: ListenStream) -> None:
        async for item in s.results():
            if isinstance(item, SttError):
                await ws.send_json({"type": "error", "kind": item.kind, "message": str(item)})
                continue
            assert isinstance(item, SttResult)
            await ws.send_json({
                "type": "segment", "text": item.text, "is_partial": not item.is_final, "confidence": item.confidence,
                "audio_start_time": item.start_s, "audio_end_time": item.end_s, "sequence_id": count["seq"],
                "speaker": item.speaker, "speaker_name": item.speaker_name,
            })
            if item.is_final:  # a final replaces the partials with the same sequence_id
                count["finals"] += 1
                count["seq"] += 1

    try:
        start = await ws.receive_json()
        if start.get("type") != "start":
            await ws.close(code=1002)
            return
        try:
            cfg = _open_config(ws, start)
        except (SttError, DatabaseNotReady) as e:
            error = e if isinstance(e, SttError) else SttError("bad_request", "The database is not ready.")
            await ws.send_json({"type": "error", "kind": error.kind, "message": str(error)})
        else:
            log.info("Live transcription started")
            waker = asyncio.create_task(_wake(cfg))  # starts a cold GPU container (1-4 minutes)
            stream = await ListenStream(cfg, speakers=True).open()  # a speaker per line, names from the library
            pump = asyncio.create_task(send_results(stream))

        header: dict | None = None
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(msg.get("code", 1000))
            if msg.get("bytes") is not None:
                if header and stream:
                    await stream.send_audio(f32_to_pcm16(msg["bytes"]), float(header["audio_start_time"]))
                    if header.get("speech_end"):
                        await stream.finalize()
                header = None
                continue
            data = json.loads(msg["text"])
            if data.get("type") == "chunk":
                header = data
            elif data.get("type") == "end":
                break

        if stream and pump:
            await stream.finish()
            await pump
        await ws.send_json({"type": "closed", "segments": count["finals"]})
        await ws.close(code=1000)
        log.info("Live transcription ended: %d segments", count["finals"])
    except WebSocketDisconnect:
        log.info("Live transcription: the app closed the connection")
        if stream:
            await stream.abort()
    finally:
        for task in (pump, waker):
            if task and not task.done():
                task.cancel()
