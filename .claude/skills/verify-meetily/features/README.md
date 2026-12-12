# Meetily verification map

This map is the source for verifying Meetily's user-facing behavior. Read this index before you drive the app. Then use the matching feature file as the recipe.

## Baseline preconditions

- Launch the dev build with `control-meetily launch` from the repo root. Require `ready:` and an all-`ok` `control-meetily doctor`. To test a published release instead, use `install-release` and `open-installed` ([release-update.md](./release-update.md)).
- A first-run baseline is `control-meetily reset-data` before `launch`. It moves the data dir aside and never deletes it.
- No models are installed on this machine, by decision. Since Phase 3, onboarding downloads no summary model: "Let's Go" only opens the LLM step (step 3). The next step (4) still starts the Parakeet download until Phase 4, so do not go past the LLM step.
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
| First-run onboarding | [onboarding.md](./onboarding.md) | `onboarding-welcome` and `onboarding-overview`, proven 2026-12-06. `onboarding-download-start` was proven once, but it is now forbidden (no models) |
| Record a meeting | [recording.md](./recording.md) | Start, live transcript and stop proven 2026-12-11 on a data dir where the owner had installed Parakeet. Without a model: blocked until Phase 4 |
| Meetings list and details | [meetings.md](./meetings.md) | `meetings-list`, `meetings-open`, export (copy), `meetings-search`, `meetings-rename`, `meetings-delete` proven 2026-12-11 (Phase 2, through the Python API) |
| Generate a summary | [summary.md](./summary.md) | `summary-llm-settings`, `summary-generate`, `summary-error` proven 2026-12-11 (Phase 3, fake LLM server and the own endpoint) |
| Settings | [settings.md](./settings.md) | Blocked: needs onboarding completed |
| Install a release and update it | [release-update.md](./release-update.md) | `release-install`, `release-sidecar`, `release-permissions`, `release-sidecar-stop` proven 2026-12-11 with v0.6.13 |

Not mapped yet: "Import Audio" (sidebar, beta flag `importAndRetranscribe`, default on). Its file picker is a native macOS dialog outside the app window. The tray menu and the Notes page (`/notes`) are not mapped either.
