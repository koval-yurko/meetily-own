"""STT interfaces (docs/architecture/model-interfaces.md sections 2 and 3) and their adapters for
STT-B Whisper turbo: the live `/v1/listen` WebSocket (Deepgram-style), the OpenAI-compatible
batch `POST /v1/audio/transcriptions` and, for chunks of recordings over 2 hours with speakers,
`POST /v1beta/interactions`. All use 1 gateway URL and 1 API key (Bearer).

Errors are SttError with a kind from section 5. Logs carry the kind, the HTTP status or close code
and the time, never audio, transcript text or keys.
"""

import asyncio
import base64
import io
import json
import logging
import time
import wave
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

log = logging.getLogger(__name__)

ErrorKind = Literal["auth", "warming", "rate_limit", "transient", "timeout", "bad_request", "quota"]

SAMPLE_RATE = 16000
BYTES_PER_SECOND = SAMPLE_RATE * 2  # 16-bit mono PCM

# Section 6 timeouts.
HEALTH_TIMEOUT = 300.0  # the gateway deadline; a cold start takes 1-4 minutes
UPGRADE_TIMEOUT = 300.0
RESULTS_TIMEOUT = 15.0  # no Results while speech is sent
CLOSE_TIMEOUT = 10.0  # CloseStream to close on stop
BATCH_PART_TIMEOUT = 1800.0  # 2 h of audio take about 7 min of GPU time, plus a cold start
TEST_TIMEOUT = 10.0

# Section 5 retries.
WARMING_WAIT = 300.0  # retry while the GPU container starts, up to 5 minutes
LIVE_WARMING_DELAY = 5.0
BATCH_WARMING_DELAY = 30.0
RETRY_DELAYS = (1.0, 2.0, 4.0)
KEEPALIVE_EVERY = 5.0
LIBRARY_TIMEOUT = 30.0
MAX_QUEUE_SECONDS = 60.0  # audio kept while the connection is down; older audio is a gap

MESSAGES: dict[str, str] = {
    "auth": "The transcription service refused the API key. Check the API key in Settings.",
    "warming": "The transcription service is starting. This can take a few minutes.",
    "rate_limit": "The transcription service is busy. Try again in a minute.",
    "quota": "Provider quota exceeded.",
    "transient": "The transcription service is not reachable. Check the gateway URL and the network.",
    "timeout": "The transcription service did not answer in time.",
    "bad_request": "The transcription service refused the request.",
}


class SttError(Exception):
    def __init__(self, kind: ErrorKind, message: str | None = None, status: int | None = None):
        self.kind, self.status = kind, status
        super().__init__(message or MESSAGES[kind])


@dataclass
class SttConfig:
    """Section 2.1 SttStreamConfig and 3.1 SttBatchConfig: 1 gateway, 1 key."""

    base_url: str  # STT_BASE_URL, for example https://<gateway>/modal
    api_key: str | None
    language: str | None = None  # None: auto-detect ("multi" live)
    diarize: bool = False


@dataclass
class SttResult:
    text: str
    is_final: bool
    start_s: float  # recording time (the stream maps the connection time, section 1)
    end_s: float
    confidence: float | None
    language: str | None
    speaker: str | None = None  # live with speakers: "Speaker N", the same for 1 voice in the whole recording
    speaker_name: str | None = None  # the speaker library name of that voice, once the service matched it


@dataclass
class SttSegment:
    text: str
    start_s: float  # seconds from the file start
    end_s: float
    confidence: float | None = None  # the batch API gives none
    speaker: str | None = None


def _headers(api_key: str | None) -> dict:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _kind_for_status(status: int, body: str = "") -> ErrorKind:
    if status in (401, 403):
        return "auth"
    if status == 402 or "quota" in body.lower():
        return "quota"
    if status in (429, 503):
        return "warming"  # the GPU platform starts or the models still load
    if status in (408, 504):
        return "timeout"
    if status >= 500:
        return "transient"
    return "bad_request"


def _error_detail(body: str) -> str:
    try:
        err = json.loads(body).get("error")
        text = err.get("message") if isinstance(err, dict) else err
    except (ValueError, AttributeError):
        text = None
    return str(text or body)[:200].strip()


def _raise_for(response: httpx.Response, what: str) -> None:
    if response.status_code < 400:
        return
    kind = _kind_for_status(response.status_code, response.text)
    log.warning("STT %s: %s (HTTP %d)", what, kind, response.status_code)
    message = f"{MESSAGES['bad_request']} {_error_detail(response.text)}" if kind == "bad_request" else None
    raise SttError(kind, message, response.status_code)


def f32_to_pcm16(data: bytes) -> bytes:
    """Little-endian f32 samples (from Rust) to 16-bit little-endian PCM, clipped to [-1, 1]."""
    import array

    samples = array.array("f")
    samples.frombytes(data[: len(data) - len(data) % 4])
    out = array.array("h", (int(max(-1.0, min(1.0, s)) * 32767) for s in samples))
    return out.tobytes()


def silent_wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(b"\0\0" * int(SAMPLE_RATE * seconds))
    return buf.getvalue()


# --- health ------------------------------------------------------------------------------------


async def check_health(cfg: SttConfig, timeout: float = HEALTH_TIMEOUT) -> None:
    """GET {base}/health. 200 = warm; raises SttError (warming for 429/503)."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(cfg.base_url.rstrip("/") + "/health", headers=_headers(cfg.api_key))
    except httpx.TimeoutException:
        raise SttError("timeout") from None
    except httpx.TransportError:
        raise SttError("transient") from None
    _raise_for(response, "health")


async def wake(cfg: SttConfig, wait: float = WARMING_WAIT, delay: float = BATCH_WARMING_DELAY) -> None:
    """Calls /health until the service is warm (the first call starts the GPU container)."""
    deadline = time.monotonic() + wait
    while True:
        try:
            await check_health(cfg)
            return
        except SttError as e:
            if e.kind != "warming" or time.monotonic() + delay > deadline:
                raise
        await asyncio.sleep(delay)


# --- live: /v1/listen --------------------------------------------------------------------------


def listen_url(base_url: str, language: str | None, speakers: bool = False, session: str | None = None) -> str:
    """wss://<gateway>/<prefix>/v1/listen?... (or /v1/listen/speakers) from the gateway base URL."""
    parts = urlsplit(base_url.rstrip("/"))
    scheme = "ws" if parts.scheme == "http" else "wss"
    params = {
        "language": language or "multi",
        "interim_results": "true",
        "encoding": "linear16",
        "sample_rate": SAMPLE_RATE,
        "channels": 1,
    }
    if session:
        params["session"] = session
    path = "/v1/listen/speakers" if speakers else "/v1/listen"
    return urlunsplit((scheme, parts.netloc, parts.path + path, urlencode(params), ""))


async def speaker_library(cfg: SttConfig, timeout: float = LIBRARY_TIMEOUT) -> tuple[dict, dict[str, str]]:
    """Section 2.3: the Configure message for /v1/listen/speakers and the names of the library speakers
    (id -> name). The Configure holds voice vectors (biometric data): keep it in memory only, never log it."""
    base = cfg.base_url.rstrip("/")
    headers = {"x-api-key": cfg.api_key} if cfg.api_key else {}  # the library routes do not take Bearer
    async with httpx.AsyncClient(timeout=timeout) as client:
        known = await client.post(base + "/v1beta/speakers/known", headers=headers, json={})
        listed = await client.get(base + "/v1beta/speakers", headers=headers)
    _raise_for(known, "library")
    _raise_for(listed, "library")
    body = known.json()
    names = {s["id"]: s["name"] for s in listed.json().get("speakers", []) if s.get("id") and s.get("name")}
    return ({"type": "Configure", "known_speakers": body.get("known_speakers", []),
             "embedding_model": body.get("embedding_model")}, names)


class TimeMap:
    """Section 1 time mapping. The service counts time from the connection start and hears only
    the speech it is sent, so 1 row per chunk maps connection time back to recording time."""

    def __init__(self):
        self.rows: list[tuple[float, float, float]] = []  # (connection offset, recording start, duration)
        self.offset = 0.0  # seconds of audio sent on this connection

    def add(self, recording_start: float, duration: float) -> None:
        self.rows.append((self.offset, recording_start, duration))
        self.offset += duration

    def to_recording(self, t: float, end: bool = False) -> float:
        """A connection time to recording time. A time on a chunk boundary belongs to the chunk
        before it when it is an end, to the chunk after it when it is a start."""
        if not self.rows:
            return t
        row = self.rows[0]
        for r in self.rows:
            if r[0] < t or (not end and r[0] == t):
                row = r
            else:
                break
        offset, start, duration = row
        return start + min(max(t - offset, 0.0), duration)


@dataclass
class _Audio:
    pcm: bytes
    start_s: float


class ListenStream:
    """1 live session (section 2.1 SttStream) over 1 or more `/v1/listen` connections.

    The adapter connects again after a drop, after `Reconnect` (3,540 s) and after the gateway
    close at 3,600 s. Audio sent while no connection is open waits in a queue of up to 60 s;
    older audio is dropped and counted as a gap (re-transcription fills it from the recording).
    `results()` yields SttResult in recording time, and SttError for each problem to report.
    """

    def __init__(self, cfg: SttConfig, connect_timeout: float = UPGRADE_TIMEOUT, warming_wait: float = WARMING_WAIT,
                 speakers: bool = False):
        self.cfg = cfg
        self.speakers = speakers  # /v1/listen/speakers: a speaker per word, names from the speaker library
        self._session_id: str | None = None  # sent again on a reconnect, so the speaker numbers continue
        self._generation = 0  # +1 for each session the service did not resume: its numbers start again
        self._labels: dict[tuple[int, int], str] = {}  # (generation, service number) -> "Speaker N"
        self._names: dict[str, str] = {}  # "Speaker N" -> library name
        self._library: tuple[dict, dict[str, str]] | None = None
        self.connect_timeout = connect_timeout
        self.warming_wait = warming_wait
        self._outbox: deque = deque()  # _Audio | "finalize" | "close"
        self._outbox_seconds = 0.0
        self._wakeup = asyncio.Event()
        self._results: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._closing = False
        self._dead: SttError | None = None  # auth or bad_request: stop, no retry
        self.gap_seconds = 0.0
        self.connections = 0
        self._unconfirmed: list[tuple[float, _Audio]] = []  # (connection end time, audio) with no final yet

    # -- the interface --

    async def open(self) -> "ListenStream":
        self._task = asyncio.get_running_loop().create_task(self._run())
        return self

    async def send_audio(self, pcm16: bytes, start_s: float) -> None:
        """16-bit LE PCM, 16 kHz mono; start_s is the recording time of its first sample."""
        if self._dead or self._closing:
            return
        self._outbox.append(_Audio(pcm16, start_s))
        self._outbox_seconds += len(pcm16) / BYTES_PER_SECOND
        while self._outbox_seconds > MAX_QUEUE_SECONDS:
            old = self._outbox.popleft()
            if isinstance(old, _Audio):
                seconds = len(old.pcm) / BYTES_PER_SECOND
                self._outbox_seconds -= seconds
                if not self.gap_seconds:  # once: the UI then offers a re-transcription after stop
                    self._report(SttError("transient", "Part of the speech was not transcribed live."))
                self.gap_seconds += seconds
        self._wakeup.set()

    async def finalize(self) -> None:
        if not self._dead and not self._closing:
            self._outbox.append("finalize")
            self._wakeup.set()

    async def results(self) -> AsyncIterator[SttResult | SttError]:
        while True:
            item = await self._results.get()
            if item is None:
                return
            yield item

    async def finish(self) -> None:
        """CloseStream: the last finals arrive, then results() ends. A connection that is still
        opening (a cold start can hold it for minutes) is not waited for."""
        self._closing = True
        self._outbox.append("close")
        self._wakeup.set()
        if self._task:
            done, _ = await asyncio.wait({self._task}, timeout=CLOSE_TIMEOUT + 5)
            if not done:
                log.warning("STT live: no close %.0f s after the stop", CLOSE_TIMEOUT + 5)
                self._report(SttError("timeout", "The transcription service did not finish in time."))
                await self.abort()

    async def abort(self) -> None:
        self._closing = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._results.put_nowait(None)

    # -- the connection loop --

    def _report(self, error: SttError) -> None:
        self._results.put_nowait(error)

    def _pending_audio(self) -> bool:
        return any(isinstance(i, _Audio) for i in self._outbox)

    async def _run(self) -> None:
        reported: set[str] = set()
        warming_since: float | None = None
        retry = 0
        try:
            while True:
                if self._closing and not self._pending_audio():
                    break  # stop: nothing more to send on a new connection
                try:
                    ws = await asyncio.wait_for(
                        connect(listen_url(self.cfg.base_url, self.cfg.language, self.speakers, self._session_id),
                                additional_headers=_headers(self.cfg.api_key), max_size=2**22,
                                open_timeout=None, ping_interval=20, ping_timeout=20),
                        self.connect_timeout,
                    )
                except InvalidStatus as e:
                    status = e.response.status_code
                    kind = _kind_for_status(status)
                    log.warning("STT live connect: %s (HTTP %d)", kind, status)
                    error = SttError(kind, status=status)
                except TimeoutError:
                    log.warning("STT live connect: timeout")
                    error = SttError("timeout")
                except (OSError, ConnectionClosed, InvalidHandshake) as e:  # InvalidStatus is caught above
                    log.warning("STT live connect: transient (%s)", type(e).__name__)
                    error = SttError("transient")
                else:
                    self.connections += 1
                    clean = None
                    retry = 0
                    warming_since = None
                    try:
                        clean = await self._session(ws)
                    except SttError as e:
                        error = e
                    else:
                        if clean:
                            break  # CloseStream done
                    finally:
                        await ws.close()
                        self._requeue_unconfirmed()
                    if clean is False:
                        continue  # Reconnect: open the next connection at once

                if error.kind in ("auth", "bad_request", "quota"):
                    self._dead = error
                    self._report(error)
                    break
                if error.kind not in reported:
                    reported.add(error.kind)  # report each kind once per recording
                    self._report(error)
                if error.kind == "warming":
                    warming_since = warming_since or time.monotonic()
                    if time.monotonic() - warming_since > self.warming_wait:
                        self._dead = SttError("timeout", "The transcription service did not start in time.")
                        self._report(self._dead)
                        break
                    delay = LIVE_WARMING_DELAY
                else:
                    delay = RETRY_DELAYS[min(retry, len(RETRY_DELAYS) - 1)]
                    retry += 1
                if self._closing:
                    break  # stop: do not wait for a new connection; re-transcription fills the rest
                await asyncio.sleep(delay)
        finally:
            self._outbox.clear()
            if self.gap_seconds:
                log.warning("STT live: %.1f s of speech was not sent (gap)", self.gap_seconds)
            self._results.put_nowait(None)

    def _requeue_unconfirmed(self) -> None:
        """Audio that got no final on a closed connection goes first on the next one."""
        if not self._unconfirmed:
            return
        items = [audio for _, audio in self._unconfirmed]
        self._unconfirmed = []
        self._outbox.appendleft("finalize")
        for audio in reversed(items):
            self._outbox.appendleft(audio)
            self._outbox_seconds += len(audio.pcm) / BYTES_PER_SECOND

    async def _session(self, ws: ClientConnection) -> bool:
        """1 connection. True: closed after CloseStream (1000). False: Reconnect or a drop; the
        caller connects again. Raises SttError for close codes the caller must handle."""
        times = TimeMap()
        ready = asyncio.Event()
        state = {"awaiting": False, "sent_at": 0.0, "reconnect": False, "resumed": False}

        async def reader() -> None:
            try:
                await read_all()
            except ConnectionClosed:
                pass  # the main loop reads the close code

        async def read_all() -> None:
            async for raw in ws:
                if isinstance(raw, bytes):
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                kind = msg.get("type")
                if kind == "Status" and msg.get("state") == "ready":
                    if self.speakers:
                        state["resumed"] = bool(msg.get("resumed"))
                        if not state["resumed"]:
                            self._generation += 1
                        self._session_id = msg.get("session") or None
                    ready.set()
                elif kind == "SpeakerMatch" and self.speakers:
                    self._match(msg)
                elif kind == "Error":
                    log.warning("STT live: the service reported an error (speaker library)")
                elif kind == "Results":
                    state["awaiting"] = False
                    alt = (msg.get("channel", {}).get("alternatives") or [{}])[0]
                    text = (alt.get("transcript") or "").strip()
                    start = float(msg.get("start", 0.0))
                    end = start + float(msg.get("duration", 0.0))
                    if msg.get("is_final"):
                        self._unconfirmed = [(e, a) for e, a in self._unconfirmed if e > end + 0.01]
                    runs = self._speaker_runs(alt.get("words") or []) if self.speakers and msg.get("is_final") else []
                    for run_text, a, b, speaker in runs:
                        self._results.put_nowait(SttResult(
                            run_text, True, times.to_recording(a), times.to_recording(b, end=True),
                            alt.get("confidence"), alt.get("language"), speaker, self._names.get(speaker)))
                    if text and not runs:
                        self._results.put_nowait(SttResult(
                            text=text,
                            is_final=bool(msg.get("is_final")),
                            start_s=times.to_recording(start),
                            end_s=times.to_recording(end, end=True),
                            confidence=alt.get("confidence"),
                            language=alt.get("language"),
                        ))
                elif kind == "Reconnect":
                    state["reconnect"] = True

        reader_task = asyncio.get_running_loop().create_task(reader())
        try:
            # Wait for "Status ready" (models loaded); the audio waits in the outbox.
            ready_wait = asyncio.ensure_future(ready.wait())
            await asyncio.wait({reader_task, ready_wait}, timeout=self.connect_timeout, return_when=asyncio.FIRST_COMPLETED)
            ready_wait.cancel()
            if not ready.is_set():
                if reader_task.done():
                    raise self._close_error(ws)
                raise SttError("timeout")
            if self.speakers and not state["resumed"]:
                await self._configure(ws)  # a resumed session keeps its library
            last_sent = time.monotonic()
            while True:
                if reader_task.done():
                    break
                if state["reconnect"]:
                    break  # the finals came first; the server closes this connection
                if state["awaiting"] and time.monotonic() - state["sent_at"] > RESULTS_TIMEOUT:
                    log.warning("STT live: no Results for %.0f s", RESULTS_TIMEOUT)
                    raise SttError("timeout")
                if not self._outbox:
                    self._wakeup.clear()
                    try:
                        await asyncio.wait_for(self._wakeup.wait(), timeout=1.0)
                    except TimeoutError:
                        pass
                    if not self._outbox and time.monotonic() - last_sent >= KEEPALIVE_EVERY:
                        await ws.send(json.dumps({"type": "KeepAlive"}))
                        last_sent = time.monotonic()
                    continue
                item = self._outbox.popleft()
                if isinstance(item, _Audio):
                    self._outbox_seconds -= len(item.pcm) / BYTES_PER_SECOND
                    times.add(item.start_s, len(item.pcm) / BYTES_PER_SECOND)
                    self._unconfirmed.append((times.offset, item))
                    await ws.send(item.pcm)
                elif item == "finalize":
                    await ws.send(json.dumps({"type": "Finalize"}))
                    if not state["awaiting"]:
                        state["awaiting"], state["sent_at"] = True, time.monotonic()
                elif item == "close":
                    await ws.send(json.dumps({"type": "CloseStream"}))
                    try:
                        await asyncio.wait_for(reader_task, CLOSE_TIMEOUT)
                    except TimeoutError:
                        log.warning("STT live: no close %.0f s after CloseStream", CLOSE_TIMEOUT)
                        raise SttError("timeout") from None
                    if state["reconnect"]:
                        self._outbox.append("close")  # CloseStream went to a closing connection: again on the next
                        return False
                    return True
                last_sent = time.monotonic()
            if state["reconnect"]:
                try:
                    await asyncio.wait_for(reader_task, CLOSE_TIMEOUT)
                except TimeoutError:
                    pass
                log.info("STT live: Reconnect after %.0f s of audio", times.offset)
                return False
            raise self._close_error(ws)
        except ConnectionClosed:
            raise self._close_error(ws) from None
        finally:
            reader_task.cancel()

    # -- speakers (/v1/listen/speakers) --

    def _label(self, number: int) -> str:
        """The service numbers speakers from 0 per session; a label stays the same for the whole recording."""
        return self._labels.setdefault((self._generation, number), f"Speaker {len(self._labels) + 1}")

    def _speaker_runs(self, words: list[dict]) -> list[tuple[str, float, float, str | None]]:
        """A final split into lines of 1 speaker each: (text, start, end, label) in connection time."""
        runs: list[list] = []
        for w in words:
            text = (w.get("punctuated_word") or w.get("word") or "").strip()
            if not text:
                continue
            n = w.get("speaker")
            label = self._label(int(n)) if isinstance(n, int) else None
            if runs and runs[-1][3] == label:
                runs[-1][0] += " " + text
                runs[-1][2] = float(w.get("end", runs[-1][2]))
            else:
                runs.append([text, float(w.get("start", 0.0)), float(w.get("end", 0.0)), label])
        return [tuple(r) for r in runs]

    def _match(self, msg: dict) -> None:
        """SpeakerMatch: a speaker number matched (or lost) a library speaker."""
        if not isinstance(msg.get("speaker"), int):
            return
        label = self._label(msg["speaker"])
        name = self._library[1].get(msg.get("known") or "") if self._library else None
        if name:
            self._names[label] = name
        else:
            self._names.pop(label, None)

    async def _configure(self, ws: ClientConnection) -> None:
        """Sends the speaker library once per new session. Without it the speakers stay numbers."""
        try:
            if self._library is None:
                self._library = await speaker_library(self.cfg)
            if self._library[0]["known_speakers"]:
                await ws.send(json.dumps(self._library[0]))
        except (SttError, httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("STT live: no speaker library (%s); the speakers stay numbers", getattr(e, "kind", type(e).__name__))

    @staticmethod
    def _close_error(ws: ClientConnection) -> SttError:
        code = ws.close_code
        log.warning("STT live: connection closed (code %s)", code)
        if code == 4400:
            return SttError("bad_request", status=code)
        if code == 1013:
            return SttError("warming", status=code)
        if code in (4401, 4403, 1008):
            return SttError("auth", status=code)
        return SttError("transient", status=code)  # 1006 (gateway close at 3,600 s), 1011, resets


# --- batch: /v1/audio/transcriptions -----------------------------------------------------------


class BatchSTT:
    """Section 3: transcriptions through the gateway, 1 file (≤ 2 h, ≤ 25 MB) per call."""

    def __init__(self, warming_wait: float = WARMING_WAIT, warming_delay: float = BATCH_WARMING_DELAY,
                 retry_delays: tuple[float, ...] = RETRY_DELAYS):
        self.warming_wait, self.warming_delay, self.retry_delays = warming_wait, warming_delay, retry_delays

    async def _post(self, path: str, cfg: SttConfig, timeout: float, **request) -> dict:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
                response = await client.post(cfg.base_url.rstrip("/") + path, headers=_headers(cfg.api_key), **request)
        except httpx.TimeoutException:
            log.warning("STT batch: timeout")
            raise SttError("timeout") from None
        except httpx.TransportError as e:
            log.warning("STT batch: transient (%s)", type(e).__name__)
            raise SttError("transient") from None
        _raise_for(response, "batch")
        try:
            return response.json()
        except ValueError:
            raise SttError("transient", "The transcription service sent an answer that is not JSON.") from None

    async def _post_retrying(self, path: str, cfg: SttConfig, timeout: float, **request) -> dict:
        """With the section 5 retries: warming every 30 s up to 5 min; transient/timeout 1, 2, 4 s."""
        started, retry = time.monotonic(), 0
        while True:
            try:
                return await self._post(path, cfg, timeout, **request)
            except SttError as e:
                if e.kind == "warming" and time.monotonic() - started + self.warming_delay <= self.warming_wait:
                    await asyncio.sleep(self.warming_delay)
                elif e.kind in ("transient", "timeout", "rate_limit") and retry < len(self.retry_delays):
                    await asyncio.sleep(self.retry_delays[retry])
                    retry += 1
                else:
                    raise

    async def transcribe_bytes(self, data: bytes, filename: str, cfg: SttConfig, timeout: float = BATCH_PART_TIMEOUT) -> list[SttSegment]:
        form = {"model": "whisper-1", "response_format": "verbose_json", "timestamp_granularities[]": "segment",
                "diarize": "true" if cfg.diarize else "false"}
        if cfg.language:
            form["language"] = cfg.language
        body = await self._post_retrying("/v1/audio/transcriptions", cfg, timeout, data=form,
                                         files={"file": (filename, data)})
        segments = []
        for s in body.get("segments") or []:
            text = (s.get("text") or "").strip()
            if text:
                segments.append(SttSegment(text, float(s.get("start", 0.0)), float(s.get("end", 0.0)), None, s.get("speaker")))
        if not segments and (body.get("text") or "").strip():
            segments.append(SttSegment(body["text"].strip(), 0.0, float(body.get("duration") or 0.0)))
        return segments

    async def transcribe_chunk(self, path: Path, cfg: SttConfig, carry: dict | None) -> tuple[list[SttSegment], dict]:
        """Section 3.3: 1 chunk of a recording over 2 hours, with speakers. `carry` is the answer of the
        chunk before (its speakers as known_speakers), so a voice keeps its label in all chunks.
        Returns the segments and the carry for the next chunk. The carry holds voice vectors
        (biometric data): keep it in memory for this job only."""
        config = {"mode": {"type": "verbatim", "diarization_mode": "speaker", "timestamp_granularities": ["word"]},
                  "speaker_vectors": True, **(carry or {})}
        if cfg.language:
            config["language_codes"] = [cfg.language]
        body = await self._post_retrying("/v1beta/interactions", cfg, BATCH_PART_TIMEOUT, json={
            "input": [{"type": "audio", "data": base64.b64encode(path.read_bytes()).decode()}],
            "generation_config": {"transcription_config": config}})
        try:
            words = [(w["text"].strip(), float(w["start_offset"].rstrip("s")), float(w["end_offset"].rstrip("s")),
                      w.get("speaker"))
                     for w in body["steps"][0]["content"][0].get("annotations", []) if w.get("type") == "word_info"]
            carry = {"known_speakers": body["speakers"], "embedding_model": body["setup"]["diarization"]}
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise SttError("transient", "The transcription service sent an answer in an unknown format.") from None
        return words_to_segments(words), carry

    async def transcribe_file(self, path: Path, cfg: SttConfig) -> list[SttSegment]:
        return await self.transcribe_bytes(path.read_bytes(), path.name, cfg)


def words_to_segments(words: list[tuple[str, float, float, str | None]], pause: float = 0.8,
                      longest: float = 30.0) -> list[SttSegment]:
    """Words (text, start, end, speaker) to lines, as the OpenAI route of the gateway makes them:
    a new line at a speaker change, at a pause of `pause` s or more, or before it grows past `longest` s."""
    segments: list[SttSegment] = []
    for text, start, end, speaker in words:
        if not text:
            continue
        last = segments[-1] if segments else None
        if last and last.speaker == speaker and start - last.end_s < pause and end - last.start_s <= longest:
            last.text, last.end_s = f"{last.text} {text}", end
        else:
            segments.append(SttSegment(text, start, end, None, speaker))
    return segments


# --- "Test connection" (section 7) -------------------------------------------------------------


@dataclass
class TestResult:
    ok: bool
    kind: str  # "ok", "warming" or an error kind
    message: str


async def check_connection(cfg: SttConfig, timeout: float = TEST_TIMEOUT, health_timeout: float = HEALTH_TIMEOUT) -> TestResult:
    """/health (up to 300 s: it starts a cold GPU container, section 6), then a 1 s silent WAV through
    the batch API, then the live socket (Status ready, 1 s of silence, CloseStream, close 1000)."""
    try:
        await check_health(cfg, health_timeout)
        await BatchSTT(warming_wait=0, retry_delays=()).transcribe_bytes(silent_wav(), "silence.wav", cfg, timeout)
        stream = await ListenStream(cfg, connect_timeout=timeout, warming_wait=0).open()
        await stream.send_audio(b"\0\0" * SAMPLE_RATE, 0.0)
        finish = asyncio.ensure_future(stream.finish())
        errors = [item async for item in stream.results() if isinstance(item, SttError)]
        await finish
        if errors:
            raise errors[0]
        if stream.connections == 0:
            raise SttError("transient")
    except SttError as e:
        message = MESSAGES["warming"] + " Try again in a minute." if e.kind == "warming" else str(e)
        return TestResult(False, e.kind, message)
    return TestResult(True, "ok", "Connected: the live and the batch transcription work.")
