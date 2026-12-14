# Meetily verification map

This map is the source for verifying Meetily's user-facing behavior. Read this index before you drive the app. Then use the matching feature file as the recipe.

## Baseline preconditions

- Launch the dev build with `control-meetily launch` from the repo root. Require `ready:` and an all-`ok` `control-meetily doctor`. Test changes here first. Use a published release (`install-release`, `open-installed`) only for what the dev build cannot show ([release-update.md](./release-update.md)).
- A first-run baseline is `control-meetily reset-data` before `launch`. It moves the data dir aside and never deletes it.
- No models are installed on this machine, by decision. Since Phase 4, onboarding downloads nothing: step 3 is the LLM form, step 4 the STT form. Transcription needs an STT gateway: the real one from `.env`, or the fake one (see SKILL.md, "Download no models").
- Recording also needs Microphone and System Audio permission for the dev binary `target/debug/meetily`.
- Never drive an instance that this run did not start. `doctor` checks the process group.

## Driving conventions

- `C=.claude/skills/verify-meetily/scripts/control-meetily`.
- Find controls with `$C tree <filter>`. Act with `$C click <AXRole> "<exact text>"`. Wait with `$C wait-for "<text>"`, never with a fixed sleep.
- Commands are literal. Button text is case and punctuation exact (`Let's Go` has a straight apostrophe).
- Icon-only buttons have no accessible name. Their position comes from `tree` in the same run. Write it down in the report.

## Proof and skip reporting

- Run `$C shot <feature-id>-<step>` before and after each action. The folder holds the window PNG and the AX tree.
- Confirm a change with a second view: `onboarding-status.json`, `$C db "<sql>"`, files under `~/Movies/meetily-own-recordings/`, or `$C logs`.
- Record the feature ID and the entry point (button, sidebar, tray) with each artifact.
- If a precondition is missing (no model, no permission, no network), report the journey as failed with the reason. Do not use another path and call it verified.

## Feature entry contract

Each feature file has an H1 title, 1 paragraph, then exactly these H2 sections: `Sub-features`, `How to get to it (user POV)`, `Driving it with control-meetily`, `Gotchas`.

## Features

| Feature | File | Proven with this skill |
| --- | --- | --- |
| First-run onboarding | [onboarding.md](./onboarding.md) | All 5 steps with the STT step, proven 2026-12-12 (Phase 4, fake STT gateway); no `models/` folder after it |
| Record a meeting | [recording.md](./recording.md) | Start, live transcript, stop, "Transcription unavailable" and the re-transcription offer, proven 2026-12-12 (Phase 4) with the fake gateway and the real STT-B service |
| Meetings list and details | [meetings.md](./meetings.md) | `meetings-list`, `meetings-open`, export (copy), `meetings-search`, `meetings-rename`, `meetings-delete` proven 2026-12-11 (Phase 2, through the Python API) |
| Generate a summary | [summary.md](./summary.md) | `summary-llm-settings`, `summary-generate`, `summary-error` proven 2026-12-11 (Phase 3, fake LLM server and the own endpoint) |
| Settings | [settings.md](./settings.md) | `settings-open`, `settings-general` proven 2026-12-13 (needs onboarding completed) |
| Meeting detection | [meeting-detection.md](./meeting-detection.md) | All sub-features proven 2026-12-14 in the dev build with a fake Zoom bundle and a full-screen TextEdit; real calls and browsers not yet |
| Install a release and update it | [release-update.md](./release-update.md) | `release-install`, `release-sidecar`, `release-permissions`, `release-sidecar-stop` proven 2026-12-11 with v0.6.13 |

"Import Audio" (sidebar upload icon, beta flag `importAndRetranscribe`, default on) was proven 2026-12-12: "Select Audio File" opens the native macOS panel; drive it with Cmd+Shift+G, type the path, Return twice (see recording.md). The validation uses ffmpeg, so an M4A made by `say --file-format=m4af` imports as it is. The tray menu and the Notes page (`/notes`) are not mapped either.
