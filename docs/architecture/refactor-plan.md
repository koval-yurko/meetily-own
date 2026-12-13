# Refactor plan: move Meetily logic to a Python sidecar

Status: done (2026-12-13). All phases are released; see [Final test (v0.6.20) and close-out](#final-test-v0620-and-close-out).
Date: 2026-12-06 (plan), 2026-12-13 (close-out).
Related: [System Design](system-design.md) (what the target is), [research report](../research/python-backend-sidecar.md) (why, options, risks).

This document lists the phases and steps of the refactor in order. The System Design describes the target. This plan describes how to get there.

**Decision (2026-12-06):** no local models. Transcription uses an external speech-to-text (STT) service: streaming over WebSocket for the live transcript, and an OpenAI-compatible batch API for import and re-transcription. Summaries use an external LLM (the request's "TTS" meant this summary model, as the user confirmed; no text-to-speech is planned). Whisper, Parakeet, the built-in summary model and `llama-helper` are removed. Details: [System Design section 9](system-design.md#9-external-stt-and-llm-no-local-models). Interface specification: [Model interfaces](model-interfaces.md).

**Decisions (2026-12-06):** the app is built and tested for **macOS only** (Apple Silicon). The fork **does not take changes from upstream Meetily** any more; it is a full refactor. The app is signed with the owner's **Developer ID Application** certificate (changed 2026-12-10; the first plan was a self-signed certificate). Notarization is optional and off (decided 2026-12-11, confirmed 2026-12-13; see [the close-out](#notarization-decision)).

---

## 1. Rules for all phases

1. **Each phase ships on its own.** After each phase, `master` builds, the app works, and the pipeline publishes a version (see [Phase 0](#phase-0-own-updates-and-auto-release)).
2. **The recording path does not change.** Audio capture, mix, VAD and the recording save stay in Rust in every phase. Recordings get mixed audio; transcription gets VAD-selected speech. Do not move or change this code as part of the refactor.
3. **Move area by area, behind the same contract.** Keep the existing Tauri command names as thin Rust proxies while an area moves. Then the frontend changes 1 area at a time, not all at once.
4. **One owner for the data.** In each phase, only 1 process writes a given table. When an area moves to Python, the Rust code for it stops writing in the same release.
5. **No downgrade.** Database migrations only go forward. Fix a bad release with a new, higher version.
6. **Test each phase in the Tauri app** on macOS before it goes to `master`: start the app, record a short meeting, see the live transcript, make a summary, restart the app. Use synthetic audio, not private meetings.
7. **Remove dead code in the same phase.** When an area moves, delete its Rust code in that phase or the next one. Do not keep 2 working copies.
8. **Download no models.** No phase adds a model download, and no verification run presses "Let's Go" in the current onboarding, because that starts the model downloads. Use synthetic audio and test accounts or self-hosted endpoints for the external services.

## 2. Phase overview

| Phase | Goal | Removes from Rust | Effort (rough) |
| --- | --- | --- | --- |
| [0](#phase-0-own-updates-and-auto-release) | pnpm 11.22.0; own update channel; each commit to `master` publishes a version | Nothing | 3–4 days |
| [1](#phase-1-sidecar-skeleton) | Python sidecar starts, stops and ships on macOS | Nothing | 3–5 days |
| [2](#phase-2-database-and-meetings-api) | Database and meetings/settings API in Python | `database/`, most of `api/` | 1–2 weeks |
| [3](#phase-3-summaries-and-llm-providers) | Summaries through an external LLM only, in Python | `summary/`, provider folders, built-in model, `llama-helper` | 1–2 weeks |
| [4](#phase-4-transcription) | Transcription through an external STT service; Rust streams speech chunks to Python | `whisper_engine/`, `parakeet_engine/`, transcription providers, model downloads | 2–3 weeks |
| [5](#phase-5-cleanup) | Delete dead code, update the docs | Old and unused modules | 1 week |
| [6](#phase-6-rust-does-native-work-only) | First launch and legacy import in Python; delete `backend/` | `database/`, `sqlx`, the profile commands | 2–3 days |
| [Close-out](#final-test-v0620-and-close-out) | Final test, upstream leftovers (Phase 7), dead code, CI | Unused modules and commands | 2 days |

Phases 1–5 are phases 0–4 of the [research report](../research/python-backend-sidecar.md#6-migration-plan). Phases 0 and 6 are new.

```mermaid
flowchart LR
    p0["0. pnpm 11, own updates<br/>+ auto-release"] --> p1["1. Sidecar<br/>skeleton"]
    p1 --> p2["2. Database<br/>+ API"]
    p2 --> p3["3. Summaries<br/>+ LLM"]
    p3 --> p4["4. External STT<br/>(STT-B: /v1/listen + batch)"]
    p4 --> p5["5. Cleanup"]
    p5 --> p6["6. Rust: native<br/>work only"]
```

---

## 3. Before you start

Do these before Phase 0. Items marked **decision** need the owner.

| # | Item | Why | Status |
| --- | --- | --- | --- |
| 1 | Commit and push the design documents and the `verify-meetily` skill. Merge them to `master` | Every phase card starts from `master` and reads these documents | Done 2026-12-09 (PR #1) |
| 2 | ~~Decision: which platforms~~ **Decided: macOS only (Apple Silicon)** | Windows and Linux builds, workflows and platform code are removed (Phase 0.1 and Phase 5) | Done 2026-12-06 |
| 3 | ~~Decision: upstream sync~~ **Decided: no upstream sync; full refactor** | No phase needs to keep upstream merges easy | Done 2026-12-06 |
| 4 | Run the test baseline on the dev Mac: `cargo test` in `frontend/src-tauri` and the bun tests in `frontend/tests`. Write down failures that exist today | A phase must not be blamed for old failures | Done 2026-12-08, see [Test baseline](#test-baseline) |
| 5 | ~~Use GitHub-hosted runners~~ **Decided 2026-12-10: the macOS release build runs on a self-hosted runner on the owner's Mac (`meetily-mac`), the same setup as `mastra-factory`.** The repository stays **public**, so a job-started hook, `if:` guards and the GitHub settings refuse every job that is not the owner's `release.yml` on `master`. The other jobs stay on GitHub-hosted runners. See [actions-runner/README.md](../../actions-runner/README.md) | Phase 0 builds on every commit to `master` | Done 2026-12-11: runner `meetily-mac` works; Release runs on `master` pass |
| 6 | Make the updater signing key pair, and store it as GitHub secrets and in a password manager | Phase 0 step 0.2 | Done 2026-12-10: key `B12D4828ACA26AD0`, secrets added (PR #2) |
| 7 | ~~Decision: Apple Developer certificate~~ **Decided 2026-12-10: the owner's Developer ID Application certificate (team `4FWU8YBV4X`) + notarization**, see Phase 0 step 0.2.5. Rejected: the self-signed certificate from 2026-12-06 | With an ad-hoc signature every build has a new identity, so macOS can ask again for Microphone and Screen Recording permission after each update. A Developer ID keeps 1 identity, and notarization removes the Gatekeeper warning on the first install | Done 2026-12-10: 6 secrets added. Changed 2026-12-11: the build does not notarize; notarization is an optional job after the release |
| 8 | Service access in a local `.env` made from [`.env.example`](../../.env.example) (`.env` is git-ignored). Services are fixed (2026-12-08): STT-B Whisper turbo and the own LLM endpoint. Have: `STT_STREAM_API_KEY` (gateway), `CLAUDE_OCP_URL`, `CLAUDE_OCP_KEY`. All 3 tested on 2026-12-08 (live, batch and LLM) | Phase 3 needs the LLM, Phase 4 the live STT. See [Model interfaces sections 9 and 10](model-interfaces.md#9-local-env-variables) | Done 2026-12-08 |
| 9 | ~~Pick the Python version~~ **Decided 2026-12-10: Python 3.13**, project layout `python-backend/` | Phase 1 freezes it with PyInstaller. PyInstaller support for new Python versions comes later | Done 2026-12-10 |
| 10 | Plan 1 Kanban card for each phase, each with its own branch and done-when checks from this plan | Small reviewable changes; each phase ships alone (rule 1) | Decided 2026-12-10: 1 card per phase, starting with Phase 1 |
| 11 | ~~Decision: app name~~ **Decided 2026-12-11: rename the app to Meetily-Own** so it installs next to the upstream Meetily without conflicts. Bundle identifier `work.kovalchuk.yurii.meetily-own-preview`, `Meetily-Own.app`, process `meetily-own`, recordings in `~/Movies/meetily-own-recordings`. Meetily-Own starts with empty data; it copies nothing from `com.meetily.ai` | The upstream app and this app must not share the app bundle, data dir, WebView storage, macOS permissions or recordings folder | Done 2026-12-11 (branch `rename-meetily-own`) |

Ready before this card: the toolchain on the dev Mac (cargo, cmake, pnpm, `llama-helper` staged), the [verify-meetily](../../.claude/skills/verify-meetily/SKILL.md) skill, draw.io for the diagrams, and the [model interfaces](model-interfaces.md).

### Test baseline

Run on 2026-12-08 on the dev Mac: macOS 26.6.1, Apple Silicon (arm64), rustc 1.99.1, bun 1.4.4. Code: commit `8379fc3` plus the test fix below. No model was downloaded.

| Suite | Command (from `frontend/`) | Result |
| --- | --- | --- |
| Frontend | `bun test ./tests` | 65 pass, 0 fail (15 files) |
| Rust | `cargo test --no-fail-fast` in `src-tauri` | 301 pass, 0 fail, 3 ignored (lib); 1 pass (other targets) |

The first run had 2 failures. Both were fixed on 2026-12-08:

1. `audio::device_detection::tests::test_builtin_mic_detection` expected `Unknown` for "MacBook Pro Microphone". On macOS, `detect` asks Core Audio first, and it returns `Wired` when the Mac has that built-in device. The test now checks that no name pattern matches and accepts `Wired` or `Unknown`.
2. `audio::incremental_saver::tests::test_checkpoint_creation` failed with "FFmpeg not found". FFmpeg is now installed on the dev Mac (`brew install ffmpeg`). The test needs FFmpeg on the `PATH` or next to the test binary.

The 3 ignored tests need real devices or audio files: `test_core_audio_capture`, `test_import_pipeline_decode_vad` and `test_system_audio_detector`.

Note: the shell of a coding agent does not read `~/.zshrc`. Put `/opt/homebrew/opt/rustup/bin` on the `PATH` before you run `cargo` there.

---

## Phase 0: own updates and auto-release

Why first: every later phase reaches the users through updates. The fork's builds now check the upstream releases. Details: [System Design section 8](system-design.md#8-updates-and-release-pipeline).

### 0.1 Upgrade pnpm from 9.15.9 to 11.22.0

Do this first, because it changes the same workflows as the release steps below.

pnpm 11 does not read the `"pnpm"` field in `package.json`. With the current files, `pnpm install --frozen-lockfile` stops with `ERR_PNPM_LOCKFILE_CONFIG_MISMATCH`. A local test on 2026-12-06 passed after the overrides moved to `pnpm-workspace.yaml`, and `pnpm-lock.yaml` did not change.

Steps:

1. Make `frontend/pnpm-workspace.yaml` with the 5 overrides from `frontend/package.json`: `prosemirror-model` 1.25.3, `prosemirror-state` 1.4.3, `prosemirror-view` 1.41.3, `prosemirror-transform` 1.10.4, `prosemirror-tables` 1.8.1.
2. Remove the `"pnpm"` field from `frontend/package.json`.
3. Add `"packageManager": "pnpm@11.22.0"` to `frontend/package.json`, so that `corepack` and the CI use the same version. pnpm 11 needs Node.js 22.13 or later, so the workflows set `node-version: '22'` (Node 20 crashes in `pnpm store path`).
4. Delete `build-linux.yml` and `build-windows.yml`, and remove the Linux and Windows entries from the matrix in `release.yml` and `build-devtest.yml` (macOS only). Then change `version: 9.15.9` to `11.22.0` in the `pnpm/action-setup` step of the remaining workflows: `build.yml`, `build-devtest.yml`, `build-macos.yml`.
5. Change the version in the docs: `AGENTS.md`, `docs/BUILDING.md` (2 places), `frontend/README.md` (4 places).
6. Check if pnpm 11 skipped dependency build scripts during the install. If a package needs its script, allow it in `pnpm-workspace.yaml`.

Done when:

- `pnpm install --frozen-lockfile` with pnpm 11.22.0 passes, and `pnpm-lock.yaml` does not change.
- `pnpm run tauri:dev` starts the app, and the bun tests in `frontend/tests/` pass.
- The CI build passes on macOS.
- `git grep 9.15.9` finds nothing outside this plan.

Status 2026-12-09: steps 1-6 done on the dev Mac. `pnpm install --frozen-lockfile` with pnpm 11.22.0 passes, and `pnpm-lock.yaml` does not change. No dependency has an install script, so `pnpm-workspace.yaml` allows none. The bun tests pass (65), and `tauri dev` starts the app. `build-test.yml` also lost its Linux and Windows entries. Open: the CI build on macOS. The workflow READMEs in `.github/workflows/` now describe macOS only.

### 0.2 Own update channel and auto-release

Status 2026-12-11: steps 1-6 are on `master` (PRs #2-#5). Tests run with `bun test --isolate`, because the test files leak globals into each other. The release build runs on the self-hosted runner `meetily-mac` and signs with the Developer ID. Release v0.6.11 is published with a valid `latest.json` (`darwin-aarch64`). Notarization is off in the build; an optional job after the release notarizes when the repository variable `NOTARIZE_AFTER_RELEASE` is `true`. Not verified yet: an update from an installed older build.

Steps:

1. Make an updater key pair with `pnpm tauri signer generate`. Add `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` to the GitHub secrets. Keep a backup of the key in a password manager.
2. In `frontend/src-tauri/tauri.conf.json`, set `plugins.updater.pubkey` to the new public key. Set `endpoints` to `https://github.com/koval-yurko/meetily-own/releases/latest/download/latest.json`. Set `version` to `0.6.0`.
3. In `.github/workflows/build.yml`, add a `version` input. Write it into `tauri.conf.json` before `tauri-action` runs.
4. In `.github/workflows/release.yml`:
   - Add `push: branches: [master]` with `paths-ignore` for `docs/**` and `**/*.md`.
   - Add a test job before the release job.
   - Make the version `<major>.<minor>.<github.run_number>`.
   - Publish the release (`draft: false`, `make_latest: true`) as the last step of `validate-release`.
5. Code signing with the owner's Developer ID and notarization:
   - Export `Developer ID Application: Yurii Kovalchuk (4FWU8YBV4X)` with its private key from Keychain Access as `.p12`.
   - GitHub secrets: `APPLE_CERTIFICATE` (base64 of the `.p12`), `APPLE_CERTIFICATE_PASSWORD`, `KEYCHAIN_PASSWORD` (temporary CI keychain), `APPLE_ID`, `APPLE_PASSWORD` (app-specific password), `APPLE_TEAM_ID`. `build.yml` finds the identity by "Developer ID Application"; `tauri-action` notarizes when the 3 `APPLE_ID` secrets are set.
   - `release.yml`: `sign-binaries: true`. `signingIdentity` in `tauri.conf.json` stays `"-"`, so local dev builds stay ad-hoc signed.
6. In `UpdateDialog.tsx` / `updateService.ts`, do not install while a recording is active.

Done when:

- A commit to `master` makes a published release with a valid `latest.json`.
- An installed older build of the fork finds the update, installs it and restarts.
- A commit with only documentation does not make a release.

### 0.3 Rename to Meetily-Own and a new README (docs only for the README)

Steps:

1. Rename the app so it installs next to the upstream Meetily: see item 11 in [Before you start](#3-before-you-start).
2. Replace the root `README.md`: say that this is a fork of [Meetily](https://github.com/Zackriya-Solutions/meetily), why the fork exists, and how to install it. Keep only the "Key Features in Action" section from the old README. Keep the MIT credit to the original project.

Done when:

- `README.md` names the original project and the reasons for the fork, and has no upstream download, PRO or community links outside the credit.
- Its local links resolve.

Status 2026-12-11: done in PR #6.

---

## Phase 1: sidecar skeleton

Goal: prove the Python build, the packaging and the process lifecycle on macOS. No feature moves yet.

Steps:

1. Make `python-backend/` (new; do not reuse `backend/`). Use FastAPI, uvicorn, `uv`. Add `GET /health` that returns the version, and a `--version` fast path.
2. Add the start arguments: `--port`, `--token`, `--parent-pid`, `--data-dir`, `--ffmpeg-path`. Bind to `127.0.0.1` only. Check the bearer token on every request. Allow CORS only for the Tauri origins.
3. Add the parent-PID watchdog: Python exits when the app process stops.
4. Freeze with PyInstaller as `meetily-own-backend-<target-triple>`. Add it to `bundle.externalBin` next to `llama-helper` and `ffmpeg`.
5. In Rust, add the backend sidecar manager: pick a free port, make a token, start the process, wait for `/health`, restart with backoff after a crash, stop it on exit. Add the `get_backend_url` command.
6. Add `prepare_for_update`: stop the sidecar before the updater replaces the app bundle.
7. Dev mode: when `MEETILY_BACKEND_URL` is set, Rust does not start the sidecar. Stage a placeholder binary so that `tauri dev` compiles.
8. CI: build the sidecar in `build.yml` before `tauri build`. Sign every `.so` and `.dylib` in the PyInstaller output with the same certificate as the app.

Done when:

- The installed app on macOS starts the sidecar, and the UI reads `/health` through `get_backend_url`.
- After the app stops or crashes, no `meetily-own-backend` process stays.
- An update from the previous version installs while the sidecar runs, and macOS does not ask again for Microphone or Screen Recording permission.
- The app start time and the installer size are measured and written in this document.

Status 2026-12-11 (branch `kanban/phase-1-python-sidecar-skeleton-for-meet-d368a2`): steps 1-8 done.

- `python-backend/`: Python 3.13, `uv`, FastAPI, uvicorn. PyInstaller makes 1 file (`--onefile`), because `bundle.externalBin` takes 1 file per sidecar. The bootloader unpacks Python to `$TMPDIR/_MEI*` at each start and removes it on exit.
- Change to step 2: the app gives the token in the env var `MEETILY_BACKEND_TOKEN`, not in `--token`. On macOS, every user can read process arguments with `ps`. `--token` stays for manual runs.
- The watchdog checks the app PID with `kill(pid, 0)` every second. `getppid()` does not work: in the onefile build the parent of Python is the PyInstaller bootloader.
- Rust starts the sidecar in its own process group, so a stop reaches the bootloader and Python: SIGTERM, then SIGKILL after 3 s. Restart backoff: 1 s, 2 s, 4 s, up to 30 s; back to 1 s after a run of 60 s.
- Signing: `scripts/build-backend.sh <identity>` passes `--codesign-identity` to PyInstaller, which signs every `.so` and `.dylib` it collects. Tauri signs the binary again with the hardened runtime. `build.yml` then starts the bundled binary and checks `/health`, so a library with a wrong signature fails the build.
- Dev: `scripts/stage-backend-dev.sh` stages a shell script that runs `python-backend/` with `uv run`. With `MEETILY_BACKEND_URL` (and `MEETILY_BACKEND_TOKEN`) set, the app starts no sidecar. See [BUILDING.md](../BUILDING.md#backend-sidecar-meetily-own-backend).

Measured on the dev Mac (macOS 26.6.1, Apple Silicon) with a local release build signed with the Developer ID (no notarization, no updater artifacts):

| Item | Value |
| --- | --- |
| DMG | 61.3 MB; v0.6.12 without the sidecar: 48.1 MB (+13.2 MB) |
| `Meetily-Own.app` on disk | 138 MB; `meetily-own-backend` is 16 MB of it |
| App start to healthy sidecar | 0.72 s from the log line "Starting application" to "Backend sidecar is healthy" (3 runs); about 1.0 s from `open` to the open port. The window does not wait for the sidecar |
| App quit (AppleScript `quit`, 3 runs) | No `meetily-own-backend` process and no `_MEI*` folder stays |
| App crash (`kill -9` of `meetily-own`) | The watchdog stops the sidecar within 2 s; no `_MEI*` folder stays |

UI check 2026-12-11: in the bundled release build, Settings → About shows "Backend: v0.6.0", read from `/health` through `get_backend_url`.

CI check 2026-12-11: Build Test run 48744580152 (GitHub-hosted macOS, Developer ID) built and signed the sidecar, built the app, and the bundled sidecar passed `codesign --verify` and answered `/health`. The repo allows only listed actions, so the workflows install `uv` with Homebrew (macOS) and `pipx` (Ubuntu), not with `astral-sh/setup-uv`.

Update test 2026-12-11 (installed releases, recipe in [verify-meetily](../../.claude/skills/verify-meetily/features/release-update.md)): v0.6.13 was installed from its DMG into `/Applications` and showed "Backend: v0.6.13". The first recording asked once for System Audio (Microphone was granted before); the owner allowed it. With the sidecar running, About → "Check for Updates" installed v0.6.14 and restarted the app. The old app and both old backend processes stopped, and the new app showed "Backend: v0.6.14". A recording after the update started with no macOS permission dialog. Quit and `kill -9` of the installed app left no backend process. The DMG of v0.6.13 is 64.3 MB (61.3 MB in the local build above).

Found in the update test: `UpdateDialog.tsx` called `downloadAndInstall` directly, so `prepare_for_update` did not run; the old app stopped its sidecar only in its exit handler, after the installer had replaced the bundle. Fixed: the dialog and `updateService` both use `installDownloadedUpdate`, which stops the sidecar before `install()` (not during a recording). This fix is proven by unit tests only; the next update between 2 releases that contain it shows it in the log ("Stopping the backend sidecar for an update").

---

## Phase 2: database and meetings API

Upstream sync is not needed (decision 2026-12-06), so the schema and the API can change freely. Keep only the migration path for existing user databases.

Steps:

1. In Python, add the SQLite repository for the same `meeting_minutes.db` file and the same schema. Run the existing schema migrations in Python and keep their history, so that existing user databases open without change.
2. Add the HTTP routes for meetings, transcripts, settings, search and export.
3. Move the frontend calls 1 area at a time from `invoke('api_*')` to `fetch` with the token. During the move, the Rust `api_*` commands can forward to Python.
4. The live transcript during a recording: Rust still writes the segments in this phase. Move that write to Python only in Phase 4, so that 1 process owns each table (rule 4).
5. Delete `frontend/src-tauri/src/database/` and the moved parts of `api/` when no caller is left.

Done when:

- An existing user database from the previous version opens, and all old meetings show.
- Create, rename, delete, search and export work through Python.
- `grep` finds no frontend call to a removed `api_*` command.

Status 2026-12-11 (branch `kanban/phase-2-database-and-meetings-api-in-the-5e9258`): steps 1-4 done, step 5 in part.

- The file is `<data-dir>/meeting_minutes.sqlite`; `meeting_minutes.db` is only the legacy import name (Rust copies it). The migrations moved from `frontend/src-tauri/migrations/` to `python-backend/src/meetily_backend/migrations/`. Python applies them in 1 transaction and writes the sqlx history table `_sqlx_migrations` with the same version, description and SHA-384 checksum. It refuses a changed or dirty migration, as sqlx does. Rust no longer runs migrations.
- Python never creates the database file, because Rust detects the first launch from its absence. Python migrates at start when the file exists. After Rust creates or imports the file in onboarding, it calls `POST /database/migrate` and waits, before it writes the default settings.
- Routes (bearer token, `127.0.0.1`): `GET/POST /meetings`, `GET/PATCH/DELETE /meetings/{id}`, `GET /meetings/{id}/metadata`, `GET /meetings/{id}/transcripts?limit&offset`, `GET /meetings/{id}/export` (Markdown), `GET /search?q=`, `GET/PUT /settings/model`, `GET /settings/api-key/{provider}`, `GET/PUT /settings/transcript`, `GET /settings/transcript/api-key/{provider}`, `GET/PUT /settings/custom-openai`. The JSON shapes are those of the old commands, so the UI types did not change.
- Frontend: `backendFetch()` in `backendService.ts` calls the sidecar; on a 401 or a network error it asks `get_backend_url` again once (the sidecar restarts with a new port and token). All callers of the 16 moved commands use it. "Copy transcript" now uses the export route. Removed Rust commands: `api_get_meetings`, `api_search_transcripts`, `api_get_meeting`, `api_get_meeting_metadata`, `api_get_meeting_transcripts`, `api_save_meeting_title`, `api_save_transcript`, `api_delete_meeting`, `api_get_model_config`, `api_save_model_config`, `api_get_api_key`, `api_get_transcript_config`, `api_save_transcript_config`, `api_get_transcript_api_key`, `api_get_custom_openai_config`, `api_save_custom_openai_config` (and the unregistered `api_delete_api_key`), with `repositories/transcript.rs` and the unused meeting and settings queries.
- `database/` stays: Rust still uses it for the summaries (Phase 3), audio import and retranscription (Phase 4), `open_meeting_folder`, and the default settings in onboarding. `api_get_model_config` and `api_get_transcript_config` stay as internal Rust reads (no longer Tauri commands) for the recording and transcription code. So rule 4 is not complete yet: Rust still writes `meetings` (summary rename, import), `transcripts` (import, retranscription) and `settings` (onboarding defaults). Phases 3 and 4 move these writes.
- Not moved: `api_test_custom_openai_connection` (an LLM call, Phase 3). A model change no longer stops the built-in `llama-helper` at once (the old Rust command did); Phase 3 removes `llama-helper`.
- `grep` check: every `api_*` string in `frontend/src` and `frontend/tests` is a registered command, except `api_get_auto_generate_setting`, which was already commented out in `lib.rs` before this phase.

Verified 2026-12-11 on the dev Mac (macOS 26.6.1, Apple Silicon):

- Tests: `uv run pytest` 17 passed, `cargo test` 304 passed, `bun test --isolate ./tests` 75 passed. The Python tests include a database at the 2nd migration with an old-format meeting (it opens, gets the other 8 migrations, and the meeting shows) and the checksum of the 1st migration as sqlx wrote it into a real database.
- A copy of the owner's database from the previous version (10 migrations applied by sqlx, 2 meetings) opened through the Python API with no change, and both meetings showed.
- In the dev app ([verify-meetily meetings](../../.claude/skills/verify-meetily/features/meetings.md)): the 2 old meetings showed; a synthetic recording created a meeting with 2 segments through `POST /meetings`; search found it; "Copy transcript" returned the Markdown export; rename and delete changed the row (checked in SQLite); Settings loaded.
- The signed release build showed the same meetings and stopped its sidecar on quit.
- First launch (`verify-meetily reset-data`, dev app, onboarding not started): Rust created an empty `meeting_minutes.sqlite`, then `POST /database/migrate` applied all 10 migrations (same checksums as sqlx), and Rust wrote the default `settings` and `transcript_settings` rows with no error. `models/` stayed empty.
- Legacy import: a data dir with only an old `meeting_minutes.db` (2 migrations, 1 meeting). The run found a bug older than Phase 2: `check_default_legacy_database` returns `<data-dir>/meeting_minutes.db`, and `import_legacy_database` copied that file onto itself, which truncated it to 0 bytes and lost the data. Fixed: the copy is skipped when source and target are the same file. After the fix, the meeting and its transcript were in the new `.sqlite`, and Python applied the other 8 migrations.

Measured with a local release build signed with the Developer ID (no notarization, no updater artifacts), as in Phase 1:

| Item | Phase 2 | Phase 1 |
| --- | --- | --- |
| DMG | 61.1 MiB (64.1 MB) | 61.3 MiB (64.3 MB) |
| `Meetily-Own.app` on disk | 138 MB; `meetily-own-backend` is 15.6 MiB | 138 MB; 16 MB |
| App start to healthy sidecar | 0.72 s (3 runs: 0.724, 0.725, 0.726 s); the database check at start is in this time | 0.72 s |
| App quit (AppleScript `quit`, 3 runs) | No `meetily-own-backend` process stays | Same |

---

## Phase 3: summaries and LLM providers

Steps:

1. In Python, add the summary service: templates and chunking for long transcripts. Implement the `LLM` interface from [Model interfaces section 4](model-interfaces.md#4-llm) with 1 adapter: an OpenAI-compatible chat client for the own endpoint (`CLAUDE_OCP_URL`, Bearer key). The endpoint has no Anthropic `/v1/messages`, so no Anthropic adapter is needed.
2. Remove the built-in model: the provider "Built-in AI (Offline, No API needed)", the summary-model download in onboarding (`builtin_ai_*` commands, `src/lib/onboarding-summary-model.ts`) and `llama-helper`.
3. Add `POST /summaries` and progress through Server-Sent Events. Change the summary screen from polling `api_get_summary` to SSE.
4. Store API keys in the OS keychain. The database keeps only provider names, URLs and model names. Do not write keys to logs.
5. In Settings → Summary and in onboarding, add the LLM settings (base URL, key, model chosen from `GET /v1/models`) and a "Test connection" button. Test `stream: true` on the endpoint; if it is not supported, report progress per chunk.
6. Delete `summary/`, `openai/`, `anthropic/`, `groq/`, `openrouter/`, `ollama/` and `llama-helper/`. Remove `llama-helper` from `bundle.externalBin` and from the sidecar setup in `docs/BUILDING.md`.

Done when:

- The own endpoint (`CLAUDE_OCP_URL`) makes a summary for a short synthetic meeting with the model from `CLAUDE_OCP_MODEL`.
- A summary failure (wrong key, no network) shows an error and leaves the transcript unchanged.
- Onboarding no longer downloads a summary model, and the installer does not contain `llama-helper`.

Status 2026-12-11 (branch `kanban/phase-3-summaries-and-llm-providers-in-t-da350b`): steps 1-6 done.

- Python (`python-backend/src/meetily_backend/`): `llm.py` is the `LLM` interface with 1 adapter, `OpenAICompatLLM` (`/models`, `/chat/completions`, Bearer). It maps errors to the kinds of [Model interfaces section 5](model-interfaces.md#5-errors) and retries `rate_limit`/`transient`/`timeout` after 1, 2 and 4 s. `summary.py` is the port of the Rust summary service: templates (moved from `frontend/src-tauri/templates/` into the package; custom ones in `~/Library/Application Support/Meetily-Own/templates/`), chunking (context size − 300 tokens, `CLAUDE_OCP_CONTEXT_TOKENS` or 100 000), the same prompts, translation or English normalization, and the summary rename of the meeting. A chunk that ends with `finish_reason = "length"` is summarized again in 2 halves. `summary_language.py` keeps the per-meeting summary language in `metadata.json` and detects the transcript language with `langdetect` (it replaces `whatlang`).
- Not ported: the English cache of the Rust service (it saved 1 LLM call when only the summary language changed).
- Routes: `POST /summaries` (202, `process_id`), `GET /summaries/{meeting}`, `GET /summaries/{meeting}/events` (SSE: progress per step, then the end state), `POST /summaries/{meeting}/cancel`, `PUT /meetings/{id}/summary`, `GET /templates`, `GET /templates/{id}`, `GET/PUT /meetings/{id}/summary-language`, `GET/PUT /meetings/{id}/detected-summary-language`, `POST /summary-language/detect`, `GET/PUT /settings/llm`, `POST /llm/models`, `POST /llm/test`. Removed: `/settings/api-key/{provider}` and `/settings/custom-openai`; the UI never reads a stored key.
- Keys: `settings.customOpenAIConfig` keeps the base URL, model and options; the key is in the keychain (`keyring`, service `work.kovalchuk.yurii.meetily-own-preview`, account `llm-api-key`). At start, the sidecar moves an old plain-text custom-openai key to the keychain and clears the key columns of the removed providers. Logs name the error kind, the HTTP status and the settings source (`env` or `settings`), never a key, prompt or transcript text. A job that was running when the sidecar stopped is marked failed at the next start.
- Frontend: the summary screen subscribes to the SSE stream (`backendEvents()` in `backendService.ts`) instead of polling `api_get_summary` every 5 s, and shows the progress text. Settings → Summary and the new onboarding step 3 "Connect your summary LLM" have Base URL, API key, Model (from `POST /llm/models`), Advanced, "Test connection" and Save. The provider list, Ollama, the built-in model manager and the summary-model download are gone.
- Rust: deleted `summary/`, `openai/`, `anthropic/`, `groq/`, `openrouter/`, `ollama/`, `repositories/summary.rs`, `repositories/transcript_chunk.rs`, `MeetingsRepository::update_meeting_name`, `api_test_custom_openai_connection` and the internal `api_get_model_config` (analytics reads the provider and model from `settings`). `complete_onboarding` takes no model and writes only the transcription settings; a fresh database gets provider `custom-openai` with no model. Rust no longer writes `summary_processes` or `transcript_chunks`. `llama-helper/` is deleted and removed from the Cargo workspace, `bundle.externalBin`, the CI workflows, the GPU scripts and BUILDING.md.
- Dev: `scripts/stage-backend-dev.sh` writes a placeholder that loads the repository `.env`, so `CLAUDE_OCP_*` override Settings in `tauri dev` (release builds ignore them).

Verified 2026-12-11 on the dev Mac (macOS 26.6.1, Apple Silicon):

- Tests: `uv run pytest` 34 passed (adapter against a fake OpenAI-compatible server on a real port, SSE job, wrong key, no network, cancel, keychain with an in-memory backend, key move, templates, languages); `cargo test` 185 passed (the summary tests left with the Rust code); `bun test --isolate ./tests` 85 passed.
- Own endpoint (`CLAUDE_OCP_URL`, model `claude-sonnet-5-5` from `CLAUDE_OCP_MODEL`): "Test connection" listed 15 models and `stream: true` works. The endpoint answers `text/event-stream`, but sends the text in 1 delta at the end, so the screen shows progress per step, not per word. In the dev app, "Regenerate Summary" on a synthetic meeting (Import Audio of `say` speech) made the summary in 4.0 s; the summary title renamed the meeting; the transcript rows did not change; the app log does not contain the key.
- Failure: with the LLM server stopped, the app showed "Error generating summary" and the toast "The LLM service is not reachable. Check the base URL and the network."; the transcript rows were byte-identical and the previous summary was restored. A wrong key in "Test connection" shows "The LLM service refused the API key. Check the API key in Settings."
- Settings → Summary saved the base URL and model in `settings` (no key) and the key in the keychain.
- First launch (`verify-meetily reset-data`): Welcome → Setup Overview → "Let's Go" → "Connect your summary LLM". `models/` stayed 0 B. Step 4 still downloads Parakeet until Phase 4.
- The frozen sidecar (`scripts/build-backend.sh`) loads the templates, `langdetect` and `keyring`, and answered `/templates`, `/summary-language/detect` and `/llm/test`.

Measured with a local release build signed with the Developer ID (no notarization, no updater artifacts), as in Phases 1 and 2:

| Item | Phase 3 | Phase 2 |
| --- | --- | --- |
| DMG | 61.9 MiB (64.9 MB) | 61.1 MiB (64.1 MB) |
| `Meetily-Own.app` on disk | 133 MB; `meetily-own-backend` is 18.8 MiB (+3.2 MiB: `httpx`, `keyring`, `langdetect` profiles); no `llama-helper` | 138 MB; 15.6 MiB |
| App start to healthy sidecar | 0.72 s (3 runs: 1.03 s for the first, cold run; 0.72, 0.72 s) | 0.72 s |
| App quit (AppleScript `quit`, 3 runs) | No `meetily-own-backend` process stays | Same |

---

## Phase 4: transcription

The STT service is fixed: STT-B Whisper turbo. Live transcript: the `/v1/listen` WebSocket (Deepgram-style messages). Import and re-transcription: `POST /v1/audio/transcriptions`. Both go through the same gateway with the same API key. A live test on 2026-12-08 gave the first partial 1.9 s after the audio start and the final 0.6 s after `Finalize` ([Model interfaces section 10](model-interfaces.md#10-test-results-2026-12-08)). A live session costs about $0.80 per GPU hour (L4).

Steps:

1. In Python, implement `StreamingSTT` and `BatchSTT` from [Model interfaces sections 2 and 3](model-interfaces.md#2-live-stt): the `/v1/listen` adapter (send `Finalize` at each VAD speech end, `CloseStream` on stop, handle `Reconnect` after 3,540 s and the gateway close at 3,600 s) and the OpenAI-compatible batch adapter. Call `GET /health` when a recording starts, because a cold start takes 1–4 minutes. Add the fake STT server ([section 8](model-interfaces.md#8-test-doubles)) first, and test the adapters against it.
2. Add `WS /transcribe` in the sidecar with the messages in [Model interfaces section 1](model-interfaces.md#1-audio-from-rust-to-the-sidecar-ws-transcribe), including the stream-time to recording-time mapping.
3. In Rust, add the transcription bridge: send each VAD speech chunk to the sidecar WebSocket. Forward each segment as the same `transcript-update` Tauri event, so the recording screen does not change.
4. On stop: drain the channel, send the last speech chunk, close the stream, wait for the last final segment, then complete. Keep the current flush behavior.
5. If the sidecar or the STT service is not available during a recording, the recording still saves. Show "Transcription unavailable" and offer re-transcription through the batch API after stop.
6. Use the batch client for file import and re-transcription. Python converts the file with the shared `ffmpeg` binary first.
7. Replace the onboarding download step ("Getting things ready") with the STT settings (gateway URL, API key, language) and "Test connection". Remove `parakeet_download_model` and the Settings → Transcription model download.
8. Move the transcript write to Python.
9. Delete `whisper_engine/`, `parakeet_engine/`, the Rust transcription providers and the model manager.

Done when:

- A 30-minute synthetic meeting records on macOS. The recording file is complete, and the live transcript arrives through the streaming STT.
- If the STT service is cut off during a recording (for example a wrong key or no network), the recording file is still complete, and re-transcription through the batch API makes the transcript afterwards.
- File import works through the batch API.
- A first run downloads nothing: the app data folder has no `models/` content after onboarding.

Status 2026-12-12 (branch `kanban/phase-4-transcription-through-the-extern-3633d8`): steps 1-9 done.

- Python (`python-backend/src/meetily_backend/`): `stt.py` has the error kinds of [Model interfaces section 5](model-interfaces.md#5-errors), `ListenStream` (the `/v1/listen` adapter: queue until `Status ready`, `Finalize` per VAD speech end, `CloseStream` on stop, `KeepAlive` every 5 s, reconnect after `Reconnect`, after a drop (1006 at 3,600 s, 1011, resets) and while warming (1013, HTTP 429/503), a 60 s queue with gap count, `TimeMap` for the stream-time to recording-time mapping) and `BatchSTT` (`POST /v1/audio/transcriptions`, `verbose_json`, retries: warming every 30 s up to 5 min, transient 1/2/4 s). Audio that got no final on a connection that closed is sent again on the next one. `transcribe.py` is `WS /transcribe` (the route checks the token itself; it calls `GET /health` at the start to wake the GPU container). `stt_settings.py`: `GET/PUT /settings/stt`, `POST /stt/test` (health up to 300 s, then 1 s through batch and live); gateway URL, language and diarize in `transcript_settings.sttConfig` (new migration `20261212000000`, which also clears the old plain-text STT keys), the key in the keychain (account `stt-api-key`); `STT_*` from `.env` override them in dev. `transcription_jobs.py`: `POST /imports`, `POST /retranscriptions`, SSE `GET /transcriptions/{job}/events`, `POST /transcriptions/{job}/cancel`; ffmpeg (`--ffmpeg-path`) makes 16 kHz mono WAV parts of 10 minutes or less (shortcut: cut at fixed marks, not at silence), the job writes the meeting and transcripts, `transcripts.json` and `metadata.json`. Removed: `GET/PUT /settings/transcript`.
- Rust: `audio/transcription/bridge.rs` replaces the worker pool. It sends each VAD chunk (always `speech_end: true`: 1 chunk is 1 whole speech segment) and forwards final segments as the same `transcript-update` event. On stop it sends `end` after the pipeline is drained and waits up to 30 s for `closed`; the flush behavior did not change. A failure emits `transcription-unavailable` once and the recording continues. Deleted: `whisper_engine/`, `parakeet_engine/`, the providers, `engine.rs`, `worker.rs`, `retranscription.rs`, the import job (`import.rs` keeps only the file dialog and validation), `hardware_detector.rs`, `config.rs`, the model checks before a recording, the model unload after stop, the language preference and `api_get_transcript_config`. Rust writes no `transcripts` and no `transcript_settings` rows any more (rule 4). `whisper-rs` and the GPU features stay in `Cargo.toml` until Phase 5 (the `tauri:dev:*` scripts name them).
- UI: onboarding step 4 "Connect your transcription service" and Settings → Transcription are the STT form (gateway URL, API key, language, speakers for batch, "Test connection"). The import and re-transcription dialogs use the sidecar jobs and have no model choice. After a recording whose live transcript failed, the save toast says so and the meeting page opens with the re-transcription dialog. The model managers, the download toasts, the model selector and the language modal are gone.
- `paseo.json`: new worktrees get the `.env` files of the main checkout.
- Review fixes (2026-12-12): an import uses a new folder (`_2`, `_3`, ...) when a meeting folder with the same name and minute exists, so a failed second import cannot delete the first one; a stop during a cold start waits at most 15 s in the sidecar and 30 s in Rust and then offers re-transcription; the first speech dropped from the 60 s queue is reported; a dropped handshake (`InvalidHandshake`) is retried like other transient errors; the re-transcription offer opens once (the `retranscribe` parameter is removed).

Verified 2026-12-12 on the dev Mac (macOS 26.6.1, Apple Silicon):

- Tests: `uv run pytest` 64 passed (adapters against the fake STT gateway on a real port: finals in recording time, `Reconnect`, drop and resend, warming 1013 and 429, wrong key, no network, 60 s queue, health and wake, batch retries and errors, the connection test; `WS /transcribe`, settings with the keychain, env override, import and re-transcription with ffmpeg); `cargo test` 127 passed; `bun test --isolate ./tests` 87 passed. The frozen sidecar (`scripts/build-backend.sh`) served `WS /transcribe` and passed "Test connection" against the fake gateway.
- Dev app with the fake gateway ([verify-meetily](../../.claude/skills/verify-meetily/SKILL.md)): first run Welcome → Overview → LLM (skipped) → STT form ("Test connection" ok, Save) → Permissions ("I'll do this later"); `completed: true`, and the data dir has no `models/` folder, also after the recordings and the import. A recording showed the live segments at their recording times. With the gateway stopped in the middle of a recording, the toast "Transcription unavailable" showed and the recording continued; the speech of the outage was sent when the gateway came back; after stop, the meeting opened with the re-transcription dialog, and the batch API replaced the transcript (`audio.mp4` complete, 48.0 s). Import of an MP3 made a meeting with its transcript.
- Dev app with the real STT-B service (`.env`), on the owner's choice a 3.5-minute recording instead of 30 minutes: "Test connection" passed after the cold start; 37 live segments arrived during the recording (Rust emitted all 37), `audio.mp4` is complete (213.6 s), and stop to saved took 11 s. Re-transcription of that meeting through the batch API took about 30 s (25 segments, 1.6–207.9 s). Import of a 7 s MP3 gave the spoken text exactly.
- Wrong key against the real STT-B service (the dev app on a sidecar started with `MEETILY_BACKEND_URL` and a wrong `STT_STREAM_API_KEY`): `/health` and `/v1/listen` answered HTTP 401, the app logged "Live transcription unavailable: auth" and showed the toast, the recording continued, and stop saved a complete `audio.mp4` (259.8 s) with 0 segments and opened the re-transcription dialog. After a restart with the right key, re-transcription through the batch API made 14 segments (2.2–259.4 s).
- Review fixes 2 and 6 in the dev app (2026-12-12, a fake gateway that accepts the connection and never answers, like a cold start): stop of a 19 s recording took 23 s from the click to "Recording saved successfully"; the sidecar gave up after 15 s ("no close 15 s after the stop"), Rust logged "Live transcription unavailable: timeout", the recording file was complete (19.2 s), and the meeting page opened "Retranscribe Meeting". After Cancel, Settings and its Back button (`router.back()`), the meeting page did not open the dialog again.
- Not done, by the owner's decision on 2026-12-12: the 30-minute recording. The owner chose a 3.5-minute recording against the real service instead, to save GPU time. `Reconnect` at 3,540 s and the gateway close at 3,600 s are tested only against the fake gateway.
- Found: the import validation in Rust (Symphonia) refused an M4A made by `say` ("No audio track found in file"), although ffmpeg reads it. Fixed after Phase 4 (2026-12-12): the validation reads the duration with the bundled ffmpeg (`ffmpeg -i`), the same program the import job uses, and `audio/decoder.rs` and the `symphonia` dependency are deleted. In the dev app the `say` M4A imported, and a text file named `.m4a` showed "This file has no audio that can be imported."

Measured with a local release build signed with the Developer ID (no notarization, no updater artifacts), as in Phases 1-3:

| Item | Phase 4 | Phase 3 |
| --- | --- | --- |
| DMG | 60.6 MiB (63.6 MB) | 61.9 MiB (64.9 MB) |
| `Meetily-Own.app` on disk | 128 MB; `meetily-own-backend` is 19.3 MiB (+0.5 MiB: `websockets`, the uvicorn protocol modules) | 133 MB; 18.8 MiB |
| App start to healthy sidecar | 0.93 s (3 runs: 1.34 s for the first, cold run; 0.93, 0.82 s) | 0.72 s (1.03 s cold) |
| App quit (AppleScript `quit`, 3 runs) | No `meetily-own-backend` process stays | Same |

---

## Phase 5: cleanup

Steps:

1. Delete dead Rust files. `lib_old_complex.rs` and `audio_v2/` are not declared as modules in `lib.rs` today. Check again for callers before you delete them.
2. Remove the Windows and Linux code: `audio/capture/` backends for WASAPI and PulseAudio, platform branches in `audio/devices/`, `sign-windows.ps1`, the Windows and Linux bundle settings in `tauri.conf.json`, and the Linux installer scripts and docs.
3. Remove Rust dependencies that are not used now (`whisper-rs`, `ort`, `sqlx`, the LLM clients). Note: `sqlx` stays, because `database/` still uses it for the first launch and the legacy database import. Also remove the GPU build features (`metal`, `coreml`, `vulkan`, `cuda`, `hipblas`, `openblas`) with their scripts (`scripts/auto-detect-gpu.js`, `tauri:dev:*` variants).
4. Update `AGENTS.md`, `docs/architecture.md`, `docs/BUILDING.md` and the source map for the new layout.
5. Update the System Design status from "proposal" to the real state.

Done when:

- `cargo build` has no warnings about unused modules or dependencies.
- The docs describe the code as it is.

Done 2026-12-12 (branch `kanban/phase-5-cleanup-dead-rust-code-whisper-r-cf9dce`): steps 1-5 done.

- Dead Rust code deleted: `src/lib_old_complex.rs`, `src/audio_v2/`, `audio/core-old.rs`, `recording_saver_old.rs`, `stt.rs`, `system_audio_stream.rs`, `recording_commands.rs.backup`, `build/onnxruntime.rs`, `examples/pulse_stress.rs`.
- Windows and Linux code deleted: the PulseAudio capture (`capture/pulse_linux.rs`, `pulse_enumerator.rs`), `devices/platform/linux.rs` and `windows.rs`, all `#[cfg(target_os = "windows")]` and `#[cfg(target_os = "linux")]` code, `src-tauri/scripts/sign-windows.ps1`, `tauri.windows.conf.json`, `scripts/install-linux.sh`, `vs_buildtools.exe` and `frontend/src/hooks/usePlatform.ts`.
- Build scripts deleted: `frontend/scripts/auto-detect-gpu.js`, `tauri-auto.js`, `load-env.ps1`, `frontend/build-gpu.*`, `dev-gpu.*`, `build.bat`, `build.ps1`, `build_backup.bat`, `clean_build_windows.bat`, `clean_run_windows.bat`, `src-tauri/CLEANUP_PLAN.md`.
- `Cargo.toml`: no `[features]` section (`metal`, `coreml`, `cuda`, `vulkan`, `hipblas`, `openblas`, `openmp`, `platform-default` are gone) and no Windows or Linux target sections. Removed direct dependencies: `whisper-rs`, `ort`, `ndarray`, `clap`, `tokio-util`, `async-trait`, `crossbeam`, `dashmap`, `sysinfo`, `regex`, `bytes`, `esaxx-rs`, `rayon`, `whatlang`, `objc`, `core-graphics`, `dasp`, `time`, the dev dependencies `infer`, `criterion`, `memory-stats`, `strsim`, `futures`, and the build dependencies `which`, `tar`, `xz2`, `sha2`. `sqlx` stays for `database/`. `ort` and `ndarray` stay in `Cargo.lock` as dependencies of `silero` (the VAD).
- `tauri.conf.json`: the bundle targets are `app` and `dmg`; no Linux or Windows bundle settings.
- `frontend/package.json`: `tauri:dev` is `tauri dev` and `tauri:build` is `tauri build`. The `tauri:dev:*` and `tauri:build:*` variants and `TAURI_GPU_FEATURE` are gone.
- `build.rs` links the macOS frameworks and downloads and caches `ffmpeg` (the macOS zip only). It has no GPU detection.
- Workflows (`build.yml`, `build-devtest.yml`, `build-macos.yml`): the Windows and Linux steps, Vulkan, DigiCert, the ONNX cache, "Determine build features" and the GGML portability steps are removed. The `verify-meetily` skill starts `pnpm tauri dev` without a GPU feature.
- Docs deleted: `docs/building_in_linux.md`, `docs/GPU_ACCELERATION.md`, `.github/workflows/ACCELERATION_GUIDE.md`, `.github/force-portable-ggml.cmake`, `.github/verify-portable-ggml.cjs` and its test. `AGENTS.md`, `docs/architecture.md`, `docs/BUILDING.md` and the other docs now describe the macOS app with the Python sidecar. The System Design status is updated.

Verified 2026-12-12 on the dev Mac: `cargo build` and `cargo test` have no warnings; `cargo test` 110 passed, 2 ignored (Phase 4 had 127; PR #11 deleted the 17 `decoder.rs` tests); `bun test --isolate ./tests` 87 passed.

- Also removed: the ignored `[patch.crates-io]` section of the member `Cargo.toml` (`Cargo.lock` already used `cpal` from crates.io), the never-read `recording_sender` and `state` fields in `pipeline.rs`, the unused import in `build/ffmpeg.rs`, the always-`Ok` ONNX check before a recording, and the unused `find_builtin_input_device` and `find_builtin_output_device`.
- `tests/unused_dependencies.rs` fails when `Cargo.toml` lists a crate that no Rust source uses (Cargo does not warn about this). It found `tauri-plugin-fs`: Rust never registered it and the UI never imported `@tauri-apps/plugin-fs`, so the crate, the JS package and the `fs:*` permissions in `tauri.conf.json` are removed.
- Leftover local-model names removed: the `AudioTranscriptionEngine` enum (Whisper variants), `ModelStatus` with its `parakeet` field in `onboarding.rs` (serde ignores the old `model_status` field, and a test checks that old status files still load), the unused `transcript_settings` reads and writes in `database/repositories/setting.rs` with the `localWhisper`/`parakeet` key mapping and `TranscriptSetting`, and stale Parakeet/`whisper_engine` comments. The database columns did not change. The empty `{ }` blocks left from the `cfg` removal are unwrapped; `tests/no_bare_blocks.rs` fails if such a block comes back.
- Dev app ([verify-meetily](../../.claude/skills/verify-meetily/SKILL.md)): without an STT key, a recording of 255 s showed "Transcription unavailable", continued, and saved a complete `audio.mp4` (255.0 s, speech audible). With the real STT-B service (`.env`), a 40 s recording showed the spoken text live (4 segments, 4 `transcripts` rows), and `audio.mp4` is complete (40.8 s).

Measured with a local release build signed with the Developer ID (no notarization, no updater artifacts), as in Phases 1-4. The whole release build (sidecar and app, warm Cargo cache) took 138 s.

| Item | Phase 5 | Phase 4 |
| --- | --- | --- |
| DMG | 60.0 MiB (62.9 MB) | 60.6 MiB (63.6 MB) |
| `Meetily-Own.app` on disk | 126 MiB (132 MB); main binary `meetily-own` 57.4 MiB (v0.6.16, before Phase 4: 64.7 MiB); `meetily-own-backend` 19.3 MiB | 128 MB; 19.3 MiB |
| App start to healthy sidecar (app log, 3 runs) | 1.23 s for the first, cold run; 1.03, 0.92 s | 0.93 s (1.34 s cold; 0.93, 0.82 s) |
| App quit (AppleScript `quit`, 3 runs) | No `meetily-own-backend` process stays | Same |

The start time did not change: the Python sidecar sets it, not the Rust binary.

## Phase 6: Rust does native work only

After Phase 5, the only data code left in Rust was the first launch and the legacy-database import (`database/`). It kept `sqlx` and split the database between Rust (create or import the file) and Python (schema, migrations, queries). This phase moves the rest to the sidecar. Then Rust does native work only: audio capture, mixing, VAD, the recording file, the tray, the permissions and the sidecar process.

Steps:

1. Move the first launch and the legacy import to sidecar routes, and call them from the frontend with `backendFetch()`. Keep in Rust only what needs native APIs (open a folder in Finder).
2. Remove `database/`, `state.rs` and `sqlx` from Rust. Keep the migration path for existing user databases (owner decision).
3. Delete `backend/` (the unsupported FastAPI archive) and the `backend/whisper.cpp` submodule. Update `AGENTS.md`, `README.md` and `CONTRIBUTING.md`.
4. Redraw `target-architecture.drawio(.svg)` for the final architecture.

Done when:

- Rust has no `sqlx` and no `database/` module.
- A fresh install and an import of an old `meeting_minutes.db` work in the dev app.
- `cargo test`, `uv run pytest` and `bun test` pass. The docs and diagrams match the code.

Done 2026-12-13 (branch `kanban/phase-6-rust-does-native-audio-only-move-df278f`): steps 1-4 done.

- New sidecar module [database_setup.py](../../python-backend/src/meetily_backend/database_setup.py): `GET /database/status` (`exists`: false on the first launch) and `POST /database/setup`. Setup imports the first legacy database it finds (`/opt/homebrew/var/meetily/`, `/usr/local/var/meetily/`, then `<data-dir>/meeting_minutes.db`), or creates a new one with the default `settings` row. It builds `meeting_minutes.sqlite.tmp`, runs all migrations and renames the file at the end, so a failed import leaves no file. A lock stops 2 calls at once. `POST /database/migrate` is removed (no caller).
- 2 kinds of legacy file. A file of the Rust/sqlx app (it has `_sqlx_migrations`) is copied with the SQLite backup API (it also takes pages still in the `-wal` file), then migrated. A file of the old FastAPI backend has no migration history, and its schema already has `folder_path` and the audio times, so migration 3 failed with "duplicate column name" (also in the old Rust flow, which used the same migrations). Its rows now go into a new, migrated file, column by column for the columns that both schemas have. `transcript_settings` is not copied: it holds settings of removed local models and plain-text keys that migration `20261212` clears. The old LLM keys in `settings` are removed after the copy, as for any migrated file (`move_keys_to_keychain`).
- Frontend: `OnboardingContext` calls `POST /database/setup` on mount and `GET /database/status`. The unused `DatabaseImport/` components (`LegacyDatabaseImport`, `HomebrewDatabaseDetector`; nothing imported them) are deleted, and with them the commands `select_legacy_database_path` and `detect_legacy_database`.
- Rust: `database/`, `state.rs`, `api/commands.rs` and `sqlx` are deleted. `api.rs` keeps `open_meeting_folder` (it reads `folder_path` from `GET /meetings/{id}/metadata` through the new `backend_sidecar::get_json`, which percent-encodes each path segment) and `open_external_url`. The meeting-end analytics read the summary model from `GET /settings/model`. The profile commands (`api_get_profile`, `api_save_profile`, `api_update_profile`) and `test_backend_connection`/`debug_backend_connection` are deleted, not moved: no frontend code called them, and they called the server of the deleted `backend/` on port 5167. The unused `url_origin_for_log` went with them.
- `backend/` (860 KB) and `.gitmodules` (only `backend/whisper.cpp`) are deleted.
- Follow-up cleanup (PR #14 and the next PR): every registered Tauri command now has a UI caller; `frontend/tests/lib/tauri-commands.test.ts` fails on a command without one (or without a written reason). Deleted, with the Rust code only they used: `open_database_folder`, `save_transcript`, `start_recording_with_devices`, `is_audio_level_monitoring`, `track_summary_generation_started`, `select_recording_folder`, `get_available_audio_backends`, 12 notification commands (permission, test, DND, consent, clear, stats, manual init), the 6 system-audio commands with `system_audio_commands.rs`, `system_detector.rs` and `capture/system.rs`, the 2 screen-recording permission commands and `reset_onboarding_status_cmd`. `track_meeting_ended` and `is_recording_paused` stay as plain Rust functions (recording stop and the tray call them). The crate `futures-channel` is removed.

Verified 2026-12-13 on the dev Mac: `cargo build` has no warnings; `cargo test` 111 passed, 2 ignored (Phase 5: 110; 1 new test for `route_url`), and the 4 tests in `tests/` pass (`unused_dependencies.rs` now passes without `sqlx`); `uv run pytest` 70 passed (7 setup tests replace the 1 test of `/database/migrate`, with the schema of the old FastAPI backend as a fixture); `bun test --isolate ./tests` 87 passed.

- Dev app, fresh install ([verify-meetily](../../.claude/skills/verify-meetily/SKILL.md), `reset-data`): the sidecar created `meeting_minutes.sqlite` with 11 migrations and the default `settings` row (`custom-openai`). Onboarding finished, and Settings showed the storage paths.
- Dev app, import: a synthetic `meeting_minutes.db` made with the old FastAPI backend's own `DatabaseManager` (1 meeting with `folder_path`, 1 transcript, `settings`) in the data dir. Onboarding imported it (11 migrations, settings kept), the meeting showed in the sidebar with its transcript, and "Open Recording Folder" opened its folder in Finder. Before the fix above, the same file left no `.sqlite` and the onboarding went on, as designed for a failed import.
- Dev app, import again after the `transcript_settings` change: the synthetic file also had a plain-text `openaiApiKey` in `settings` and a Deepgram row with a key in `transcript_settings`. After the import, `settings.openaiApiKey` is NULL, `transcript_settings` has 0 rows, neither key is in the bytes of `meeting_minutes.sqlite`, and the source `meeting_minutes.db` is unchanged. The STT step of onboarding showed the gateway from `.env`, not the old Deepgram setting.

## Final test (v0.6.20) and close-out

Result: **the refactor is done.** The released app works without local models, with the Python sidecar, on macOS (Apple Silicon) only.

### Final test (v0.6.20, 2026-12-12)

The owner's Mac ran the released build. Release run 49035412498 built v0.6.20 from commit `ff1d96e`.

- **Update:** the in-app update from v0.6.19 to v0.6.20 works, and the updater signature is valid.
- **Main paths:** meetings list, recording, summary, "Open Recording Folder", quit and a crash restart pass.
- **Transcription:** the live transcript and re-transcription work with the STT key saved in the Keychain. The installed app does not read `.env`.
- **Not tested:** a 30-minute recording. The owner deferred it on 2026-12-12.

### Close-out work after the final test

| PR | Change |
| --- | --- |
| #16, #17 | Phase 7: upstream Meetily leftovers are removed from the UI and analytics. The release build gets the PostHog key, and analytics stay off until the user turns them on. |
| #18 | The sidecar deletes the old local models (about 3.2 GB) and the stale `model_status` field once, at start. |
| #19 | Each pull request to `master` runs the Python sidecar tests. |
| #20 | Dead code is removed: about 9,900 lines in Rust, the frontend, the sidecar and the repository. `scripts/dead-code.sh` (knip, vulture, ruff F401) runs on each pull request as a check that does not block a merge. |
| This PR | All GitHub Actions move to their Node 24 majors: `checkout` v7, `github-script` v9, `setup-node` v7, `cache` v6, `upload-artifact` v7 and `pnpm/action-setup` v6. The release run had warned that Node.js 20 is deprecated. The README now describes the finished app, with new screenshots. The manual workflows `build-macos.yml` and `build-devtest.yml` are deleted: they did not build the sidecar, so a run failed. `pr-main-check.yml` is deleted too: it checked branches that do not exist. `build-test.yml` (a manual, signed run of `build.yml`) is the manual build now. |

### Notarization decision

The owner decided on 2026-12-13: **notarization stays off.** This confirms the decision of 2026-12-11.

- **Signing:** each release is signed with the Developer ID (team 4FWU8YBV4X). The build does not notarize (`build.yml` input `notarize=false`).
- **Effect:** `spctl` says "rejected, source=Unnotarized Developer ID". A DMG downloaded in a browser is blocked on the first start. The user clicks **Open Anyway** in System Settings → Privacy & Security once. The README describes this. In-app updates are not affected.
- **To change it:** set the repository variable `NOTARIZE_AFTER_RELEASE=true`. The post-release job then sends the DMG to Apple with `notarytool --no-wait`, so the release never waits for Apple.

### Owner decisions not made yet

These items stay as they are until the owner decides:

- **`AudioBufferPool`:** the pool is created but never used.
- **The capture backend choice:** the "ScreenCaptureKit" option is cpal on an output device.
- **`get_transcription_status`:** a stub that always returns an empty status.
- **RNNoise:** compiled in, but turned off.
- **The `recording-error` event:** Rust emits it, but no UI code listens for it.

