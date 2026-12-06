# Meetily System Design: current Rust core and target Python sidecar

Status: proposal. No application code changed.
Date: 2026-12-06.
Related: [research report](../research/python-backend-sidecar.md) (options, voicebox analysis, risks, effort).

This document uses the [C4 model](https://c4model.com/) levels:

1. **Context:** the system and the things around it.
2. **Containers:** the processes and data stores.
3. **Components:** the main parts inside each process.
4. **Runtime flows:** sequence diagrams for the main use cases.

The overview diagrams are draw.io files. Open a `.drawio.svg` file in draw.io to edit it; the SVG contains the diagram.
The other diagrams are Mermaid blocks; GitHub renders them.

---

## 1. Context (same for both designs)

The user's point of view does not change. Only the inside of the app changes.

```mermaid
flowchart LR
    user([User])
    app["Meetily desktop app<br/>records, transcribes, summarizes meetings"]
    os["OS audio<br/>microphone + system"]
    cloud["Cloud LLM APIs<br/>OpenAI, Anthropic, Groq, OpenRouter"]
    ollama["Ollama<br/>local LLM server, optional"]
    hub["Model download hosts<br/>Whisper / Parakeet / GGUF files"]

    user -- "uses" --> app
    os -- "audio" --> app
    app -- "HTTPS, optional" --> cloud
    app -- "HTTP, optional" --> ollama
    app -- "download models" --> hub
```

All meeting data stays on the user's computer. Cloud LLM APIs get a transcript only when the user selects a cloud provider.

---

## 2. Containers

### 2.1 Current design

![Current architecture](current-architecture.drawio.svg)

| Container | Technology | Responsibility |
| --- | --- | --- |
| WebView UI | Next.js + React, `frontend/src` | All screens. Calls Rust with `invoke()`, listens to Tauri events |
| Rust core | Tauri 2, `frontend/src-tauri` (about 52 000 lines) | Audio, transcription, summaries, database, models, window, tray, updater |
| `llama-helper` sidecar | Rust binary, `llama-helper/` | Built-in local LLM. JSON lines over stdin/stdout |
| `ffmpeg` | Command-line binary shipped through `bundle.externalBin`; Rust runs it for each job | Encodes the recording, merges checkpoint files, converts `mkv`/`webm`/`wma` on import |
| SQLite | `meeting_minutes.db` in the app data folder | Meetings, transcripts, summaries, settings |
| Model files | App data folder | Whisper, Parakeet and built-in LLM weights, downloaded on demand |

There is 1 communication path between UI and logic: Tauri IPC (about 140 commands and 25 events).

### 2.2 Target design

![Target architecture](target-architecture.drawio.svg)

| Container | Technology | Responsibility |
| --- | --- | --- |
| WebView UI | Next.js + React (no change in stack) | Screens. Recording control through Rust; data and summaries through Python HTTP |
| Rust shell | Tauri 2, smaller `frontend/src-tauri` | Window, tray, updater, permissions, audio capture, mix, VAD, recording save, sidecar lifecycle |
| Python sidecar (new) | FastAPI + uvicorn, frozen with PyInstaller as `meetily-backend-<target-triple>` | Database, transcription and GPU use, summaries and LLM providers, model downloads, search |
| `ffmpeg` | Same command-line binary (no change) | Same jobs for Rust; Python also runs it for import and re-transcription |
| SQLite | Same `meeting_minutes.db` file and schema | Owned by Python after the move |
| Model files + optional GPU libraries | App data folder | Weights; optional NVIDIA runtime libraries downloaded on demand (never in the installer) |

`llama-helper` goes away. The Python sidecar runs the built-in LLM with `llama.cpp` bindings.

### 2.3 Communication paths

| From → to | Current | Target |
| --- | --- | --- |
| UI → native (recording control) | Tauri `invoke()` | Tauri `invoke()` (no change) |
| UI → data and summaries | Tauri `invoke()` (`api_*` commands) | `fetch` to `http://127.0.0.1:<port>` with a bearer token |
| Progress (downloads, summary) | Tauri events / polling `api_get_summary` | Server-Sent Events (SSE) from Python |
| Live transcript to UI | Tauri event `transcript-update` | Tauri event `transcript-update` (no change; Rust forwards it) |
| Audio → transcription | In-process Rust channel | WebSocket Rust → Python, speech chunks 16 kHz mono f32 |
| App → helper process | `llama-helper`: stdin/stdout JSON | Python sidecar: process start with `--port --token --parent-pid --data-dir --ffmpeg-path` |

Keeping `transcript-update` as a Tauri event means the recording screen does not change.

### 2.4 Bundled binaries (`bundle.externalBin`)

The Python sidecar is itself a bundled binary. It replaces `llama-helper`. `ffmpeg` stays a separate binary.

| Binary | Current | Target | Why |
| --- | --- | --- | --- |
| `llama-helper` | Yes | Removed | The Python sidecar runs the built-in LLM with `llama.cpp` bindings |
| `meetily-backend-<target-triple>` | No | Yes (new) | All logic in Python |
| `ffmpeg` | Yes | Yes | Rust needs it to save the recording |

Why `ffmpeg` does not go inside the Python sidecar:

- The recording save stays in Rust. If the save needed Python, a Python crash during a meeting could lose the recording. Today the recording does not depend on transcription.
- To save in Python, Rust would also have to stream the full mixed audio to Python, not only the speech chunks. That doubles the audio traffic.
- Python can call the same `ffmpeg` binary for import and re-transcription. Rust passes the path at start. There is no second copy.

An alternative is PyAV inside Python (it ships the ffmpeg libraries in the wheel). That only makes sense if the recording save also moves to Python. This design does not recommend it.

#### Can `ffmpeg` go inside the Rust binary?

Today `ffmpeg` is not a Tauri sidecar process like `llama-helper`. It is listed in `bundle.externalBin` only to ship the file. Rust runs it as a command-line tool (the `ffmpeg-sidecar` crate) for 3 jobs:

| Job | Code | What `ffmpeg` does | Pure-Rust replacement |
| --- | --- | --- | --- |
| Encode the recording | `audio/encode.rs` | PCM → AAC-LC (`-c:a aac -profile:a aac_low`) | None mature. No production-quality pure-Rust AAC encoder exists |
| Merge checkpoints | `audio/incremental_saver.rs` | Joins `audio_chunk_NNN.mp4` into `audio.mp4` (`-f concat -c copy`) | Yes: an MP4 muxer crate can copy the AAC frames without a new encode |
| Import files | `audio/decoder.rs` | Converts only `mkv`, `webm`, `wma` to WAV. `symphonia` decodes all other formats | Partly: drop these 3 formats, or keep `ffmpeg` only for them |

Options to remove the separate binary:

1. **Link the ffmpeg libraries into Rust** (`ffmpeg-next` crate). The code stays almost the same, but the build needs the ffmpeg C libraries on 3 platforms. Static linking brings LGPL obligations (GPL with some codecs). The app size does not get smaller. Not recommended.
2. **Use the OS encoder.** macOS has an AAC encoder in AVFoundation/AudioToolbox (`cidre` is already a dependency). Windows has one in Media Foundation. Linux has no standard AAC encoder, so Linux still needs `ffmpeg` or a different format. This means 3 code paths.
3. **Change the recording format.** Save FLAC (pure Rust: `flacenc`) or WAV (`hound`). No C code and no external binary. FLAC is about 2–3 times bigger than AAC, and WAV about 10 times bigger. Players and the existing `audio.mp4` file name and UI must change. Opus is small, but it needs `libopus` (C code).

**Decision (approved 2026-12-06):** keep `ffmpeg` as it is today: a command-line binary that `bundle.externalBin` ships with the app. Rust and Python run it; it is not linked into either one. It works on all 3 platforms and has no migration risk. Removing it is a possible later change with its own trade-off (format or per-OS code). This document did not measure the size of the `ffmpeg` binary.

---

## 3. Components

### 3.1 Current Rust core

```mermaid
flowchart TB
    subgraph rust["Rust core (frontend/src-tauri/src)"]
        cmd["lib.rs + api/<br/>command registration"]
        rec["audio/recording_commands.rs<br/>audio/recording_manager.rs"]
        cap["audio/capture/, audio/devices/<br/>mic + system capture"]
        pipe["audio/pipeline.rs<br/>mono, resample 48 kHz, mix"]
        vad["audio/vad.rs<br/>speech segments 16 kHz"]
        saver["audio/recording_saver.rs<br/>incremental save"]
        tr["audio/transcription/<br/>provider dispatch"]
        wh["whisper_engine/"]
        pk["parakeet_engine/"]
        sum["summary/ + openai/, anthropic/,<br/>groq/, openrouter/, ollama/"]
        side["summary/summary_engine/sidecar.rs<br/>llama-helper manager"]
        db["database/<br/>sqlx + migrations"]
    end

    cmd --> rec --> cap --> pipe
    pipe -- "mixed audio" --> saver
    pipe --> vad --> tr
    tr --> wh
    tr --> pk
    cmd --> sum --> side
    cmd --> db
    sum --> db
    tr -- "segments" --> db
```

### 3.2 Target Rust shell

```mermaid
flowchart TB
    subgraph rust["Rust shell (frontend/src-tauri/src)"]
        cmd["lib.rs<br/>shell + recording commands"]
        rec["audio/recording_*<br/>(kept)"]
        cap["audio/capture/, audio/devices/<br/>(kept)"]
        pipe["audio/pipeline.rs<br/>(kept)"]
        vad["audio/vad.rs<br/>(kept)"]
        saver["audio/recording_saver.rs<br/>(kept)"]
        bridge["transcription bridge (new)<br/>WebSocket client to Python"]
        sm["backend sidecar manager (new)<br/>port, token, health, restart, stop"]
    end
    py[["Python sidecar"]]

    cmd --> rec --> cap --> pipe
    pipe -- "mixed audio" --> saver
    pipe --> vad --> bridge
    bridge <-->|WebSocket| py
    sm -- "spawn / kill" --> py
    cmd -- "get_backend_url" --> sm
```

Removed from Rust: `whisper_engine/`, `parakeet_engine/`, `summary/` and the provider folders, `database/`, most of `api/`.

### 3.3 Target Python sidecar

```mermaid
flowchart TB
    subgraph py["Python sidecar (python-backend/)"]
        entry["server.py<br/>args, --version fast path,<br/>parent-PID watchdog"]
        api["FastAPI app<br/>token check, CORS for Tauri origins"]
        r_meet["routes/meetings.py<br/>CRUD, search, export"]
        r_sum["routes/summaries.py<br/>start, status, SSE"]
        r_mod["routes/models.py<br/>list, download, SSE progress"]
        ws["routes/transcribe_ws.py<br/>WebSocket: audio in, segments out"]
        s_stt["services/transcription<br/>whisper.cpp bindings, Parakeet ONNX"]
        s_sum["services/summary<br/>pydantic-ai, Ollama, llama.cpp"]
        s_mod["services/models<br/>downloads, GPU lib loader"]
        repo["db/<br/>SQLite repository, migrations"]
    end
    sqlite[("meeting_minutes.db")]
    files[("model files")]

    entry --> api
    api --> r_meet --> repo
    api --> r_sum --> s_sum --> repo
    api --> r_mod --> s_mod --> files
    api --> ws --> s_stt --> files
    s_stt --> repo
    repo --> sqlite
```

The folder names in 3.3 are a proposal. They follow the layout of the legacy `backend/app/` and of voicebox `backend/routes/`.

---

## 4. Runtime flows

### 4.1 Current: record and transcribe

```mermaid
sequenceDiagram
    actor U as User
    participant UI as WebView UI
    participant R as Rust core
    participant A as Audio pipeline
    participant T as Whisper / Parakeet
    participant DB as SQLite

    U->>UI: Start
    UI->>R: invoke start_recording_with_devices_and_meeting
    R->>A: start capture (mic + system)
    loop while recording
        A->>A: mix → recording saver (mixed audio)
        A->>T: VAD speech chunk 16 kHz
        T-->>R: segment text
        R-->>UI: event transcript-update
    end
    U->>UI: Stop
    UI->>R: invoke stop_recording
    R->>A: drain channel, flush speech
    A-->>R: last segments
    R-->>UI: events recording-stopped, recording-stop-complete
    UI->>R: invoke api_save_transcript
    R->>DB: insert meeting + transcript
```

### 4.2 Current: summary

```mermaid
sequenceDiagram
    participant UI as WebView UI
    participant R as Rust core
    participant L as LLM (cloud, Ollama or llama-helper)
    participant DB as SQLite

    UI->>R: invoke api_process_transcript
    R->>L: prompt (chunked transcript)
    loop until done
        UI->>R: invoke api_get_summary (poll)
        R-->>UI: status
    end
    L-->>R: summary
    R->>DB: save summary
    R-->>UI: api_get_summary returns completed
```

### 4.3 Target: app start and sidecar lifecycle

```mermaid
sequenceDiagram
    participant R as Rust shell
    participant P as Python sidecar
    participant UI as WebView UI

    R->>R: pick free port, make random token
    R->>P: spawn meetily-backend --port --token --parent-pid --data-dir --ffmpeg-path
    loop until healthy or timeout
        R->>P: GET /health
    end
    P-->>R: 200 healthy + version
    UI->>R: invoke get_backend_url
    R-->>UI: url + token
    Note over P: watches parent PID, exits if the app dies
    R->>P: on app exit: SIGTERM (Unix) or POST /shutdown (Windows)
```

### 4.4 Target: record and transcribe

```mermaid
sequenceDiagram
    actor U as User
    participant UI as WebView UI
    participant R as Rust shell
    participant A as Audio pipeline
    participant P as Python sidecar
    participant DB as SQLite

    U->>UI: Start
    UI->>R: invoke start_recording_with_devices_and_meeting
    R->>A: start capture (mic + system)
    R->>P: open WebSocket /transcribe (token)
    loop while recording
        A->>A: mix → recording saver (mixed audio, no change)
        A->>P: VAD speech chunk 16 kHz
        P-->>R: segment text
        R-->>UI: event transcript-update (same payload)
    end
    U->>UI: Stop
    UI->>R: invoke stop_recording
    R->>A: drain channel, flush speech
    A->>P: last chunks, then "end"
    P-->>R: last segments
    P->>DB: save meeting + transcript
    R-->>UI: events recording-stopped, recording-stop-complete
```

### 4.5 Target: summary

```mermaid
sequenceDiagram
    participant UI as WebView UI
    participant P as Python sidecar
    participant L as LLM (cloud, Ollama or llama.cpp)
    participant DB as SQLite

    UI->>P: POST /summaries {meeting_id, provider}
    P-->>UI: 202 job id
    UI->>P: GET /summaries/{id}/events (SSE)
    P->>L: prompt (chunked transcript)
    P-->>UI: SSE progress
    L-->>P: summary
    P->>DB: save summary
    P-->>UI: SSE completed
```

---

## 5. What changes

| Area | Current | Target | Change |
| --- | --- | --- | --- |
| Window, tray, updater, permissions | Rust | Rust | None |
| Audio capture, mix, VAD, recording save | Rust | Rust | None |
| Transcription engine | Rust (`whisper-rs`, `ort`) | Python (`whisper.cpp` bindings, ONNX) | Moves |
| GPU | In the Rust process: Metal/CoreML (macOS), Vulkan (Windows), Vulkan or OpenBLAS (Linux) | In the Python sidecar process: same backends through `whisper.cpp` bindings; optional CUDA libs downloaded on demand and loaded by Python. Rust does not use the GPU | Moves to Python |
| Summaries + LLM providers | Rust + `llama-helper` | Python (`pydantic-ai`, Ollama, `llama.cpp`) | Moves; `llama-helper` removed |
| Database | Rust `sqlx` | Python repository, same SQLite file and schema | Moves |
| Model downloads | Rust | Python | Moves |
| UI → logic API | ~140 Tauri commands | Recording commands stay; data/summary calls become HTTP | Partly changes |
| Live transcript event | `transcript-update` | `transcript-update` | None |
| `ffmpeg` | Used by Rust: recording save (`incremental_saver.rs`, `encode.rs`) and file import (`decoder.rs`) | Same binary. Rust uses it for recording save; Python gets its path (`--ffmpeg-path`) for import and re-transcription | Shared, not moved |
| Processes at run time | Tauri + `llama-helper` (when used) + `ffmpeg` (short runs, one for each job) | Tauri + Python sidecar + `ffmpeg` (short runs, one for each job) | Python sidecar always runs |
| Packaging | Rust build + 2 bundled binaries (`llama-helper`, `ffmpeg`) | Rust build + 2 bundled binaries (`meetily-backend-<target-triple>`, `ffmpeg`) | Second build chain (PyInstaller) |
| Local API security | No network port | 127.0.0.1 only, random port, token, strict CORS | New attack surface to protect |

## 6. Invariants to keep

These rules come from `AGENTS.md` and stay true in the target design:

- Recordings get mixed audio. Transcription gets VAD-selected speech. A change to one path must not break the other.
- On stop, the pipeline drains its channel and flushes the last speech before it completes.
- App files use Tauri path APIs. Python gets the data folder from Rust (`--data-dir`) and does not guess paths.
- Logs do not contain meeting content.

## 7. Migration order

See section 6 of the [research report](../research/python-backend-sidecar.md#6-migration-plan). In short: sidecar skeleton → database and API → summaries → transcription → cleanup.

---

## Appendix A. Diagram tooling: options and decision

Question from the card: which Skills or MCP servers to use for clear System Design and architecture diagrams. Options were checked against current online references (December 2026) and offered for approval.

| Option | Type | Available here | Strengths | Weaknesses |
| --- | --- | --- | --- | --- |
| **Mermaid** in Markdown | Diagrams as code | Yes, no install | GitHub renders it; plain-text diffs; flowchart and sequence diagrams | Automatic layout only; Mermaid C4 support is limited |
| **draw.io skill + draw.io MCP** (`@drawio/mcp`, `mcp__drawio__*`) | Visual editor, XML file | Yes (skill, MCP and desktop CLI installed) | Full layout control; C4 and icon shape libraries; SVG/PNG export with the editable diagram inside | XML diffs are hard to read |
| **Structurizr DSL / LikeC4** | C4 model as code | No (extra setup) | One model generates all C4 views; strong consistency for a long-lived model | Learning curve; extra tool in the build |
| **D2** | Diagrams as code | No | Best automatic layout for dense diagrams | Not C4-aware; extra tool |
| **Excalidraw MCP** (community servers) | Hand-drawn style | No | Good for whiteboard sketches; can import Mermaid | Third-party maintenance; less formal |
| **PIIB browser page** | Review page | Yes (skill) | Review in the browser and ask questions on the text | Not a diagram tool by itself |

Document structure options: **C4 levels** (context, containers, components, runtime) or **arc42-lite** (longer, more formal sections).

**Decision (approved by the user on 2026-12-06):**

- Diagrams: **Mermaid + draw.io.** Mermaid for component and sequence diagrams inside this file. The draw.io skill and CLI for the 2 overview diagrams (`current-architecture.drawio.svg`, `target-architecture.drawio.svg`).
- Structure: **C4 levels in Markdown**, in this file.

No new MCP server was installed. The draw.io MCP was available but not needed: the diagrams were written as local `.drawio` XML and exported with the draw.io desktop CLI, so no diagram content left the machine.

References:

- [C4 model: diagramming tools](https://c4model.com/tooling/diagramming)
- [Diagrams as code in 2026: Mermaid, PlantUML, D2, Excalidraw](https://dev.to/levi_liu/diagrams-as-code-in-2026-mermaid-plantuml-d2-excalidraw-when-to-use-what-4mo9)
- [Structurizr: why "as code"](https://docs.structurizr.com/as-code)
- [draw.io MCP server documentation](https://www.drawio.com/docs/manual/generate/drawio-mcp-server/)
- [jgraph/drawio-mcp on GitHub](https://github.com/jgraph/drawio-mcp)
- [Excalidraw Architect MCP](https://pypi.org/project/excalidraw-architect-mcp/)
