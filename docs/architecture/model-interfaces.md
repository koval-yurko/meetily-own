# Model interfaces: what Meetily needs from external STT and LLM services

Status: sections 2–9 implemented (LLM in Phase 3, STT in Phase 4).
Date: 2026-12-06, services fixed and tested 2026-12-08.
Related: [System Design section 9](system-design.md#9-external-stt-and-llm-no-local-models), [refactor plan](refactor-plan.md).

The target app runs no models. It uses 2 external services, both chosen by the owner:

| Service | Used for | API |
| --- | --- | --- |
| **STT-B Whisper turbo** (`whisper-turbo-diar`; earlier `whisper-large-v3-turbo`, speakers with Pyannote) | Live transcript | WebSocket `wss://<gateway>/modal/v1/listen` (Deepgram-style messages) |
| same service, same gateway and API key | File import, re-transcription, retry after a failure | OpenAI-compatible `POST /v1/audio/transcriptions` |
| **Own LLM endpoint** (`CLAUDE_OCP_URL`) | Summaries | OpenAI-compatible `POST /v1/chat/completions` |

STT spec: [API page](https://storage.googleapis.com/custom-models-inference-ui/api.html?api=stt-b-whisper-turbo-fastapi); OpenAPI JSON: `https://storage.googleapis.com/custom-models-inference-ui/api/stt-b-whisper-turbo-fastapi.json` (OpenAPI 3.0.3, "STT-B Whisper turbo + speakers").

Test results are in [section 10](#10-test-results-2026-12-08).

This document defines each interface twice:

1. **Internal interface:** the Python types that the rest of the sidecar uses. Only the adapters know a service.
2. **External contract:** what the service offers, and how the adapter uses it.

Rules:
- Service-specific JSON is used only inside `services/stt/adapters/` and `services/llm/adapters/`.
- An adapter converts service errors to the error kinds in [section 5](#5-errors).
- No interface downloads or loads a model.

---

## 1. Audio from Rust to the sidecar (`WS /transcribe`)

This is the internal link that feeds the live STT. It replaces the in-process call to `TranscriptionProvider::transcribe` (`frontend/src-tauri/src/audio/transcription/provider.rs`).

Connection: `ws://127.0.0.1:<port>/transcribe` with the header `Authorization: Bearer <token>`. There is 1 connection for each recording.

Messages from Rust to the sidecar:

| Message | Form | Fields |
| --- | --- | --- |
| `start` | JSON text frame | `meeting_id`, `language` (or `null` for auto), `sample_rate` = 16000, `channels` = 1, `format` = `"f32le"` |
| speech chunk | 2 frames: JSON `{"type":"chunk","seq":n,"audio_start_time":s,"audio_end_time":e,"speech_end":b}`, then 1 binary frame | Binary: little-endian f32 samples, 16 kHz mono. `audio_start_time`/`audio_end_time` are seconds from the recording start, from the VAD. `speech_end` is `true` on the last chunk of a VAD speech segment |
| `end` | JSON text frame | No fields. Rust sends it after it drains the VAD channel on stop |

Messages from the sidecar to Rust:

| Message | Fields | Rust action |
| --- | --- | --- |
| `segment` | `text`, `is_partial`, `confidence` (0–1, or `null`), `audio_start_time`, `audio_end_time`, `sequence_id` | Emits the Tauri event `transcript-update` with the same 10 fields as today (`TranscriptUpdate` in `audio/transcription/worker.rs`): `text`, `timestamp`, `source`, `sequence_id`, `chunk_start_time`, `is_partial`, `confidence`, `audio_start_time`, `audio_end_time`, `duration`. A final segment replaces the partial with the same `sequence_id` |
| `error` | `kind` (section 5), `message` (no meeting content) | Shows "Transcription unavailable". The recording continues |
| `closed` | `segments` (count) | Sent after the last final segment that follows `end`. Rust completes the stop |

**Time mapping:** the sidecar sends only VAD speech to the STT service, so the connection time of the service ("seconds from the start of the connection") is not the recording time. The sidecar keeps 1 row for each chunk: `(connection_offset, audio_start_time)`. It converts each result time with this table before it sends the segment to Rust. A result that spans 2 chunks gets the start of the first chunk and the end of the last. After a reconnect (section 2.2), the table restarts at offset 0.

Implemented in Phase 4: `python-backend/src/meetily_backend/transcribe.py` (the route) and `stt.py` (`TimeMap`, `ListenStream`); Rust side `frontend/src-tauri/src/audio/transcription/bridge.rs`. Each VAD chunk is 1 whole speech segment, so Rust always sends `speech_end: true`. Rust forwards only final segments: the recording screen keeps 1 entry per `sequence_id` and ignores later updates of it. Errors reach the UI as the Tauri event `transcription-unavailable` (not `transcription-error`, which stops a recording); the recording continues. Rust waits up to 30 s for `closed` after `end`.

---

## 2. Live STT

### 2.1 Internal interface

```python
class StreamingSTT(Protocol):
    async def open(self, cfg: SttStreamConfig) -> "SttStream": ...

class SttStream(Protocol):
    async def send_audio(self, pcm16: bytes, start_s: float) -> None: ...  # 16-bit LE PCM, 16 kHz mono; start_s = recording time
    async def finalize(self) -> None: ...                   # make the open audio final (at a VAD speech end)
    def results(self) -> AsyncIterator["SttResult"]: ...    # partial and final results, in order
    async def finish(self) -> None: ...   # flush: all final text, then the iterator ends
    async def abort(self) -> None: ...

@dataclass
class SttResult:
    text: str
    is_final: bool
    start_s: float             # recording time: the stream maps the connection time with its time table (section 1)
    end_s: float
    confidence: float | None
    language: str | None
    speaker: str | None = None       # section 2.3: "Speaker N", the same for 1 voice in the whole recording
    speaker_name: str | None = None  # section 2.3: the speaker library name of that voice, once matched

@dataclass
class SttStreamConfig:
    base_url: str              # STT_BASE_URL (the gateway); the adapter uses wss://<host>[/<prefix>]/v1/listen
    api_key: str               # STT_STREAM_API_KEY, same key as batch
    language: str | None       # None -> "multi" (auto-detect)
```

### 2.2 External contract: `GET /v1/listen` (WebSocket)

```
wss://stt-b.kovalchuk.win/v1/listen
    ?language=en|uk|…|multi        # default multi = auto-detect
    &interim_results=true          # false = only finals
    &encoding=linear16             # only value
    &sample_rate=16000             # only value
    &channels=1                    # only value
Authorization: Bearer <STT_STREAM_API_KEY>   # or x-api-key: <key>, or Authorization: Token <key> (Deepgram form)
```

- Server: the same gateway and the same API key as the batch API. The gateway closes every connection at 3,600 s (code 1006), so the adapter treats every close as a drop and connects again.

Client to server:

| Frame | Meaning |
| --- | --- |
| Binary | 16-bit little-endian PCM, 16 kHz, mono, any frame size (for example 100 ms = 3,200 bytes). The adapter converts the f32 chunks from Rust |
| `{"type":"Finalize"}` | Make the open audio final now. The adapter sends it when a chunk has `speech_end = true` |
| `{"type":"CloseStream"}` | Make all audio final, send `Metadata`, close with code 1000. Sent on `end` |
| `{"type":"KeepAlive"}` | No effect. The adapter sends it every 5 s while no speech arrives, so the connection stays open |

Server to client (JSON text frames):

| Message | Fields | Adapter action |
| --- | --- | --- |
| `{"type":"Status","state":"ready"}` | — | Models are loaded. Send audio only after it; queue chunks before it |
| `Results` | `is_final`, `speech_final`, `from_finalize`, `start`, `duration`, `channel.alternatives[0]` with `transcript`, `confidence`, `language`, `words[]` (`word`, `punctuated_word`, `start`, `end`) | A partial about every 1 s (`is_final: false`), then the final that replaces it. A final comes after `Finalize`, after a pause, or after 12 s of speech. Times are seconds from the connection start. `end_s = start + duration` |
| `Metadata` | `request_id`, `created`, `duration`, `channels` | After `CloseStream`, just before the close |
| `{"type":"Reconnect"}` | — | After 3,540 s, with the finals sent first. Open a new connection and continue; reset the time table |

Close codes: `1000` after `CloseStream`; `4400` bad query parameter (`bad_request`); `1013` models still loading (`warming`, retry after a few seconds); `1011` a decode failed (`transient`).

Cost and load: the first connection after an idle time starts a GPU container (1 to 4 minutes); the upgrade waits during the start, and after 280 s without an answer it gets HTTP `429` (retry in 30 s). The adapter calls `GET /health` (gateway, section 3.2) when a recording starts, to wake it. A live session uses the GPU for its whole length (L4, about $0.80 per hour). While a live session decodes, file jobs on the same service wait (live first).

The adapter handles drops: on a close other than 1000, it opens a new connection and continues with the next chunk, and it reports a `transient` error once. Chunks sent while the connection was down are kept in a queue of up to 60 s. Older chunks are dropped and marked as a gap, so that re-transcription can fill them later from the saved recording.

Phase 4 implementation details: because 1 stream can span several connections, the stream (not the session) owns the time table, and `send_audio` takes the recording time of the chunk. Audio that got no final on a connection that closed (a drop, or audio sent after `Reconnect` arrived) is sent again first on the next connection; a `CloseStream` that went to a closing connection is sent again too. On stop, the adapter does not wait for a new connection, and it waits at most 15 s for the close (a connection that is still opening during a cold start is dropped); what is left is filled by re-transcription. The first dropped speech (gap) and a stop timeout are reported as errors, so the app shows "Transcription unavailable" and offers re-transcription after stop.


### 2.3 Speakers: `GET /v1/listen/speakers` (WebSocket) and the speaker library

The app records live meetings through `/v1/listen/speakers` (STT-B image `0.3.2` or later). It is the protocol of section 2.2, plus a speaker for each word (contract: `infra/api/live-listen.yaml` in the model repository):

- Each word of a `Results` has `speaker`, an integer from 0 in order of first speech (up to 8 speakers). The adapter splits a final into 1 line per run of words of 1 speaker. Partials keep 1 line and no speaker (the app does not show partials).
- `Status` has `session` and `resumed`. The adapter sends `session=<id>` on every new connection (after a drop or `Reconnect`), so the speaker numbers continue (`resumed: true`). When the service lost the session (`resumed: false`: 10 minutes passed or the model restarted), the numbers start again. The adapter then gives the new numbers new labels, so 2 people never share 1 label; the user joins them in Name Speakers.
- The adapter maps the service numbers to "Speaker 1", "Speaker 2", ... in order of first speech in the recording.

Names from the speaker library (the STT API of the same gateway; these routes take the key as `x-api-key`, not as `Authorization: Bearer`):

1. At the first connection of a session, the adapter calls `POST {STT_BASE_URL}/v1beta/speakers/known` (body `{}`: all speakers with samples) and `GET {STT_BASE_URL}/v1beta/speakers` (id to name), once per recording.
2. It sends `{"type": "Configure", "known_speakers": [...], "embedding_model": "..."}` right after `Status`. A resumed session keeps its library, so the adapter does not send it again.
3. The service sends `{"type": "SpeakerMatch", "speaker": n, "known": "<id>" | null, "similarity": x}` when a speaker with 10 s or more of speech matches a library speaker, or loses the match. Later lines of that speaker carry the library name (`speaker_name`).
4. When the library calls fail, the recording goes on: the speakers stay numbers, and only the log has the error kind.

`known_speakers` holds voice vectors (biometric data). The adapter keeps it in memory for the recording only. It never saves or logs it.

The user fills the library from a meeting, and changes it in Settings → Speakers. The frontend calls only the sidecar; the sidecar forwards to the STT service with the key ([speaker_library.py](../../python-backend/src/meetily_backend/speaker_library.py)). The target service is `stt-a-qwen3-asr-diar` (the `.env` service). Its library has no `/v1beta/uploads` and no `file_id`, so the app does not use the upload flow of the STT-B spec:

| Sidecar route | STT service route | Use |
| --- | --- | --- |
| `GET /speaker-library` | `GET /v1beta/speakers` | Speakers and their samples (`id`, `speaker_id`, `seconds`, `created`) for Settings → Speakers |
| `PUT /speaker-library/{id}` `{"name"}` | `PUT /v1beta/speakers/{id}` | Rename a speaker (1–40 characters after trim) |
| `DELETE /speaker-library/{id}` | `DELETE /v1beta/speakers/{id}` | Delete a speaker and its samples |
| `DELETE /speaker-library/{id}/samples/{sid}` | `DELETE /v1beta/speakers/{id}/samples/{sid}` | Remove a sample |
| `GET /speaker-library/{id}/samples/{sid}/audio` | `GET /v1beta/speakers/{id}/samples/{sid}/audio` | The sample as WAV bytes, played from a `blob:` URL |
| `POST /meetings/{id}/speakers/library` `{"labels","start","end","name"}` | `GET /v1beta/speakers`, `POST /v1beta/speakers`, `POST /v1beta/speakers/{id}/samples` | Save to library in Name Speakers |

Save to library: the sidecar cuts the chunk (1–30 s of the speaker's lines) from the meeting audio as a 16 kHz mono WAV clip. It sends the clip as the raw body of `POST /v1beta/speakers/{id}/samples` (`content-type: audio/wav`; at most 961 044 bytes). It uses the library speaker with the same name (case does not matter), or makes a new one. A speaker has at most 10 samples. Only the clip leaves the Mac, never the meeting recording. The meeting then gets the name in `meetings.speaker_names`.

Saving (`POST /meetings`): each segment can carry `speaker` and `speaker_name`. A segment that is at least half in the microphone activity is still "Me". The last library name of each label goes to `meetings.speaker_names`, so it names the earlier lines of that voice too, and Name Speakers can change it.

Known limit: Rust keeps its own copy of the live lines (`get_transcript_history`, `transcripts.json`) without speakers. The transcript after a page reload during a recording therefore has no live speakers for the lines before the reload.
---

## 3. Batch STT

### 3.1 Internal interface

```python
class BatchSTT(Protocol):
    async def transcribe_file(self, path: Path, cfg: SttBatchConfig) -> list["SttSegment"]: ...
    # Section 3.3: 1 chunk of a recording over 2 hours with speakers; carry = known speakers of the chunk before
    async def transcribe_chunk(self, path: Path, cfg: SttBatchConfig, carry: dict | None) -> tuple[list["SttSegment"], dict]: ...

@dataclass
class SttSegment:
    text: str
    start_s: float             # seconds from the file start
    end_s: float
    confidence: float | None   # the batch API gives none (avg_logprob is 0.0)
    speaker: str | None        # only with diarize=true

@dataclass
class SttBatchConfig:
    base_url: str              # STT_BASE_URL (gateway)
    api_key: str               # STT_STREAM_API_KEY
    language: str | None       # None = auto-detect
    diarize: bool = False      # STT_DIARIZE
```

### 3.2 External contract (OpenAI-compatible, through the gateway)

```
POST {STT_BASE_URL}/v1/audio/transcriptions
Authorization: Bearer <STT_STREAM_API_KEY>      # or: x-api-key: <key>
Content-Type: multipart/form-data

file=<audio>                      # required; any format ffmpeg reads; the sidecar sends 16 kHz mono Ogg Opus (20 kbit/s)
model=whisper-1                   # any value, not checked (1 model per service)
language=<ISO 639-1>              # optional; leave out to detect; an unknown code gives 400
response_format=verbose_json      # default json returns only text
timestamp_granularities[]=segment # "word" also adds words[]
diarize=false                     # extension; true adds `speaker` to each segment and costs GPU time
```

Response (`verbose_json`): `task`, `language`, `duration` (s), `text`, `segments[]` with `id`, `start`, `end`, `text` (the other OpenAI fields are zeros). With `timestamp_granularities[]=word`: `words[]` with `word`, `start`, `end`.

Segments: a new segment starts at a pause of 0.8 s or more, at a sentence end after 2 s, at a speaker change (with `diarize=true`), or before it grows past 30 s.

| Item | Value |
| --- | --- |
| File size | At most 25 MB (2 h of 16 kHz mono Opus at 20 kbit/s is about 18 MB; 10 min of 16-bit WAV is already 19.2 MB) |
| Audio length | At most 2 hours per request (STT-B image `0.2.5`; 30 minutes before) |
| Concurrency | 1 request at a time per container; waits while a live session decodes |
| Warm speed | About 20–40 s for 10 minutes of audio; 40 minutes took 145 s (2026-12-15) |
| Cold start | 2–4 minutes. Call `GET {STT_BASE_URL}/health` first (`200 {"status":"ok"}` warm; `503` loading, retry after 30 s). Containers scale to 0 after about 5 minutes idle |
| Errors | `400` bad audio, language or size (`{"error":{"message","type","code","param"}}`); `401` bad key; `429` the GPU platform starts (retry after 30 s); `503` models still load (retry after 30 s) |

Import and re-transcription (`transcription_jobs.py`): the sidecar converts the audio with the shared `ffmpeg` to 16 kHz mono Opus (20 kbit/s) in parts of 2 hours or less, cut at fixed 2-hour marks. A recording of up to 2 hours is 1 request, so the diarization hears all voices together and each person gets 1 label in the whole recording. The sidecar adds each part's start time to its segment times and numbers the gateway labels (`spk_1`, ...) as "Speaker 1", "Speaker 2", ... in order of appearance.

A recording over 2 hours with speakers on uses section 3.3, so the labels stay the same in all parts. With speakers on and a library that is not empty, every recording uses section 3.3 too, so the voices are matched to the library. Without speakers, the parts go to this route one by one.

On the target service (`stt-a-qwen3-asr-diar`), a proxy in front of the service cuts long requests after about 126 s (HTTP `524`). So the parts of 2 hours are a limit of the protocol, not what this service delivers today.

Measured on 2026-12-15 (synthetic 40-minute meeting, 5 voices): 1 request gave 5 labels and 99.3 % of the speech time on the right label. The old 10-minute parts gave 20 labels and 29.7 %.

### 3.3 Chunks of a recording over 2 hours: `POST /v1beta/interactions`

The proxy timeout of section 3.2 applies to these chunks too.

The OpenAI route has no option to keep speakers across requests. For a recording over 2 hours with speakers on, the sidecar sends the parts in order to this route (STT-B image `0.2.5` or later; STT-B README, "Long recordings in chunks"):

```
POST {STT_BASE_URL}/v1beta/interactions
Authorization: Bearer <STT_STREAM_API_KEY>
Content-Type: application/json

{"input": [{"type": "audio", "data": "<base64 of the part, at most 20 MB>"}],
 "generation_config": {"transcription_config": {
   "mode": {"type": "verbatim", "diarization_mode": "speaker", "timestamp_granularities": ["word"]},
   "language_codes": ["<ISO 639-1>"],          # left out to detect
   "speaker_vectors": true,
   "known_speakers": [...], "embedding_model": "..."}}}   # from the answer of the part before; left out for part 1
```

Answer: `steps[0].content[0].annotations[]` with 1 `word_info` per word (`text`, `speaker`, `start_offset`/`end_offset` such as `"12.340s"`), `speakers` (label, ID and voice vectors of each speaker) and `setup.diarization` (the embedding model). The next part sends `speakers` back unchanged as `known_speakers`, with `embedding_model` = `setup.diarization`, so `spk_1` is the same person in all parts. The sidecar joins the words to lines as the OpenAI route does: a new line at a speaker change, at a pause of 0.8 s or more, or before a line grows past 30 s.

- The parts must go one after the other: each part needs the speakers of the part before.
- Voice vectors are biometric data. The sidecar keeps them in memory for the job only. It does not save or log them.
- Each part matches the voices again, so a wrong match is possible at each part. On the 40-minute test, 20-minute chunks gave 97.1 % against 98.7 % for 1 request on this route.

Speaker library (imports and re-transcriptions with speakers on):

1. Before the first part, the sidecar gets the library as live does (section 2.3: `POST /v1beta/speakers/known` and `GET /v1beta/speakers`).
2. When the library has speakers, every part goes to this route, also for a recording of 2 hours or less. Part 1 sends the `/known` list as `known_speakers` and its `embedding_model`. The parts use 16 kbit/s Opus (not 20 kbit/s), because the voice vectors go in the same request.
3. A word of a library voice has the label `known:<id>`. The sidecar numbers it as any other label ("Speaker N") and writes the library name of that label to `meetings.speaker_names`.
4. When the library is unreachable or malformed, or the service refuses it (`400` on part 1), the job goes on without the library on the normal path. The speakers stay numbers, and only the log has the error kind.

Tested on `stt-a-qwen3-asr-diar` on 2026-12-17 ([research note, section 4](../research/speaker-library.md#4-open-questions-test-on-the-real-gateway-before-the-build)): the `/known` list matched the library voice with similarity 0.963 (the other voice 0.136). The proxy in front of this service cut a request after about 126 s (HTTP `524`). Two points were measured: an 11.2-minute file passed in about 45 s, and a 33.6-minute file got HTTP `524` after about 126 s, on both batch routes (`/v1/audio/transcriptions` and `/v1beta/interactions`). Where the limit lies between them was not measured.

Not used by the app: `/predict`, file storage and scoring endpoints (`/v1beta/uploads`, `/v1beta/files`, `/v1beta/scores`).

---

## 4. LLM

### 4.1 Internal interface

```python
class LLM(Protocol):
    async def complete(self, req: "LlmRequest") -> "LlmResult": ...
    def stream(self, req: "LlmRequest") -> AsyncIterator[str]: ...   # text deltas, for SSE progress

@dataclass
class LlmRequest:
    system: str
    messages: list[dict]        # [{"role": "user" | "assistant", "content": str}]
    max_tokens: int
    temperature: float = 0.2

@dataclass
class LlmResult:
    text: str
    input_tokens: int | None    # the own endpoint reports 0; treat 0 as unknown
    output_tokens: int | None
    finish_reason: Literal["stop", "length", "other"]
```

### 4.2 External contract

```
POST {CLAUDE_OCP_URL}/chat/completions          # CLAUDE_OCP_URL already ends with /v1
Authorization: Bearer <CLAUDE_OCP_KEY>
Content-Type: application/json

{"model": "<CLAUDE_OCP_MODEL>", "max_tokens": n, "temperature": t, "stream": false,
 "messages": [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}]}
```

Response: OpenAI chat completion (`choices[0].message.content`, `choices[0].finish_reason`, `usage`).

Facts checked on 2026-12-08:
- Only the OpenAI-compatible API exists. `POST /v1/messages` (Anthropic shape) returns `404`; `x-api-key` authentication returns `403`. Use `Authorization: Bearer`.
- `GET /v1/models` lists the Claude models, for example `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-2`.
- `usage` reports `0` for all token counts.
- `stream: true` (tested 2026-12-11): the endpoint answers `200 text/event-stream` with OpenAI chunks, but the whole text comes in 1 delta at the end. The summary job therefore reports progress per step (chunk, combine, report, translation). The adapter falls back to plain completions when an endpoint refuses `stream: true` with `400`.

Implemented in `python-backend/src/meetily_backend/llm.py` (Phase 3; the Rust `summary/llm_client.rs` is deleted). It sends `max_tokens`, `temperature` and `top_p` only when they are set.

Context size: the summary service splits long transcripts into chunks. Today the chunk size comes from the model's context size minus 300 tokens (`summary/service.rs`). The target keeps this rule, with the context size from `CLAUDE_OCP_CONTEXT_TOKENS` or the settings (default 100 000 tokens for the Claude models). `finish_reason = "length"` on a chunk makes the job retry it once with a smaller chunk.

---

## 5. Errors

Every adapter returns these error kinds and never raw service errors:

| Kind | Examples | App behavior |
| --- | --- | --- |
| `auth` | 401, 403, wrong key or Modal token | Stop. Show "Check the API key in Settings". No retry |
| `warming` | STT `429`/`503` (batch), close `1013` (live) while the GPU container starts | Show "Transcription service is starting". Retry every 30 s (live: every 5 s), up to 5 minutes. Chunks wait in the queue |
| `rate_limit` | LLM `429` | Retry with backoff (1 s, 2 s, 4 s; max 3), then fail the job |
| `transient` | 5xx, close `1011`, connection reset, DNS failure | Same retry as `rate_limit`. Live: reconnect (section 2.2) |
| `timeout` | No reply within the limit (section 6) | Like `transient` |
| `bad_request` | 400, close `4400`: audio does not decode, unknown language, file too large | Stop. Show the reason. No retry |
| `quota` | Account out of credit | Stop. Show "Provider quota exceeded" |

Logs record the kind, the service name, the HTTP status or close code and the time. They never record audio, transcript text, prompts or keys.

---

## 6. Timeouts

| Call | Timeout |
| --- | --- |
| STT `GET /health` (wake) | 300 s (the gateway deadline) |
| Live: WebSocket upgrade (may include a cold start) | 300 s |
| Live: no `Results` while speech is sent | 15 s, then `timeout` |
| Live: `CloseStream` to close on stop | 10 s, then close and offer re-transcription |
| Batch, each request (up to 2 hours of audio) | 1800 s (the gateway deadline; 2 hours take about 7 minutes of GPU time, plus a cold start) |
| LLM request | 120 s (non-streaming), 30 s without a delta (streaming) |
| "Test connection" in Settings | 10 s, or 300 s for STT when the service is cold |

---

## 7. Settings

Stored by `services/providers`. URLs and names go in the `settings` table. Keys go in the macOS keychain (service name `work.kovalchuk.yurii.meetily-own-preview`).

| Setting | Live STT | Batch STT | LLM |
| --- | --- | --- | --- |
| URL | `STT_BASE_URL` (gateway; `wss://` + `/v1/listen`) | `STT_BASE_URL` (gateway) | `CLAUDE_OCP_URL` |
| Credentials | API key (keychain), shared with batch | API key (keychain) | API key (keychain) |
| Model | — (1 model per service) | — | Yes (from `GET /v1/models`) |
| Language | `auto` (→ `multi`) or a Whisper code | Same | Summary language (existing setting) |
| Speakers | — | `diarize` on/off (off by default: it costs GPU time) | — |
| Context size | — | — | Optional |

"Test connection" calls:
- Live STT: open `/v1/listen`, wait for `Status ready`, send 1 s of silence, then `CloseStream` and expect `Metadata`.
- Batch STT: `GET /health`, then a 1 s silent WAV.
- LLM: `GET /v1/models`, then a 1-token prompt.

Each test reports `ok`, `warming` or an error kind from section 5.

---

## 8. Test doubles

There are no local models, so tests and the [verify-meetily skill](../../.claude/skills/verify-meetily/SKILL.md) need stand-ins for the services:

- `python-backend/tests/fakes/fake_stt_server.py`: a small server with `GET /health`, the `/v1/listen/speakers` WebSocket and the speaker library routes (section 2.3: 2 voices per final, sessions that resume or not, 1 library speaker "Anna"), `POST /v1/audio/transcriptions` (section 3.2, WAV or Ogg Opus), `POST /v1beta/interactions` (section 3.3: 2 voices that swap order in each chunk, so a test sees when the known speakers are not sent back) and the `/v1/listen` WebSocket (section 2.2: `Status`, partial and final `Results`, `Finalize`, `CloseStream`, `Metadata`, `Reconnect`, close codes). It can simulate a cold start and a dropped connection. It returns fixed text for known synthetic audio (made with `say`).
- `python-backend/tests/fakes/fake_llm_server.py`: an OpenAI-compatible `/v1/models` and `/v1/chat/completions` that returns a fixed summary.
- Contract tests run each adapter against the fakes.

These fakes sit exactly at the production boundary, the external service. Everything inside the app runs for real.

---

## 9. Local `.env` variables

For local development and tests, the keys and URLs come from a `.env` file in the repository root. Copy [`.env.example`](../../.env.example) to `.env` and fill it in. `.env` is git-ignored; never commit it.

Rules:
- Only debug builds, `uv run` dev mode and the test suite read these variables. Release builds ignore them and use the Settings values and the keychain.
- When a variable is set, it overrides the matching setting from [section 7](#7-settings). An empty variable counts as not set.
- The sidecar logs which source it uses (`env` or `settings`) for each service, never the value.

| Variable | Used by | Value |
| --- | --- | --- |
| `STT_STREAM_API_KEY` | Live STT, batch STT, `/health` | Gateway API key, sent as `Authorization: Bearer` |
| `STT_BASE_URL` | Live STT, batch STT, `/health` | `https://stt-b.kovalchuk.win` (default; the earlier gateway was `https://stt-b-whisper-turbo-fastapi-727725416031.europe-west1.gateway.dev/modal`). Live uses the same host with `wss://` and `/v1/listen` |
| `STT_LANGUAGE` | Both STT | Empty for auto-detect (`multi` live), or a code such as `en`, `uk` |
| `STT_DIARIZE` | Batch STT | `false` (default) or `true` |
| `CLAUDE_OCP_URL` | LLM | Base URL of the own endpoint, ending with `/v1` |
| `CLAUDE_OCP_KEY` | LLM | API key, sent as `Authorization: Bearer` |
| `CLAUDE_OCP_MODEL` | LLM | A model id from `GET /v1/models`, for example `claude-sonnet-5-5` |
| `CLAUDE_OCP_CONTEXT_TOKENS` | LLM | Optional context size for chunking |

---

## 10. Test results (2026-12-08)

Run from the dev Mac with the owner's `.env`. The keys were not printed.

| Check | Result |
| --- | --- |
| STT `GET /health` (gateway) with `Authorization: Bearer $STT_STREAM_API_KEY` | `200 {"status":"ok"}` |
| STT `GET /health` without a key | `401`, `invalid_api_key` |
| STT `POST /v1/audio/transcriptions`, 4.9 s synthetic English speech (`say`), 16 kHz mono WAV, `verbose_json`, `language=en` | `200` in 2.6 s (warm). Text exactly as spoken; 2 segments `0.0–2.8 s` and `3.14–4.58 s`; `language` `en`; `duration` 4.917 |
| STT `/v1/listen` WebSocket on the gateway, `Authorization: Bearer $STT_STREAM_API_KEY`, `language=en`, the same 4.9 s speech sent in real time as 100 ms PCM16 frames | Connected in 0.7 s (warm), `Status ready` at once. Partials at 1.9, 3.2 and 4.4 s after the audio start; the final ("…ship on Friday.", `confidence` 1.0, `language` `en`, `start` 0.0, `duration` 4.917) 0.6 s after `Finalize`. `Metadata` after `CloseStream`, close code `1000` |
| Batch and `/health` on the new gateway host | `200` (batch 1.7 s for the 4.9 s file) |
| New default host `https://stt-b.kovalchuk.win` (2026-12-16, Bearer key) | `/health`, batch (with and without `diarize`), `/v1beta/interactions` and live `/v1/listen` and `/v1/listen/speakers` give correct text and speakers. `/v1beta/speakers` gives `404`: live speakers stay numbers, with no library names |
| The old gateway host `…9ab8x8pr.ew.gateway.dev` | Batch and `/health` worked; `/v1/listen` gives `404`. Use only the new host from the spec |
| LLM `GET {CLAUDE_OCP_URL}/models` with Bearer | `200`, Claude model list |
| LLM `POST {CLAUDE_OCP_URL}/chat/completions`, `claude-haiku-5-5` | `200`, answer text, `finish_reason` `stop`, `usage` all 0 |
| LLM `POST {CLAUDE_OCP_URL}/messages` (Anthropic shape) | `404` (not offered) |
