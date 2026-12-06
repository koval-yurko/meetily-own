# Model interfaces: what Meetily needs from external STT and LLM services

Status: proposal. No application code changed.
Date: 2026-12-06.
Related: [System Design section 9](system-design.md#9-external-stt-and-llm-no-local-models), [refactor plan](refactor-plan.md).

The target app runs no models. It uses 3 external interfaces:

| Interface | Used for | Protocol |
| --- | --- | --- |
| Streaming STT | Live transcript while recording | WebSocket |
| Batch STT | File import, re-transcription, retry after a failure | OpenAI-compatible `POST /v1/audio/transcriptions` |
| LLM | Summaries | OpenAI-compatible `POST /v1/chat/completions`, or Anthropic `POST /v1/messages` |

This document defines each interface twice:

1. **Internal interface:** the Python types that the rest of the sidecar uses. Only the adapters know a vendor.
2. **External contract:** what a service must offer so that an adapter can use it. A vendor that cannot meet the contract cannot be used.

Rules:
- Vendor SDKs and vendor JSON are used only inside `services/stt/adapters/` and `services/llm/adapters/`.
- An adapter converts vendor errors to the error kinds in [section 5](#5-errors).
- No interface downloads or loads a model.

---

## 1. Audio from Rust to the sidecar (`WS /transcribe`)

This is the internal link that feeds the streaming STT. It replaces the in-process call to `TranscriptionProvider::transcribe` (`frontend/src-tauri/src/audio/transcription/provider.rs`).

Connection: `ws://127.0.0.1:<port>/transcribe` with the header `Authorization: Bearer <token>`. There is 1 connection for each recording.

Messages from Rust to the sidecar:

| Message | Form | Fields |
| --- | --- | --- |
| `start` | JSON text frame | `meeting_id`, `language` (or `null` for auto), `sample_rate` = 16000, `channels` = 1, `format` = `"f32le"` |
| speech chunk | 2 frames: JSON `{"type":"chunk","seq":n,"audio_start_time":s,"audio_end_time":e}`, then 1 binary frame | Binary: little-endian f32 samples, 16 kHz mono. `audio_start_time`/`audio_end_time` are seconds from the recording start, from the VAD |
| `end` | JSON text frame | No fields. Rust sends it after it drains the VAD channel on stop |

Messages from the sidecar to Rust:

| Message | Fields | Rust action |
| --- | --- | --- |
| `segment` | `text`, `is_partial`, `confidence` (0–1, or `null`), `audio_start_time`, `audio_end_time`, `sequence_id` | Emits the Tauri event `transcript-update` with the same 10 fields as today (`TranscriptUpdate` in `audio/transcription/worker.rs`): `text`, `timestamp`, `source`, `sequence_id`, `chunk_start_time`, `is_partial`, `confidence`, `audio_start_time`, `audio_end_time`, `duration` |
| `error` | `kind` (section 5), `message` (no meeting content) | Shows "Transcription unavailable". The recording continues |
| `closed` | `segments` (count) | Sent after the last final segment that follows `end`. Rust completes the stop |

**Time mapping:** the sidecar sends only speech chunks to the STT service. So the stream time of the service is not the recording time. The sidecar keeps 1 row for each chunk: `(stream_offset, audio_start_time)`. It converts each segment time with this table before it sends the segment to Rust. A segment that spans 2 chunks gets the start of the first chunk and the end of the last.

---

## 2. Streaming STT

### 2.1 Internal interface

```python
class StreamingSTT(Protocol):
    async def open(self, cfg: SttStreamConfig) -> "SttStream": ...

class SttStream(Protocol):
    async def send_audio(self, pcm: bytes, stream_offset_s: float) -> None: ...   # 16 kHz mono, adapter's wire format
    def results(self) -> AsyncIterator["SttResult"]: ...                          # partial and final results, in order
    async def finish(self) -> None: ...   # flush: the service returns all final text, then the iterator ends
    async def abort(self) -> None: ...

@dataclass
class SttResult:
    text: str
    is_final: bool
    start_s: float             # stream time; the session maps it to recording time (section 1)
    end_s: float
    confidence: float | None
    language: str | None

@dataclass
class SttStreamConfig:
    url: str
    api_key: str
    model: str | None
    language: str | None       # None = auto-detect, if the vendor supports it
    sample_rate: int = 16000
```

### 2.2 External contract

A streaming STT service must provide all of these:

| Need | Why |
| --- | --- |
| WebSocket (`wss://`) with authentication by header or query token | Live audio in, text out on 1 connection |
| Input: 16 kHz mono PCM, 16-bit or 32-bit float. The adapter converts f32 to 16-bit if needed | The VAD output is 16 kHz mono f32 (`audio/vad.rs`) |
| Partial results, and final results that replace them | Live view (`is_partial`) and the saved transcript |
| Start and end times for each final result | Playback sync uses `audio_start_time` / `audio_end_time` |
| An explicit end-of-stream message that flushes the last final results | The stop flow must not lose the last sentence |
| Language selection, ideally with auto-detect | The app has a language setting |
| Time to first final result about 1 s or less for a 3 s phrase | The live transcript must stay usable |

Good to have: a confidence value for each result, diarization (speaker labels), keep-alive or a time limit of 1 hour or more for each connection.

The adapter handles reconnects. If the connection drops, the adapter opens a new one and continues with the next chunk, and it reports a `transient` error once. Chunks sent while the connection was down are kept in a queue of up to 60 s. Chunks beyond that are dropped and marked as a gap, so that re-transcription can fill them later.

---

## 3. Batch STT

### 3.1 Internal interface

```python
class BatchSTT(Protocol):
    async def transcribe_file(self, path: Path, cfg: SttBatchConfig) -> list["SttSegment"]: ...

@dataclass
class SttSegment:
    text: str
    start_s: float             # seconds from the file start
    end_s: float
    confidence: float | None
```

### 3.2 External contract (OpenAI-compatible)

```
POST {base_url}/v1/audio/transcriptions
Authorization: Bearer <api_key>
Content-Type: multipart/form-data

file=<audio>                     # the sidecar sends 16 kHz mono FLAC or WAV, made with the shared ffmpeg
model=<model>
language=<code>                  # omitted for auto-detect
response_format=verbose_json
timestamp_granularities[]=segment
```

The response must hold `segments[]` with `start`, `end` and `text`. A service that returns only `text` without segments cannot be used, because the meeting view needs segment times.

Large files: many services limit the upload size (OpenAI: 25 MB). The sidecar splits the audio with `ffmpeg` into parts of 10 minutes or less, at silence when possible. It sends the parts in order and adds each part's start time to its segment times.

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
    response_format: Literal["text", "json"] = "text"

@dataclass
class LlmResult:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: Literal["stop", "length", "other"]
```

### 4.2 External contracts

| Provider type | Request | Notes |
| --- | --- | --- |
| OpenAI-compatible (OpenAI, Groq, OpenRouter, Ollama or vLLM on another host, custom) | `POST {base_url}/v1/chat/completions` with `model`, `messages` (system message first), `max_tokens`, `temperature`, `stream` | The current Rust code already builds this body (`build_openai_compat_chat_body` in `summary/llm_client.rs`). Port its options |
| Anthropic | `POST https://api.anthropic.com/v1/messages` with headers `x-api-key` and `anthropic-version`; `system` is a top-level field | Map `stop_reason` `max_tokens` to `length` |

Context size: the summary service splits long transcripts into chunks. Today the chunk size comes from the model's context size minus 300 tokens (`summary/service.rs`). The target keeps this rule, with the context size from the provider settings (default 8 000 tokens when unknown). `finish_reason = "length"` on a chunk makes the job retry it once with a smaller chunk.

---

## 5. Errors

Every adapter returns these error kinds and never raw vendor errors:

| Kind | Examples | App behavior |
| --- | --- | --- |
| `auth` | 401, 403, wrong key | Stop. Show "Check the API key in Settings". No retry |
| `rate_limit` | 429 | Retry with backoff (1 s, 2 s, 4 s; max 3), then fail the job |
| `transient` | 5xx, connection reset, DNS failure | Same retry as `rate_limit`. Streaming: reconnect (section 2.2) |
| `timeout` | No reply within the limit (section 6) | Like `transient` |
| `bad_request` | 400, unsupported language or format | Stop. Show the reason. No retry |
| `quota` | Account out of credit | Stop. Show "Provider quota exceeded" |

Logs record the kind, the provider name, the HTTP status and the time. They never record audio, transcript text, prompts or keys.

---

## 6. Timeouts

| Call | Timeout |
| --- | --- |
| Streaming STT connect | 10 s |
| Streaming STT: no result while speech is sent | 15 s, then `timeout` |
| Streaming STT `finish` (flush on stop) | 10 s, then close and offer re-transcription |
| Batch STT, each part | 120 s |
| LLM request | 120 s (non-streaming), 30 s without a delta (streaming) |
| "Test connection" in Settings | 10 s |

---

## 7. Settings

Stored by `services/providers`. URLs and names go in the `settings` table. Keys go in the OS keychain (service name `com.meetily.ai`).

| Setting | STT streaming | STT batch | LLM |
| --- | --- | --- | --- |
| Provider / adapter | Yes (vendor) | Fixed: OpenAI-compatible | `openai-compatible` or `anthropic` |
| Base URL | Yes | Yes | Yes (Anthropic: fixed default) |
| Model | Optional | Yes | Yes |
| API key | Keychain | Keychain (may share the streaming key) | Keychain |
| Language | Yes (`auto` allowed) | Same as streaming | Summary language (existing setting) |
| Context size | — | — | Optional, default 8 000 tokens |

"Test connection" calls:
- Streaming: open a session, send 1 s of silence, then `finish`.
- Batch: send a 1 s silent WAV.
- LLM: send a 1-token prompt.

Each test reports `ok` or an error kind from section 5.

---

## 8. Test doubles

There are no local models, so tests and the [verify-meetily skill](../../.claude/skills/verify-meetily/SKILL.md) need stand-ins for the services:

- `python-backend/tests/fakes/fake_stt_server.py`: a small WebSocket and HTTP server that speaks the contracts in sections 2.2 and 3.2. It returns fixed text for known synthetic audio (made with `say`).
- `python-backend/tests/fakes/fake_llm_server.py`: an OpenAI-compatible `/v1/chat/completions` that returns a fixed summary.
- Contract tests run each adapter against the fakes. An optional test suite runs against the real vendors when `MEETILY_RUN_VENDOR_TESTS=1` and the keys from [section 9](#9-local-env-variables) are set. CI does not run that suite by default.

These fakes sit exactly at the production boundary, the external service. Everything inside the app runs for real.

---

## 9. Local `.env` variables

For local development and tests, the keys and URLs come from a `.env` file in the repository root. Copy [`.env.example`](../../.env.example) to `.env` and fill it in. `.env` is git-ignored; never commit it.

Rules:
- Only debug builds, `uv run` dev mode and the test suite read these variables. Release builds ignore them and use the Settings values and the keychain.
- When a variable is set, it overrides the matching setting from [section 7](#7-settings). An empty variable counts as not set.
- The sidecar logs which source it uses (`env` or `settings`) for each service, never the value.

| Variable | Service | Matches setting |
| --- | --- | --- |
| `MEETILY_STT_STREAM_VENDOR` | Streaming STT | Provider / adapter |
| `MEETILY_STT_STREAM_URL` | Streaming STT | Base URL |
| `MEETILY_STT_STREAM_API_KEY` | Streaming STT | API key |
| `MEETILY_STT_STREAM_MODEL` | Streaming STT | Model (optional) |
| `MEETILY_STT_BATCH_BASE_URL` | Batch STT | Base URL |
| `MEETILY_STT_BATCH_API_KEY` | Batch STT | API key |
| `MEETILY_STT_BATCH_MODEL` | Batch STT | Model |
| `MEETILY_STT_LANGUAGE` | Both STT | Language (`auto` or an ISO code) |
| `MEETILY_LLM_PROVIDER` | LLM | `openai-compatible` or `anthropic` |
| `MEETILY_LLM_BASE_URL` | LLM | Base URL (OpenAI-compatible only) |
| `MEETILY_LLM_API_KEY` | LLM | API key |
| `MEETILY_LLM_MODEL` | LLM | Model |
| `MEETILY_LLM_CONTEXT_TOKENS` | LLM | Context size (optional) |
| `MEETILY_STT_EVAL_<VENDOR>_API_KEY` | Phase 4 vendor comparison | Trial key for each candidate vendor |
| `MEETILY_RUN_VENDOR_TESTS` | Test suite | `1` runs the contract tests against the real services |

