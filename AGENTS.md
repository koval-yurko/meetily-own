# Agent Guide for Meetily

These instructions apply to AI coding agents working in this repository.

## Project Overview

- Meetily is a desktop application for macOS (Apple Silicon) for recording meetings, transcribing audio, and generating summaries.
- The supported app lives in `frontend/`: Next.js/React provides the UI, and the Rust/Tauri core handles native behavior, audio capture, mixing, VAD, and recording to file. The Python sidecar `meetily-own-backend` (`python-backend/`) owns the database, the meetings API, transcription, and summaries.
- Transcription and summaries use external services through the Python sidecar (`python-backend/`): the STT-B gateway (live `/v1/listen` and batch) and an OpenAI-compatible LLM. The app downloads and runs no model. Rust streams the VAD speech chunks to the sidecar (`WS /transcribe`).
- Frontend code invokes Tauri commands; Rust emits events that update frontend state. Preserve existing command contracts, event payloads, and state ownership.
- Rust does native work only. All data (database, first launch, legacy-database import, settings) belongs to the Python sidecar; do not add database code to Rust.
- Native behavior preferences (recording devices and folder, notifications, onboarding status, meeting detection) stay in Rust `tauri-plugin-store` files, such as `recording_preferences.json`; only native code reads them.

See [architecture and audio pipeline](docs/architecture.md), including [frontend/native communication](docs/architecture.md#frontend-and-native-communication) and [transcription and summaries](docs/architecture.md#transcription-and-summaries), and the [external STT and LLM interfaces](docs/architecture/model-interfaces.md).

## Development Commands

Use pnpm 11.22.0. Run these commands from `frontend/`:

Before running desktop dev/build commands, complete the [first-run sidecar setup](docs/BUILDING.md#first-run-sidecar-setup). Installing frontend dependencies alone does not stage the `meetily-own-backend` sidecar.

| Command | Purpose |
| --- | --- |
| `pnpm install --frozen-lockfile` | Install the committed dependency set |
| `pnpm run tauri:dev` | Run the full desktop app |
| `pnpm run tauri:build` | Build the desktop app for production |

Use the Tauri app for development and validation; a standalone Next.js server does not exercise native commands, audio, or permissions.

See [build and platform setup](docs/BUILDING.md) and [development commands and debugging](docs/BUILDING.md#development-commands-and-debugging) for prerequisites. After sidecar preparation, prefer the package scripts over clean-run wrappers, which can remove dependencies and generated output.

## Working in This Repository

- Read the relevant source before editing and follow existing patterns. Keep changes focused on the requested problem.
- Implement native behavior through existing Rust services and Tauri commands/events. Check callers and listeners when changing an interface.
- Check source and configuration before repeating technical examples or assumptions from documentation.

## Engineering Guardrails

- Preserve both audio outputs: recordings receive mixed audio, while transcription receives VAD-selected speech. A change to one path must not silently break the other.
- Preserve sample-rate conversions and the channel-drain/flush behavior during recording shutdown. Read the current pipeline and VAD implementation rather than assuming timing constants.
- Follow existing shared-state synchronization and async boundaries. Do not block async tasks or audio callbacks with expensive work.
- Use `perf_debug!()` and `perf_trace!()` for hot-path logging that should disappear in release builds. Keep pipeline and worker diagnostics aggregated rather than adding per-chunk logs.
- Reuse `AudioBufferPool` where applicable instead of adding avoidable audio-buffer allocations.
- Use Tauri path APIs for application files; do not hardcode platform-specific paths. Preserve platform permission handling.
- Use "microphone" and "system" consistently for audio-device roles. Keep errors user-friendly and logs diagnostic without exposing private meeting content.

## Source Map

| Area | Start here |
| --- | --- |
| Tauri entry point and command registration | [lib.rs](frontend/src-tauri/src/lib.rs) |
| Meeting persistence | Python sidecar: [db.py](python-backend/src/meetily_backend/db.py) (schema migrations), [meetings.py](python-backend/src/meetily_backend/meetings.py), [settings.py](python-backend/src/meetily_backend/settings.py); [transcription_jobs.py](python-backend/src/meetily_backend/transcription_jobs.py) (import, re-transcription); first launch and legacy-database import: [database_setup.py](python-backend/src/meetily_backend/database_setup.py) |
| Recording commands and lifecycle | [recording_commands.rs](frontend/src-tauri/src/audio/recording_commands.rs), [recording_manager.rs](frontend/src-tauri/src/audio/recording_manager.rs) |
| Device discovery and platform configuration | [devices/](frontend/src-tauri/src/audio/devices/) |
| Audio permissions | [permissions.rs](frontend/src-tauri/src/audio/permissions.rs) |
| Audio capture | [capture/](frontend/src-tauri/src/audio/capture/) |
| Mixing, resampling, and VAD | [pipeline.rs](frontend/src-tauri/src/audio/pipeline.rs), [vad.rs](frontend/src-tauri/src/audio/vad.rs) |
| Recording output | [recording_saver.rs](frontend/src-tauri/src/audio/recording_saver.rs) |
| Backend sidecar start, health and restart | [backend_sidecar.rs](frontend/src-tauri/src/backend_sidecar.rs), [python-backend/](python-backend/) |
| Audio file import (file dialog and validation) | [import.rs](frontend/src-tauri/src/audio/import.rs); the import job runs in [transcription_jobs.py](python-backend/src/meetily_backend/transcription_jobs.py) |
| Live transcription bridge (Rust → sidecar) | [transcription/bridge.rs](frontend/src-tauri/src/audio/transcription/bridge.rs) |
| STT adapters, `WS /transcribe`, STT settings | [stt.py](python-backend/src/meetily_backend/stt.py), [transcribe.py](python-backend/src/meetily_backend/transcribe.py), [stt_settings.py](python-backend/src/meetily_backend/stt_settings.py) |
| Summaries, templates and the LLM client (Python sidecar) | [summary.py](python-backend/src/meetily_backend/summary.py), [llm.py](python-backend/src/meetily_backend/llm.py), [llm_settings.py](python-backend/src/meetily_backend/llm_settings.py) |
| Recording UI and shared frontend state | [page.tsx](frontend/src/app/page.tsx), [SidebarProvider.tsx](frontend/src/components/Sidebar/SidebarProvider.tsx), [RecordingStateContext.tsx](frontend/src/contexts/RecordingStateContext.tsx) |

## Verification and Privacy

- Exercise the changed path in the Tauri app when application behavior changes. Check relevant platform permissions, devices, and the external STT and LLM settings for native/audio work.
- Use existing frontend tests under `frontend/tests/` and Rust tests for the affected subsystem. Inspect their runner and configuration before choosing commands; do not assume a `pnpm test` script exists.
- For documentation-only changes, check links and any changed commands or configuration rather than building the app unnecessarily.
- Report exactly what ran, observed results, the platform, and what remains untested. Never invent build, test, or hardware results.
- Use synthetic or redacted reproduction data. Never share private recordings, transcripts, credentials, or unredacted logs and attachments.

## Issues, PRs, and Authorization

- When preparing an issue or PR, read and follow [CONTRIBUTING.md](CONTRIBUTING.md) for duplicate searches, coordination with existing work, branch targets, review expectations, and submission requirements. Local-only edits and investigations do not require a GitHub duplicate search.
- Do not commit, push, create issues or PRs, or post comments without explicit user authorization for that action. Permission to edit locally is not permission to publish.
- Before requesting publication authorization, provide related issue/PR links, a concise change explanation, verification results, and known limitations.
