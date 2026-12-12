# First-run onboarding

On an empty data dir, Meetily shows a 5-step setup (since Phase 3):
1. A welcome screen ("Welcome to Meetily-Own").
2. A setup overview that creates the database.
3. "Connect your summary LLM": base URL, API key, model, "Test connection" (no download).
4. The transcription model download (Parakeet, until Phase 4).
5. On macOS, the Microphone and System Audio permissions.

The main app shows only after `completed: true` in `onboarding-status.json`.

## Sub-features

- `onboarding-welcome`: step 1 "Welcome to Meetily" with the "Get Started" button.
- `onboarding-overview`: step 2 "Setup Overview" with "Let's Go". This step creates `meeting_minutes.sqlite` and runs the migrations.
- `onboarding-llm`: step 3 "Connect your summary LLM" with the LLM form and "Skip, set up later in Settings".
- `onboarding-download-start`: **forbidden on this project.** Step 4 "Getting things ready" downloads Parakeet (about 670 MB). Phase 4 replaces it with STT settings. No summary model is downloaded any more.
- `onboarding-download-done`: the "Continue" button becomes active after Parakeet finishes.
- `onboarding-permissions`: step 4 "Grant Permissions". It has the Microphone and System Audio rows, "Finish Setup", and the skip link "I'll do this later".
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
- **Stop here.** Do not press "Save" or "Skip": step 4 starts the Parakeet download. Run `$C shot onboarding-llm`, then `$C stop`. `models/` stays empty (0 B).
- **Side effects so far.** `onboarding-status.json` shows `"current_step": 2`. `meeting_minutes.sqlite` exists with its migrations applied: `$C db "select name from sqlite_master where type='table'"` lists `meetings`, `transcripts`, `summary_processes`, `settings` and `_sqlx_migrations`.
- **After refactor Phase 4 (not available yet).** The step after "Setup Overview" asks for the STT and LLM settings with "Test connection". Drive it with test endpoints, then the "Grant Permissions" step ("Enable" on each row, or `I'll do this later`; check roles with `$C tree "later"`), then confirm `"completed": true` and an empty `models/` folder. Update this recipe when that UI exists.

## Gotchas

- Step 4 (after the LLM step) starts real downloads at once. If it was pressed by mistake: `stop`, delete `models/*` in the data dir, and report it. No models may stay on this Mac.
- On a cold dev server, the first page load can fail with `ChunkLoadError` ("Unhandled Runtime Error"). `launch` warms the routes to prevent this. If the overlay still appears, `stop` and `launch` again. Cmd+R does not reload the webview.
- The "Continue" button shows only a spinner until Parakeet is ready. It has no accessible name before that.
- The summary model size depends on the machine's RAM (`src/lib/onboarding-summary-model.ts`). Do not assert the exact model name across machines.
- No env var or flag skips onboarding. Do not write `onboarding-status.json` by hand to skip it and call the feature verified.
