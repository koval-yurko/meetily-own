# First-run onboarding

On an empty data dir, Meetily shows a 5-step setup (since Phase 3):
1. A welcome screen ("Welcome to Meetily-Own").
2. A setup overview. The database already exists here: the app calls `POST /database/setup` when onboarding opens (since Phase 6).
3. "Connect your summary LLM": base URL, API key, model, "Test connection" (no download).
4. "Connect your transcription service": gateway URL, API key, language, "Test connection" (no download, since Phase 4).
5. On macOS, the Microphone and System Audio permissions.

The main app shows only after `completed: true` in `onboarding-status.json`.

## Sub-features

- `onboarding-welcome`: step 1 "Welcome to Meetily" with the "Get Started" button.
- `onboarding-overview`: step 2 "Setup Overview" with "Let's Go".
- `onboarding-database`: when onboarding opens, the sidecar creates `meeting_minutes.sqlite` (all migrations, default `settings` row), or imports a legacy `meeting_minutes.db` from the data dir or Homebrew (`/opt/homebrew/var/meetily/`, `/usr/local/var/meetily/`).
- `onboarding-llm`: step 3 "Connect your summary LLM" with the LLM form and "Skip, set up later in Settings".
- `onboarding-stt`: step 4 "Connect your transcription service" with the STT form and "Skip, set up later in Settings".
- `onboarding-permissions`: step 5 "Grant Permissions". It has the Microphone and System Audio rows, "Finish Setup", and the skip link "I'll do this later".
- `onboarding-complete`: the main page appears and `onboarding-status.json` has `completed: true`.

## How to get to it (user POV)

- Start the app with an empty data dir.
- The tray "Start Recording" item during onboarding shows only the toast "Please complete setup first". It is not an entry point.

## Driving it with control-meetily

Preconditions:

- `$C reset-data` then `$C launch`, with `ready:` printed and `$C doctor` all `ok`.
- No network access is needed for these steps. Do not start the model downloads.

- **Welcome.** Run `$C wait-for "Welcome to Meetily"` and `$C shot onboarding-welcome`. The tree has `AXHeading | Welcome to Meetily` and `AXButton | Get Started`. `onboarding-status.json` has `"current_step": 1`.
- **Overview.** Run `$C click AXButton "Get Started"`, then `$C wait-for "Setup Overview"`. The tree has `AXButton | Let's Go`.
- **LLM step.** Run `$C shot onboarding-overview`, `$C click AXButton "Let's Go"` and `$C wait-for "Connect your summary LLM"` (proven 2026-12-11). The step has the LLM form (see [summary.md](./summary.md)) and "Skip, set up later in Settings".
- **STT step (proven 2026-12-12).** Press "Skip, set up later in Settings" on the LLM step, then `$C wait-for "Connect your transcription service"`. Set the gateway with `$C set AXTextField "Gateway URL" "<url>"`. The API key field is a password field: `set` does not reach React. Click it (`click-at` the centre from `tree`) and `$C type "<key>"`. Then `$C click AXButton "Test connection"`, `$C wait-for "Connected" 330` (a cold real service takes 1-4 minutes) and `$C click AXButton "Save"`.
- **Permissions.** `$C wait-for "Grant Permissions"`, then "Enable" on each row or `$C click AXButton "I'll do this later"`.
- **Database (proven 2026-12-13).** At "Welcome to Meetily", `$C db "select provider from settings"` shows `custom-openai` and `$C db "select count(*) from _sqlx_migrations"` shows all migrations. Legacy import: after `reset-data`, put a synthetic `meeting_minutes.db` into the data dir before `launch`; after the welcome screen its meetings are in `$C db "select title from meetings"`, and the source file stays. A failed import leaves no `meeting_minutes.sqlite` (the app log has the Python traceback).
- **Side effects.** `onboarding-status.json` has `"completed": true`. The data dir has no `models/` folder. `$C db "select provider, sttConfig from transcript_settings"` shows `stt-b` and the URL without a key; the key is in the keychain (account `stt-api-key`). Delete a test key after the run: `security delete-generic-password -s work.kovalchuk.yurii.meetily-own-preview -a stt-api-key`.

## Gotchas

- After the first STT save, the dev sidecar (`python3.13`) can trigger a macOS keychain dialog for the app's keychain service. Only the user can answer it: notify them and wait until the `SecurityAgent` process is gone.
- On a cold dev server, the first page load can fail with `ChunkLoadError` ("Unhandled Runtime Error"). `launch` warms the routes to prevent this. If the overlay still appears, `stop` and `launch` again. Cmd+R does not reload the webview.
- The summary model size depends on the machine's RAM (`src/lib/onboarding-summary-model.ts`). Do not assert the exact model name across machines.
- No env var or flag skips onboarding. Do not write `onboarding-status.json` by hand to skip it and call the feature verified.
