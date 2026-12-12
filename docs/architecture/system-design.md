# Meetily System Design: current Rust core and target Python sidecar

Status: implemented. Phases 0-6 of the [refactor plan](refactor-plan.md) are done (updated 2026-12-13). The app now has the target design: macOS only, the Python sidecar, external STT and LLM, no local models and no GPU code. The sections and columns named "current" describe the app before the refactor (2026-12-06). They are kept as the design record.
Date: 2026-12-06.
Decision (2026-12-06): the target uses **external** speech-to-text and an **external** LLM. The app ships and downloads **no models**. See [section 9](#9-external-stt-and-llm-no-local-models).
Decisions (2026-12-06): **macOS only** (Apple Silicon); **no upstream sync** with Meetily; the app is signed with the owner's **Developer ID** and notarized (changed 2026-12-10 from a self-signed certificate, see [section 8.2](#82-target-own-update-channel)).
Related: [research report](../research/python-backend-sidecar.md) (options, voicebox analysis, risks, effort).

This document uses the [C4 model](https://c4model.com/) levels:

1. **Context:** the system and the things around it.
2. **Containers:** the processes and data stores.
3. **Components:** the main parts inside each process.
4. **Runtime flows:** sequence diagrams for the main use cases.

The overview diagrams are draw.io files. Open a `.drawio.svg` file in draw.io to edit it; the SVG contains the diagram.
The other diagrams are Mermaid blocks; GitHub renders them.

---

## 1. Context

The user's point of view changes in 1 place: the target needs an STT service and an LLM service, set in Settings. The current app works offline with local models.

```mermaid
flowchart LR
    user([User])
    app["Meetily desktop app<br/>records, transcribes, summarizes meetings"]
    os["OS audio<br/>microphone + system"]
    stt["External STT service (target)<br/>streaming WebSocket + OpenAI-compatible batch API"]
    llm["Own LLM endpoint<br/>OpenAI-compatible, Claude models"]
    hub["Model download hosts<br/>(current design only)"]

    user -- "uses" --> app
    os -- "audio" --> app
    app -- "speech audio (target)" --> stt
    app -- "transcript" --> llm
    app -. "download models (current only)" .-> hub
```

Current design: audio and transcripts stay on the computer unless the user selects a cloud LLM.
Target design: **speech audio goes to the STT service and transcripts go to the LLM service.** Recordings, transcripts and summaries are still stored only on the computer. To keep audio inside your own network, point both settings at self-hosted servers.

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

The STT client talks to the external STT service over WebSocket (live) and HTTPS (batch). See [section 9](#9-external-stt-and-llm-no-local-models).

| Container | Technology | Responsibility |
| --- | --- | --- |
| WebView UI | Next.js + React (no change in stack) | Screens. Recording control through Rust; data and summaries through Python HTTP |
| Rust shell | Tauri 2, smaller `frontend/src-tauri` | Window, tray, updater, permissions, audio capture, mix, VAD, recording save, sidecar lifecycle |
| Python sidecar (new) | FastAPI + uvicorn, frozen with PyInstaller as `meetily-own-backend-<target-triple>` | Database (first launch, legacy import, migrations, all queries; since Phase 6 Rust has no database code), clients for the external STT and LLM services, summaries, provider settings, search. No ML libraries, no GPU |
| `ffmpeg` | Same command-line binary (no change) | Same jobs for Rust; Python also runs it for import and re-transcription |
| SQLite | `meeting_minutes.sqlite`, same schema; an old `meeting_minutes.db` is imported in onboarding | Owned by Python |
| External STT and LLM services | Outside the app (cloud or self-hosted) | Speech-to-text and summaries. Base URL, model name and API key per service in Settings |

There are no model files and no GPU libraries in the target. `llama-helper`, Whisper and Parakeet go away.

### 2.3 Communication paths

| From → to | Current | Target |
| --- | --- | --- |
| UI → native (recording control) | Tauri `invoke()` | Tauri `invoke()` (no change) |
| UI → data and summaries | Tauri `invoke()` (`api_*` commands) | `fetch` to `http://127.0.0.1:<port>` with a bearer token |
| Progress (downloads, summary) | Tauri events / polling `api_get_summary` | Server-Sent Events (SSE) from Python |
| Live transcript to UI | Tauri event `transcript-update` | Tauri event `transcript-update` (no change; Rust forwards it) |
| Audio → transcription | In-process Rust channel | WebSocket Rust → Python (speech chunks 16 kHz mono f32), then Python → external streaming STT over WebSocket |
| Import and re-transcription | In-process Rust | Python → external OpenAI-compatible `POST /v1/audio/transcriptions` (batch) |
| Summaries | Rust → cloud API, Ollama or `llama-helper` | Python → external LLM API |
| App → helper process | `llama-helper`: stdin/stdout JSON | Python sidecar: process start with `--port --parent-pid --data-dir --ffmpeg-path`; the token is in the env var `MEETILY_BACKEND_TOKEN` (`ps` shows arguments to every user) |

Keeping `transcript-update` as a Tauri event means the recording screen does not change.

### 2.4 Bundled binaries (`bundle.externalBin`)

The Python sidecar is itself a bundled binary. It replaces `llama-helper`. `ffmpeg` stays a separate binary.

| Binary | Current | Target | Why |
| --- | --- | --- | --- |
| `llama-helper` | Yes | Removed | No local LLM: summaries use the external LLM service |
| `meetily-own-backend-<target-triple>` | No | Yes (new) | All logic in Python; no ML libraries, so it stays small |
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

Note (2026-12-06): with macOS only, option 2 needs only 1 code path (AVFoundation). It is a possible later change; it does not block the refactor.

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
        r_prov["routes/providers.py<br/>STT + LLM settings, connection test"]
        ws["routes/transcribe_ws.py<br/>WebSocket: audio in, segments out"]
        s_stt["services/stt<br/>streaming client (WebSocket)<br/>batch client (OpenAI-compatible)"]
        s_sum["services/summary<br/>LLM client (OpenAI-compatible)"]
        s_prov["services/providers<br/>settings, API keys in OS keychain"]
        repo["db/<br/>SQLite repository, migrations"]
    end
    sqlite[("meeting_minutes.sqlite")]
    ext_stt(["External STT"])
    ext_llm(["External LLM"])

    entry --> api
    api --> r_meet --> repo
    api --> r_sum --> s_sum --> repo
    api --> r_prov --> s_prov
    api --> ws --> s_stt
    s_stt <-->|WebSocket / HTTPS| ext_stt
    s_sum -->|HTTPS| ext_llm
    s_stt --> repo
    repo --> sqlite
```

The folder names in 3.3 are a proposal. They follow the layout of the former legacy `backend/app/` (deleted in Phase 6) and of voicebox `backend/routes/`.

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
    R->>P: spawn meetily-own-backend --port --parent-pid --data-dir --ffmpeg-path (env MEETILY_BACKEND_TOKEN)
    loop until healthy or timeout
        R->>P: GET /health
    end
    P-->>R: 200 healthy + version
    UI->>R: invoke get_backend_url
    R-->>UI: url + token
    Note over P: watches parent PID, exits if the app dies
    R->>P: on app exit: SIGTERM
```

### 4.4 Target: record and transcribe

```mermaid
sequenceDiagram
    actor U as User
    participant UI as WebView UI
    participant R as Rust shell
    participant A as Audio pipeline
    participant P as Python sidecar
    participant S as External streaming STT
    participant DB as SQLite

    U->>UI: Start
    UI->>R: invoke start_recording_with_devices_and_meeting
    R->>A: start capture (mic + system)
    R->>P: open WebSocket /transcribe (token)
    P->>S: open streaming session (API key)
    loop while recording
        A->>A: mix → recording saver (mixed audio, no change)
        A->>P: VAD speech chunk 16 kHz
        P->>S: audio frames
        S-->>P: partial and final text
        P-->>R: segment text (final)
        R-->>UI: event transcript-update (same payload)
    end
    U->>UI: Stop
    UI->>R: invoke stop_recording
    R->>A: drain channel, flush speech
    A->>P: last chunks, then "end"
    P->>S: end of stream
    S-->>P: last final text
    P-->>R: last segments
    P->>DB: save meeting + transcript
    R-->>UI: events recording-stopped, recording-stop-complete
```

### 4.5 Target: summary

```mermaid
sequenceDiagram
    participant UI as WebView UI
    participant P as Python sidecar
    participant L as Own LLM endpoint (OpenAI-compatible)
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
| Transcription engine | Local in Rust (`whisper-rs`, `ort`; Whisper and Parakeet) | External STT: streaming WebSocket for live, OpenAI-compatible batch API for import and re-transcription. Python is the client | Replaced |
| GPU | In the Rust process: Metal/CoreML (macOS), Vulkan (Windows), Vulkan or OpenBLAS (Linux) | None. The app does no local inference | Removed |
| Summaries + LLM providers | Rust + `llama-helper` (built-in model) + cloud and Ollama clients | External LLM only, Python client. No built-in model | Replaced; `llama-helper` removed |
| Database | Rust `sqlx` | Python repository, same SQLite file and schema | Moves |
| Model downloads | Rust; onboarding downloads Parakeet (~670 MB) and a summary model (~1.2–2.6 GB) | None. Onboarding asks for the STT and LLM settings instead | Removed |
| UI → logic API | ~140 Tauri commands | Recording commands stay; data/summary calls become HTTP | Partly changes |
| Live transcript event | `transcript-update` | `transcript-update` | None |
| `ffmpeg` | Used by Rust: recording save (`incremental_saver.rs`, `encode.rs`) and file import (`decoder.rs`) | Same binary. Rust uses it for recording save; Python gets its path (`--ffmpeg-path`) for import and re-transcription | Shared, not moved |
| Processes at run time | Tauri + `llama-helper` (when used) + `ffmpeg` (short runs, one for each job) | Tauri + Python sidecar + `ffmpeg` (short runs, one for each job) | Python sidecar always runs |
| Packaging | Rust build + 2 bundled binaries (`llama-helper`, `ffmpeg`) | Rust build + 2 bundled binaries (`meetily-own-backend-<target-triple>`, `ffmpeg`) | Second build chain (PyInstaller) |
| Local API security | No network port | 127.0.0.1 only, random port, token, strict CORS | New attack surface to protect |
| Update source and release | Upstream endpoint and key; manual release, kept as a draft | Fork endpoint and key; each commit to `master` publishes a signed version | Changes (see [section 8](#8-updates-and-release-pipeline)) |

## 6. Invariants to keep

These rules come from `AGENTS.md` and stay true in the target design:

- Recordings get mixed audio. Transcription gets VAD-selected speech. A change to one path must not break the other.
- On stop, the pipeline drains its channel and flushes the last speech before it completes.
- App files use Tauri path APIs. Python gets the data folder from Rust (`--data-dir`) and does not guess paths.
- Logs do not contain meeting content.
- The recording does not depend on the STT service. If the STT service is slow or not reachable, the recording still saves, and the transcript can be made later with the batch API.

## 7. Migration order

The phases and steps are in the [refactor plan](refactor-plan.md). In short: own updates and auto-release → sidecar skeleton → database and API → summaries → transcription → cleanup.

Do the update work in [section 8](#8-updates-and-release-pipeline) first, before the sidecar skeleton. Then every later migration step reaches the users through the fork's own updates.

---

## 8. Updates and release pipeline

This repository is a fork: `koval-yurko/meetily-own`. The goal is that each commit to `master` publishes a new signed version, and installed apps update to it.

### 8.1 Current state

The app has a working updater, but the updater uses the upstream project, not this fork.

| Part | Where | What it does now |
| --- | --- | --- |
| Updater plugin | `tauri-plugin-updater` in `frontend/src-tauri/Cargo.toml`, registered in `frontend/src-tauri/src/lib.rs` | Checks, downloads and installs updates |
| Update source | `plugins.updater.endpoints` in `frontend/src-tauri/tauri.conf.json` | `https://github.com/Zackriya-Solutions/meeting-minutes/releases/latest/download/latest.json` (upstream) |
| Signature check | `plugins.updater.pubkey` in the same file | The upstream public key. Only the upstream private key can sign an update that the app accepts |
| Update artifacts | `bundle.createUpdaterArtifacts: true` | The build makes `.app.tar.gz` (macOS), `-setup.exe` and `.msi` (Windows), `.deb` and `.AppImage` (Linux), each with a `.sig` file |
| Check in the UI | `frontend/src/hooks/useUpdateCheck.ts`, `frontend/src/services/updateService.ts`, `UpdateDialog.tsx` | 2 seconds after start, then at most 1 time in 24 hours. The user can also check from the About screen. The user accepts, then the app downloads, installs and restarts |
| Release workflow | `.github/workflows/release.yml` | Manual start only (`workflow_dispatch`). Reads the version from `tauri.conf.json` and stops if the tag `v<version>` exists. Builds macOS (Apple Silicon), Windows and Linux through `build.yml`, checks each `.sig` with `minisign`, uploads `latest.json`. The release stays a **draft**; a person publishes it |

Problems for the fork:

1. The fork's builds check the upstream releases. When upstream publishes a higher version, users of the fork get the upstream app as an update.
2. The fork cannot sign updates for the current `pubkey`.
3. `releases/latest/download/...` ignores draft releases. A draft release never reaches the users.
4. The version is a fixed value in `tauri.conf.json` (`0.5.0`). A second release with the same version fails at the tag check.
5. `release.yml` sets `sign-binaries: true`. The macOS signing steps in `build.yml` need the `APPLE_*` secrets, and the fork does not have them yet. The Windows sign script (`frontend/src-tauri/scripts/sign-windows.ps1`) skipped signing when `DIGICERT_KEYPAIR_ALIAS` was not set. Phase 5 deleted this script and all Windows builds.
6. The update dialog does not check if a recording is active. An install restarts the app.

### 8.2 Target: own update channel

| Change | Value |
| --- | --- |
| Signing key | A new key pair from `pnpm tauri signer generate`. Keep the private key and its password only in GitHub secrets `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`, and in a password manager as a backup |
| `pubkey` | The new public key |
| `endpoints` | `https://github.com/koval-yurko/meetily-own/releases/latest/download/latest.json` |
| macOS code signing | Separate from updater signing. The owner's Developer ID Application certificate signs the app in CI, and `tauri-action` notarizes it (decision 2026-12-10). The app keeps 1 identity, so macOS keeps the Microphone and Screen Recording permissions after updates, and the first install shows no Gatekeeper warning. The updater still checks its own `.sig` |

**Warning:** if the private key is lost, installed apps cannot accept any new update. The users must then install a new version by hand.

**One-time change:** apps that the fork built before this change still use the upstream endpoint. They cannot move to the fork's channel by themselves. Install the first version with the new key and endpoint by hand.

### 8.3 Target: publish on each commit to `master`

```mermaid
flowchart LR
    push["Commit to master"] --> test["Test job<br/>cargo test, frontend tests"]
    test --> ver["Version job<br/>0.6.<run_number>"]
    ver --> draft["Draft release v0.6.N"]
    draft --> build["Build macOS<br/>build.yml, signed .sig"]
    build --> check["Validate<br/>minisign check, write latest.json"]
    check --> pub["Publish release<br/>draft=false, latest"]
    pub --> apps["Installed apps<br/>find update on next check"]
```

Changes in `.github/workflows/release.yml`:

1. **Trigger.** Add `push: branches: [master]` and keep `workflow_dispatch`. Use `paths-ignore` for `docs/**` and `**/*.md`, so that a commit with only documentation does not publish a version.
2. **Concurrency.** Keep `cancel-in-progress: false`. GitHub keeps only 1 waiting run in a group, so after many fast commits the newest commit gets the next release.
3. **Tests first.** A test job runs before the release job and stops the release when it fails.
4. **Version.** The pipeline makes the version; nobody edits it for each commit. Use `<major>.<minor>` from `tauri.conf.json` and `github.run_number` as the patch number, for example `0.6.42`. The run number of a workflow only goes up, so each version is higher than the last and each tag is new. Windows MSI accepts a patch number up to 65535. Set the base to `0.6.0` in `tauri.conf.json`, so the first version is higher than `0.5.0`. Change `<major>.<minor>` by hand for a big release.
5. **Version into the build.** `build.yml` checks out the code itself and reads the version from `tauri.conf.json`. Add a `version` input to `build.yml`. The build writes that version into `tauri.conf.json` before `tauri-action` runs. The pipeline does not commit the version back to `master`, so there is no bot commit and no loop.
6. **Publish.** After the `latest.json` upload in `validate-release`, set the release to `draft: false` and `make_latest: true`. Do this as the last step. If one platform fails, the release stays a draft, `latest.json` stays on the old version, and no user gets a broken update.

The UI and the updater plugin do not change for this. The app already checks `latest.json` on start.

### 8.4 Updates with the Python sidecar

The Python sidecar (`meetily-own-backend-<target-triple>`) and `ffmpeg` are in `bundle.externalBin`. They are inside the app bundle, so 1 update replaces the Rust shell, the sidecar and `ffmpeg` together. The sidecar does not need its own updater.

Rules for the target design:

1. **Stop the sidecar before the install.** The updater replaces the whole app bundle, including the running sidecar binary. Add a Rust command, for example `prepare_for_update`. It asks the sidecar to stop, waits for the database writes to finish, and stops the process. `updateService.ts` calls it before `update.install()`.
2. **Do not install during a recording.** The install restarts the app. The update dialog waits until the recording stops, or asks the user to stop it.
3. **Same version for both parts.** The sidecar returns its version in its health response. At start, Rust compares it with the app version and does not use a sidecar with a different version (for example an old process that is still running).
4. **Database migrations only go forward.** The new sidecar runs the schema migrations at start. There is no downgrade path, so a bad release is fixed with a new, higher version.
5. **Size.** Each update downloads the full bundle. Without ML libraries the PyInstaller sidecar stays small, and the app no longer has Whisper, Parakeet or `llama-helper` inside it.

---

## 9. External STT and LLM (no local models)

**Decision (2026-12-06, user):** the target app downloads and runs no models. Speech-to-text and summaries use external services. Whisper, Parakeet, the built-in summary model, `llama-helper` and all GPU code are removed.

The request said "external STT and TTS models". When asked, the user confirmed that "TTS" meant the summary model (the LLM). Meetily has no text-to-speech feature, and the target adds none.

### 9.1 Services and protocols

The full interface specification (messages, fields, errors, timeouts, settings, test doubles) is in [Model interfaces](model-interfaces.md).

| Use | Protocol | Why |
| --- | --- | --- |
| Live transcript while recording | STT-B Whisper turbo, `/v1/listen` WebSocket (Deepgram-style: PCM frames in; partial and final `Results` out; `Finalize`, `CloseStream`). Auth: gateway API key | Partials about every 1 s; finals at each speech end |
| Import, re-transcription, retry after a failure | Same service, OpenAI-compatible `POST /v1/audio/transcriptions`. Same gateway and API key | Same model as the live path; timed segments |
| Summaries | Own LLM endpoint, OpenAI-compatible `POST /v1/chat/completions` (Claude models) | The endpoint has no Anthropic `/v1/messages` |

Services fixed by the owner on 2026-12-08. The sidecar still hides each service behind 1 interface, so a service can change later without changes outside its adapter.

### 9.2 Settings

- STT: gateway URL, API key (1 for live and batch), language, speakers on/off.
- LLM: base URL, API key, model name.
- API keys go to the OS keychain. The database stores only the provider name, URLs and model names.
- Onboarding replaces the download step with these settings and a "Test connection" button for each service.

### 9.3 Failure handling

- The STT service fails during a recording: the recording continues and saves. The live transcript shows "Transcription unavailable". After stop, the app offers re-transcription through the batch API.
- The LLM fails: the summary job ends with an error message, and the user can retry. The transcript is not changed.
- No network at start: the app opens, and recording works. Transcription and summaries are not available until the services can be reached.

### 9.4 Consequences

- The app no longer works fully offline. Speech audio leaves the computer, unless both services are self-hosted in the user's network.
- The installer and the sidecar get much smaller: no ONNX Runtime, no whisper.cpp, no llama.cpp, no CUDA question.
- Cost: a live session keeps 1 GPU running for its whole length (L4, about $0.80 per hour); a cold start takes 1–4 minutes. LLM cost and limits come from the own endpoint.
- Development and daily use happen on different Macs, so dev runs do not share app data with the installed app.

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
