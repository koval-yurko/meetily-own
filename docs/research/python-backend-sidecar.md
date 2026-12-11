# Research: Tauri desktop app with a Python backend

> **Update 2026-12-06:** the user decided against local models. Transcription and summaries use external STT and LLM services, so the parts of this report about local inference (Whisper/Parakeet in Python, `llama.cpp`, GPU and CUDA libraries, model sizes) no longer apply to the target. See [System Design section 9](../architecture/system-design.md#9-external-stt-and-llm-no-local-models).

Status: research only. No application code changed.
Date: 2026-12-06.

## 1. Question

Meetily is a Tauri app. All backend logic is in Rust today.
The goal is to keep Tauri as the desktop shell and move backend logic to Python.
The reference is [jamiepine/voicebox](https://github.com/jamiepine/voicebox), a Tauri app with a Python server.

## 2. Current state

### 2.1 `backend/` (legacy, not used)

`backend/README.md` marks the folder as an unsupported archive. Nothing in the Tauri app calls it.

| Item | Content |
| --- | --- |
| `backend/app/main.py` (646 lines) | FastAPI app, 15 endpoints: meetings CRUD, transcript save, summary process/get, model config, API keys, search |
| `backend/app/db.py` (913 lines) | SQLite through `aiosqlite` |
| `backend/app/transcript_processor.py` (313 lines) | Summaries with `pydantic-ai` (OpenAI, Anthropic, Groq) and `ollama` |
| `backend/requirements.txt` | `fastapi`, `uvicorn`, `pydantic-ai`, `aiosqlite`, `ollama`, `pandas` |
| `backend/whisper.cpp`, `whisper-custom`, Docker files | Standalone whisper-server, run as a separate process |

Limits of the legacy backend:

- It does no audio capture. The old frontend sent audio to a separate whisper-server.
- It has no authentication and opens CORS to all origins.
- It is not bundled into the app. The user started it by hand or with Docker.
- Its database schema is older than the schema in `frontend/src-tauri/src/database/`.

The legacy code is a useful start for the summary and meeting CRUD parts only.

### 2.2 Rust core (`frontend/src-tauri/src`, about 52 400 lines)

| Area | Lines (approx.) | What it does |
| --- | --- | --- |
| `audio/` | 24 400 | Device discovery, microphone + system capture (CoreAudio via `cidre` on macOS, WASAPI, PulseAudio), mixer, resample, VAD (`silero_rs`), recording save (ffmpeg), permissions, device hot-swap |
| `whisper_engine/` | 3 500 | Whisper through `whisper-rs` with Metal / CoreML / CUDA / Vulkan features |
| `parakeet_engine/` | 3 100 | Parakeet through ONNX Runtime (`ort`) |
| `summary/` + provider folders | 7 800 + | Summary orchestration, OpenAI / Anthropic / Groq / OpenRouter / Ollama clients, built-in LLM through the `llama-helper` sidecar |
| `database/` | 1 800 | SQLite through `sqlx`, migrations |
| `api/` | 1 400 | Tauri commands for meetings, settings, search |

Frontend contract: about 140 distinct `invoke(...)` commands and 25 event names
(`transcript-update`, `audio-levels`, `recording-*`, `mic-*`, download progress, and others).

### 2.3 A sidecar already exists

The app already ships two sidecars in `tauri.conf.json` → `bundle.externalBin`:
`binaries/llama-helper` and `binaries/ffmpeg`.
`summary/summary_engine/sidecar.rs` starts `llama-helper` with `tokio::process::Command`,
talks JSON lines over stdin/stdout, sends pings for health, and kills it on app exit (`lib.rs:980`).
A Python sidecar can follow the same lifecycle pattern.

## 3. Reference: voicebox

Read from the source of version 0.7.1 (not run).

| Topic | How voicebox does it |
| --- | --- |
| Layout | `tauri/src-tauri/` (Rust shell, mostly `src/main.rs`), `app/src` (React + Vite UI), `backend/` (Python) |
| Python stack | FastAPI + uvicorn. Frozen entry `backend/server.py` takes `--data-dir --port --parent-pid --host`. SQLite through SQLAlchemy + alembic. pip + venv, Python 3.12 |
| Freezing | PyInstaller through `backend/build_binary.py`, many `--hidden-import` / `--collect-all` flags and custom hooks for torch / numpy |
| Target triple | `scripts/build-server.sh` copies the output to `binaries/voicebox-server-$(rustc --print host-tuple)` |
| `tauri.conf.json` | `externalBin`: `voicebox-server`, `voicebox-mcp`, `ffmpeg`, `ffprobe` |
| GPU | CPU `--onefile` binary is bundled. CUDA / ROCm `--onedir` builds (about 2 GB libs) are downloaded at runtime from GitHub Releases. Rust probes `--version` and falls back to CPU. MLX / MPS is inside the macOS binary |
| Start | `app.shell().sidecar("voicebox-server")` (`tauri-plugin-shell`) |
| Port | Fixed `17493`. Rust reuses a healthy server with the same version, else kills it |
| Readiness | Rust waits for `"Uvicorn running"` in stdout, timeout 120 s |
| Logs | Each stdout/stderr line is re-emitted as the Tauri event `server-log` |
| Stop | Unix: `kill -TERM` to the process group, then `kill -9`. Windows: `POST /shutdown`. Python also watches the parent PID and exits when the app dies |
| Frontend → Python | Direct `fetch` to `http://127.0.0.1:17493`. `invoke('start_server')` returns the URL. Typed client generated from `/openapi.json` |
| Streaming | SSE only (`EventSource`): model download progress, generation stream. No WebSocket |
| Security | No token. CORS + Origin/Host check (`backend/utils/request_guard.py`) for `tauri://localhost`, `https://tauri.localhost`, the Vite dev URL |
| Dev mode | `scripts/setup-dev-sidecar.js` writes placeholder binaries so Tauri compiles. The real server runs with `uvicorn --reload --port 17493`. In debug builds Rust uses that server when the placeholder exits |
| Rust keeps | System audio capture per OS, audio output, hotkeys, clipboard, permissions, updater, dialogs |
| Python owns | All ML (TTS, STT, local LLM), database, model downloads, MCP server |

Pain points visible in voicebox:

- Slow start of the frozen binary (torch imports), so the 120 s timeout and a `--version` fast path.
- macOS: entitlements `allow-jit`, `allow-unsigned-executable-memory`, `disable-library-validation` for the sidecar, plus a separate notarize step.
- Windows: `--noconsole` makes `sys.stdout` `None`; they patch it and wrap stdout against broken pipes.
- Much code to handle stale or orphan servers from older versions.
- Fragile PyInstaller config (hidden imports, hand-written hooks, `--no-deps` installs).

Key point for Meetily: voicebox also keeps audio capture in Rust. Python gets the ML, the data and the model downloads.
This is the same split as option B below.

## 4. Options

### Option A: full move of all logic to Python

Python does capture, VAD, transcription, summary and the database. Rust keeps only the window.

- System audio capture in Python is weak. macOS needs ScreenCaptureKit or a Core Audio process tap; Python bindings (`pyobjc`) work but are fragile. Windows WASAPI loopback needs `pyaudiowpatch` or similar. Linux needs PulseAudio monitor sources.
- macOS microphone and screen-recording permission prompts are tied to the signed app bundle. A separate Python process can get its own, confusing permission prompt.
- The real-time path (callbacks, ring buffers, VAD per 30 ms frame) is sensitive to the Python GIL and GC pauses.
- This option rewrites almost all of the 52 000 Rust lines.

Not recommended.

### Option B (recommended): hybrid, Rust for native I/O, Python for logic

Rust keeps what must be native. Python owns the "brain".

| Stays in Rust | Moves to Python sidecar |
| --- | --- |
| Window, tray, menus, updater, single-instance | Meeting / transcript / settings database (SQLite) |
| Audio device discovery and permissions | Transcription (`faster-whisper`, `whisper.cpp` bindings, or `onnx-asr` / NeMo for Parakeet) |
| Microphone + system capture, mix, resample | Summary orchestration and all LLM providers (`pydantic-ai`, `ollama`, `llama-cpp-python`) |
| VAD and recording save (mixed audio to file) | Search, export, model download / management |
| Sidecar lifecycle (start, health, stop) | Any new AI features (diarization, action items, RAG over meetings) |

Data flow:

1. Rust captures audio and keeps both outputs: the mixed recording and the VAD speech chunks.
2. Rust sends each VAD speech chunk (16 kHz mono f32) to Python over a local WebSocket or HTTP POST.
3. Python transcribes and pushes `transcript-update` messages back.
4. Rust forwards them as the same Tauri events, or the frontend reads them directly (see 5.3).

This keeps the audio guardrails in `AGENTS.md`: the recording path and the transcription path do not change.

### Option C: Python only for summaries and data

Move only `summary/`, provider folders, `database/` and `api/`. Keep Whisper and Parakeet in Rust.
This is the lowest-risk first step and the natural phase 1 of option B.

## 5. Target design for option B

### 5.1 Python service

- Project: `python-backend/` (new; do not revive `backend/` in place, it has Docker and whisper-server files that do not apply).
- Stack: FastAPI + uvicorn, `uv` for dependencies, `pydantic` models.
- Start: `meetily-own-backend --port <port> --data-dir <app data dir> --token <random>`.
- Bind to `127.0.0.1` only. Require the random token on every request (header `Authorization: Bearer`). Restrict CORS to the Tauri origin (`tauri://localhost`, `http://tauri.localhost` on Windows, the dev server URL in dev).
- Endpoints: `GET /health`, meetings CRUD, `POST /summaries`, `WS /transcribe` (audio in, segments out), model management with progress over SSE or WebSocket.

### 5.2 Packaging

- Freeze with PyInstaller (`--onedir` starts faster than `--onefile`; `--onefile` is simpler to list in `externalBin`).
- Name the output with the target triple, for example `meetily-own-backend-aarch64-apple-darwin`, and add `binaries/meetily-own-backend` to `bundle.externalBin`. Tauri picks the right file per platform.
- Add a build step next to the existing `llama-helper` staging (see `docs/BUILDING.md#first-run-sidecar-setup`).
- GPU today (Rust app): Whisper runs through `whisper.cpp` (`whisper-rs`). Release builds use Metal + CoreML on macOS and Vulkan on Windows (`.github/workflows/build-windows.yml`); Linux uses Vulkan or OpenBLAS (CPU) depending on the workflow. CUDA is only for users who build from source with `--features cuda`. Parakeet runs on CPU only (`CPUExecutionProvider` in `parakeet_engine/model.rs`). So the shipped app has no NVIDIA libraries today.
- Model weights are never in the binary. They are downloaded to the app data folder, as today.
- GPU builds: the size comes from the NVIDIA runtime libraries (cuBLAS, cuDNN, and others), not from models. PyTorch CUDA wheels carry 2–3 GB of them; `faster-whisper` (CTranslate2) and `onnxruntime-gpu` need cuBLAS + cuDNN (about 1 GB). Options:
  1. Do what the Rust app does today: the user installs the CUDA Toolkit / cuDNN, and the sidecar loads them at runtime. The sidecar stays small.
  2. Use `whisper.cpp`-based bindings with Vulkan (no NVIDIA libraries) or Metal on macOS.
  3. Download the GPU libraries on demand into the app data folder, next to the models (voicebox puts them in `{data_dir}/backends/cuda/`). The app installer stays CPU-sized. Before the import of the inference library, the sidecar adds that folder to the library search path (`os.add_dll_directory` on Windows; on Linux, preload with `ctypes` or start the sidecar with `LD_LIBRARY_PATH` set by Rust). The downloaded libraries must match the CUDA version the inference library was built against, so pin and check the version. macOS needs none of this.
  The NVIDIA driver is always on the user's machine and is never bundled.
  Avoid PyTorch in the sidecar.

### 5.3 Lifecycle and communication

- Rust picks a free port, generates a token, starts the sidecar (reuse the `SidecarManager` pattern or `tauri-plugin-shell` `sidecar()`), waits for `GET /health`, then exposes `get_backend_url` to the frontend.
- Rust kills the sidecar on exit and on crash restarts it with backoff.
- Frontend calls Python directly with `fetch` for data and summaries. Real-time audio stays Rust → Python, so the frontend does not need the audio.
- Keep the existing Tauri command names as thin Rust proxies during migration. Then the frontend changes area by area, not all at once.
- Dev mode: run `uv run uvicorn ... --reload` by hand on a fixed port, and let Rust skip the spawn when `MEETILY_BACKEND_URL` is set. Tauri needs the `externalBin` file at compile time, so stage a placeholder binary in dev (as voicebox `scripts/setup-dev-sidecar.js` does).
- Pass `--parent-pid` and let Python exit when the app process dies (voicebox watchdog). This prevents orphan servers after a crash.
- Use a random port plus a token, not a fixed port like voicebox. Meetily stores private meetings, so an Origin check alone is not enough against other local processes.
- Pass `--version` handling before heavy imports, so Rust can check the sidecar version cheaply.

## 6. Migration plan

| Phase | Scope | Effort (rough) |
| --- | --- | --- |
| 0 | Python sidecar skeleton: health endpoint, PyInstaller build, `externalBin`, Rust start/stop, token, dev mode | 3–5 days |
| 1 | Database + meetings/settings API in Python, same SQLite file and schema; Rust `api/` commands become proxies or the frontend calls HTTP | 1–2 weeks |
| 2 | Summary engine and LLM providers in Python; remove Rust provider clients and `llama-helper` (use `llama-cpp-python` or Ollama) | 1–2 weeks |
| 3 | Transcription in Python: Rust streams VAD chunks over WebSocket; Python runs Whisper / Parakeet; remove `whisper_engine/`, `parakeet_engine/` | 2–4 weeks |
| 4 | Cleanup: delete dead Rust modules, update `AGENTS.md`, `docs/architecture.md`, CI release jobs for 3 platforms | 1 week |

Each phase ships on its own. Stop after phase 2 if the transcription performance in Python is not good enough.

The detailed steps are in the [refactor plan](../architecture/refactor-plan.md). It adds a new first phase for the fork's own updates, so its phase numbers are 1 higher than in this table.

## 7. Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Binary size | Python runtime + inference libs add about 100–300 MB (CPU build, without models or NVIDIA libraries). Bundled NVIDIA runtime libs would add 1–3 GB (models are not bundled) | No PyTorch; load CUDA libs from the user's install, or use Vulkan / Metal |
| Startup time | Frozen Python with ML imports can take 3–10 s | Lazy imports, `--onedir`, show a "backend starting" state |
| macOS signing / notarization | Every `.so` / `.dylib` inside the sidecar must be signed with hardened runtime | Sign the PyInstaller output in CI before `tauri build` |
| Antivirus false positives on Windows | PyInstaller `--onefile` binaries are often flagged | Use `--onedir`, sign the binaries |
| Two languages, two build chains | CI gets slower and more complex | Keep the Rust part small and stable |
| Upstream merges | This repo is a fork; every phase diverges more from upstream Meetily | Decide if upstream sync still matters before phase 1 |
| Port / local API exposure | Other local processes can call the API | 127.0.0.1 bind, random token, strict CORS |

## 8. Recommendation

Use option B in phases. Start with phase 0 + phase 1 to prove the sidecar build and lifecycle on all target platforms.
Keep audio capture, VAD and the recording path in Rust permanently.
