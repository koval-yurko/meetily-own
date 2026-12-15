---
name: verify-meetily
description: Launch and drive the real Meetily-Own desktop app on macOS (the Tauri 2 dev build, or a published release installed into /Applications) through the Accessibility tree, and capture proof (window screenshots, AX tree dumps, app log, SQLite rows, files in the app data dir). Use when you change Meetily behavior and must show it works in the app, not only in tests: onboarding, recording, meetings list, summaries, settings, the backend sidecar, and the install and update of a release.
---

# Verify Meetily

Everything goes through one script: `.claude/skills/verify-meetily/scripts/control-meetily` (below: `C=.claude/skills/verify-meetily/scripts/control-meetily`, run from the repo root). It drives the real window with System Events. It never uses test-only endpoints.

Feature recipes are in [features/README.md](features/README.md). Read the index, then the feature file you need.

## Dev build first (owner rule 2026-12-12)

Test every change in the dev build (`launch`) before it is merged or released. Do not ask the owner whether to test, and do not propose "release, install, then test" in its place. The dev app starts its own sidecar from the worktree, and the worktree `.env` connects it to the real STT and LLM services. Propose a test of the installed release only when the dev build cannot show the change (for example signing, the DMG, the updater, or the bundled sidecar binary), and say why.

Exception: the dev build loads its pages from the Next.js dev server, so the CSP in `tauri.conf.json` does not apply there (proven 2026-12-15: a sample blocked by the CSP played in dev). For a change to the CSP, or to anything the CSP can block (media from `blob:`, workers, fonts, frames), also check a local build that serves its own pages: from `frontend/`, `npx pnpm@11.22.0 tauri build --debug --no-bundle` (about 2 minutes when warm, no signing), then start `target/debug/meetily-own` from the repo root. Quit it with Cmd+Q so it stops its sidecar. It shares the data dir with the dev build, so stop the dev build first.

## Machine prerequisites (macOS, checked 2026-12-06 on arm64)

- `cargo`/`rustc` from the Homebrew `rustup` keg. The script puts `/opt/homebrew/opt/rustup/bin` on PATH itself.
- Xcode command line tools, Node, `npx`. The script runs pnpm as `npx pnpm@11.22.0` (the `packageManager` pin in `frontend/package.json`) through a shim in `/tmp/meetily-verify/bin`. The dependency overrides are in `frontend/pnpm-workspace.yaml`.
- The backend sidecar must be staged once: `scripts/stage-backend-dev.sh` (a placeholder that runs `python-backend/` with `uv run` and loads the repository `.env`). `launch` refuses to start without it.
- Accessibility permission for the process that runs the agent (System Settings → Privacy & Security → Accessibility). Test: `osascript -e 'tell application "System Events" to count processes'` must not say "not allowed assistive access".
- Screen Recording permission for `screencapture` (used by `shot`).

## Launch

```bash
C=.claude/skills/verify-meetily/scripts/control-meetily
$C reset-data          # optional: first-run state. MOVES the data dir to /tmp/meetily-verify/data-backup-*; never deletes
$C launch              # default timeout 1800 s; a cold Rust build takes 10-20 min, a warm start about 30 s
```

`launch` does the following:
1. If the installed release (`/Applications/Meetily-Own.app`) is running, it quits it first (like Cmd+Q, so it stops its sidecar): the installed app and the dev build share the data dir. `reset-data` does the same. It refuses to start if another `meetily-own` process (for example a dev build of another worktree) or port 3118 is in use.
2. It starts `pnpm dev`, then requests `/`, `/settings`, `/meeting-details` and `/notes` until Next.js has compiled them.
3. It runs `pnpm tauri dev` with `beforeDevCommand` disabled.

All of these processes are in 1 process group of their own. The script records the group's pid in `/tmp/meetily-verify/state/launcher.pid`, and the live log goes to `/tmp/meetily-verify/state/app.log`.

Ready means all of these are true:
- The `Meetily-Own` window exists.
- At least 1 labeled web button is visible.
- There is no "Unhandled Runtime Error" overlay.

`launch` prints `ready: ...` when this is so.

From an empty data dir, the app runs its database migrations at start and shows onboarding step 1 ("Welcome to Meetily"). No seed data exists. Meetings must come from a real recording or an import.

## Installed release (no build)

Use this mode only for what the dev build cannot show: the signed release, its bundled backend sidecar, and the update between 2 releases (see "Dev build first"). Recipe: [features/release-update.md](features/release-update.md).

```bash
$C install-release [tag]   # default: the latest release. Moves an existing /Applications/Meetily-Own.app to /tmp/meetily-verify/app-backup-*
$C open-installed          # starts it, waits for the window and the backend sidecar
$C backend                 # app pid and backend processes; "ORPHAN" marks a backend whose app is gone
$C quit                    # quits like Cmd+Q, so the app stops its sidecar
```

`tree`, `click`, `click-at`, `wait-for` and `shot` work for the installed app too. `launch`, `doctor`, `logs` and `stop` are for the dev build only. The installed app logs to `~/Library/Application Support/work.kovalchuk.yurii.meetily-own-preview/logs/Meetily-Own.log`.

## Doctor

Run `$C doctor` first whenever something looks wrong. It is read-only and prints `ok`/`FAIL` for each of these checks:
- The launcher was started by this skill.
- The app process exists and is in our process group.
- The dev server is on port 3118.
- The window is present.

It also prints the number of labeled buttons, the branch and HEAD, and the database path. If any line is `FAIL`, do not drive the app: run `stop` and `launch` again.

## Drive

| Command | Effect |
| --- | --- |
| `$C tree [filter]` | Prints every labeled element as `role \| name \| description \| value \| x,y,w,h`. This is the selector source. |
| `$C click <AXRole> "<text>"` | Sends `AXPress` to the first element of that role whose name, description or title is exactly `<text>`. |
| `$C set AXTextField "<label>" "<value>"` | Sets the value of a text field. |
| `$C type "<text>"` / `$C key <keycode>` | Sends keystrokes to the focused element. |
| `$C wait-for "<text>" [timeout]` | Polls the tree until the text appears. Use it instead of `sleep`. |
| `$C db "<sql>"` | Runs a read-only query on `~/Library/Application Support/work.kovalchuk.yurii.meetily-own-preview/meeting_minutes.sqlite`. |
| `$C logs [n]` | Prints the end of the app log. |
| `$C click-at <x> <y>` | Clicks a screen point (points, not pixels). Use it for icon buttons with no accessible name. Take the point from a `shot` of the window: the PNG has 2 pixels per point, plus the window position from `tree`. |
| `$C wait-permission [timeout]` | If a macOS permission dialog is open, saves a screenshot, shows a macOS notification to the user and waits until they answer it. |

The tree walker is `scripts/ax.js` (JXA). AppleScript `entire contents` returns 0 elements for the WKWebView, so do not use it.

Prefer the visible text of buttons and headings ("Get Started", "Let's Go", "Settings", "Import Audio"). Many main-page controls are icon buttons with no accessible name: their text exists only in hover tooltips (`RecordingControls.tsx`). For those buttons, take the `x,y,w,h` from `tree` and note the position in the feature's Gotchas. Never guess a position.

## Evidence

- `$C shot <name>` writes `/tmp/meetily-verify/evidence/<timestamp>-<name>/window.png` (the window only) and `ax-tree.txt`. It prints the folder path.
- `stop` copies the app log to `/tmp/meetily-verify/evidence/last-app.log`.

Proof standards:
- Capture a `shot` before and after each user action. Record the action itself in your report as the exact command.
- Also check side effects that the screen does not show:
  - `onboarding-status.json`
  - database rows (`$C db`)
  - recording files in `~/Movies/meetily-own-recordings/<meeting>/` (`audio.mp4`, `transcripts.json`, `metadata.json`)
  - log lines
- Use only real user paths: clicks and the tray menu. Never `invoke()` a Tauri command to get past a step.
- Use synthetic audio only (for example `say -o /tmp/x.aiff "..."`). Never use private meetings.

## Cleanup

```bash
$C stop
```

`stop` sends TERM, then KILL, to our process group only. It never kills by process name. If another `meetily-own` process is still running, `stop` warns and leaves it alone.

Evidence stays in `/tmp/meetily-verify/evidence`. Earlier data dirs stay in `/tmp/meetily-verify/data-backup-*`. To return to the user's previous state, `stop`, then move the data dir back by hand.

## Isolation (read before running)

- **Only 1 instance can run.** The app uses `tauri-plugin-single-instance`, and the data dir is fixed by the bundle identifier `work.kovalchuk.yurii.meetily-own-preview`.
- **The data dir is not isolated.** The app has no env var or flag that changes the data dir. The dev build and the installed release (`/Applications/Meetily-Own.app`) on this Mac use the same data dir. Before testing, check for a running installed app and quit it: `launch` and `reset-data` do this for you (owner decision 2026-12-12). They still refuse to run beside any other `meetily-own` process. `reset-data` only moves data aside.
- **Download no models.** Since Phase 4, onboarding step 4 is the STT settings form ("Connect your transcription service"); no step downloads anything, so a run may finish onboarding. Check after it that `models/` in the data dir is empty. The live transcript, imports and re-transcriptions need an STT gateway: the real one through the repository `.env` (`STT_BASE_URL`, `STT_STREAM_API_KEY`; agents cannot read it), or the fake one: `python-backend/tests/fakes/fake_stt_server.py` (`make_app()` with uvicorn on a fixed port, base URL `http://127.0.0.1:<port>/modal`, key `good-stt-key`). With a `.env` that sets `STT_BASE_URL`, the dev app ignores the gateway URL saved in Settings.

## Helpers

- `scripts/control-meetily`: bash. `control-meetily help` lists all commands.
- `scripts/ax.js`: the JXA tree walker. Run it as `osascript -l JavaScript scripts/ax.js tree|press <role> <text>|set <role> <label> <value>`. `control-meetily` calls it for you.

Keep the map current with `/pstack:maintain-verification-skill`.
