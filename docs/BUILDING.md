# Building Meetily from Source

This guide explains source builds on macOS (Apple Silicon), the only supported platform. Start with the build notes below, then use the macOS instructions.

## Build Notes

Install the committed frontend dependencies before building:

```bash
npm install -g pnpm@11.22.0
cd frontend
pnpm install --frozen-lockfile
```

Frozen installation keeps the lockfile and installed dependency set aligned. When intentionally changing dependencies, update and commit `pnpm-lock.yaml`.


## Development Commands and Debugging

### First-run sidecar setup

The app bundles 2 sidecars (`bundle.externalBin` in `tauri.conf.json`): `ffmpeg` and the Python backend `meetily-own-backend`. The Rust build script downloads and caches `ffmpeg` itself. Stage the backend once before the first `tauri dev` or `tauri build`, as described in the next section. There is no `llama-helper` any more: summaries use an external OpenAI-compatible LLM (Phase 3 of the [refactor plan](architecture/refactor-plan.md)).

### Backend sidecar (`meetily-own-backend`)

The app also bundles the Python backend sidecar from `python-backend/` (Python 3.13, `uv`). Tauri needs `frontend/src-tauri/binaries/meetily-own-backend-<host-triple>` before it compiles. Stage it with 1 of these commands from the repository root:

| Command | Result |
| --- | --- |
| `scripts/stage-backend-dev.sh` | A small shell script that runs `python-backend/` from source with `uv run`. Use it for `tauri dev`. Do not use it for a release build |
| `scripts/build-backend.sh [codesign-identity]` | The PyInstaller binary, the same as the release. With an identity, PyInstaller signs every `.so` and `.dylib` inside it |

The app starts the sidecar on a free port on `127.0.0.1`, gives it a random token in `MEETILY_BACKEND_TOKEN`, and stops it on exit. To run the backend yourself (for example with a debugger), start it and set the same values for the app:

```bash
cd python-backend
MEETILY_BACKEND_TOKEN=dev uv run meetily-own-backend --port 5170 \
  --data-dir "$HOME/Library/Application Support/work.kovalchuk.yurii.meetily-own-preview"
# in a second shell, from frontend/:
MEETILY_BACKEND_URL=http://127.0.0.1:5170 MEETILY_BACKEND_TOKEN=dev pnpm run tauri:dev
```

When `MEETILY_BACKEND_URL` is set, the app does not start the sidecar. Run the backend tests with `uv run pytest` in `python-backend/`.

Summaries: the sidecar calls the OpenAI-compatible LLM from Settings → Summary (base URL and model in the database, API key in the macOS keychain, service `work.kovalchuk.yurii.meetily-own-preview`). In dev (`uv run`, and the placeholder from `scripts/stage-backend-dev.sh`, which loads the repository `.env`), `CLAUDE_OCP_URL`, `CLAUDE_OCP_KEY`, `CLAUDE_OCP_MODEL` and `CLAUDE_OCP_CONTEXT_TOKENS` override the settings. Release builds ignore them.

Transcription: the sidecar calls the STT-B gateway from Settings → Transcription (gateway URL, language and speakers in the database, API key in the macOS keychain). In dev, `STT_BASE_URL`, `STT_STREAM_API_KEY`, `STT_LANGUAGE` and `STT_DIARIZE` from `.env` override the settings; then the gateway URL saved in Settings has no effect. The sidecar uses the bundled `ffmpeg` (`--ffmpeg-path`) for imports and re-transcriptions. For tests, `python-backend/tests/fakes/fake_stt_server.py` is a fake gateway. See [Model interfaces section 9](architecture/model-interfaces.md#9-local-env-variables).

The sidecar owns the database schema: it runs the migrations in `python-backend/src/meetily_backend/migrations/` on `<data-dir>/meeting_minutes.sqlite` at start, and keeps the sqlx history table `_sqlx_migrations`. Add a new migration there as `<version>_<description>.sql`; never edit an applied one (the checksum check refuses it). The sidecar creates the file only in onboarding: `POST /database/setup` imports the database of an older install (`meeting_minutes.db` from Homebrew or the data dir) or creates a new one, then migrates it. `GET /database/status` tells the first launch (no file). Without `--data-dir`, the meetings and settings routes answer 503.

After staging the backend sidecar, run application commands from `frontend/` with dependencies installed:

| Command | Purpose |
| --- | --- |
| `pnpm run dev` | Next.js UI development server at `http://localhost:3118`; native Tauri behavior requires the desktop app |
| `pnpm run tauri:dev` | Full Tauri development app (`tauri dev`) |
| `pnpm run tauri:build` | Desktop production build (`tauri build`): the `.app` and the `.dmg` |

The maintained command definitions are in [package.json](../frontend/package.json). The build has no GPU features: the app runs no local models.

Development builds already log `app_lib` at Debug level, normally to both the terminal and `logs-dev/` below the app data directory. No environment variable is needed for `pnpm run tauri:dev`.

Release builds normally log `app_lib` at Info level under `logs/`. To enable Debug logging, launch the installed executable with `MEETILY_DEBUG_LOG=1`. This does not restore Trace messages compiled out of release builds.

The app data directory is `~/Library/Application Support/work.kovalchuk.yurii.meetily-own-preview`.

Append `logs-dev/` for development builds or `logs/` for release builds. If the persistent log path is unavailable or unwritable, logging may fall back to a stream, so log files are not guaranteed.

`RUST_LOG` does not control Meetily's configured application logger; build tools or dependencies may handle it separately.

Inspect the terminal's Rust logs and the desktop app's developer tools when diagnosing frontend/native interaction. For audio problems, inspect the pipeline summaries and the transcription bridge lines (`Live transcription ...`) for dropped samples, speech-segment statistics, queue depth, and failures. Use synthetic audio and redact sensitive data before sharing diagnostics.

The `clean_run.sh` and `clean_build.sh` scripts are alternative launch paths, but inspect them before use: clean-run scripts can remove frontend dependencies and generated output. After sidecar preparation, prefer the commands above when you do not need a clean rebuild.

## Building on macOS

Meetily supports macOS on Apple Silicon only.

### 1. Install Dependencies

```bash
# Install Homebrew (if not already installed)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# Install required tools
brew install node pnpm uv
```

Install Rust from [rust-lang.org](https://www.rust-lang.org/tools/install). Stage the backend sidecar as described in [First-run sidecar setup](#first-run-sidecar-setup).

### 2. Build and Run

```bash
# Development mode (with hot reload)
pnpm run tauri:dev

# Production build
pnpm run tauri:build
```
