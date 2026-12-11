---
name: verify-meetily
description: Launch and drive the real Meetily desktop app (Tauri 2 dev build, Next.js UI in a WKWebView) on macOS through the Accessibility tree, and capture proof (window screenshots, AX tree dumps, app log, SQLite rows, files in the app data dir). Use when you change Meetily behavior and must show it works in the app, not only in tests: onboarding, recording, meetings list, summaries, settings.
---

# Verify Meetily

Everything goes through one script: `.claude/skills/verify-meetily/scripts/control-meetily` (below: `C=.claude/skills/verify-meetily/scripts/control-meetily`, run from the repo root). It drives the real window with System Events. It never uses test-only endpoints.

Feature recipes are in [features/README.md](features/README.md). Read the index, then the feature file you need.

## Machine prerequisites (macOS, checked 2026-12-06 on arm64)

- `cargo`/`rustc` from the Homebrew `rustup` keg. The script puts `/opt/homebrew/opt/rustup/bin` on PATH itself.
- `cmake` (whisper.cpp build), Xcode command line tools, Node, `npx`. The script runs pnpm as `npx pnpm@11.22.0` (the `packageManager` pin in `frontend/package.json`) through a shim in `/tmp/meetily-verify/bin`. The dependency overrides are in `frontend/pnpm-workspace.yaml`.
- `llama-helper` must be staged once: `cargo build -p llama-helper && cp target/debug/llama-helper frontend/src-tauri/binaries/llama-helper-$(rustc -vV | sed -n 's/^host: //p')`. `launch` refuses to start without it.
- Accessibility permission for the process that runs the agent (System Settings → Privacy & Security → Accessibility). Test: `osascript -e 'tell application "System Events" to count processes'` must not say "not allowed assistive access".
- Screen Recording permission for `screencapture` (used by `shot`).

## Launch

```bash
C=.claude/skills/verify-meetily/scripts/control-meetily
$C reset-data          # optional: first-run state. MOVES the data dir to /tmp/meetily-verify/data-backup-*; never deletes
$C launch              # default timeout 1800 s; a cold Rust build takes 10-20 min, a warm start about 30 s
```

`launch` does the following:
1. It refuses to start if a `meetily-own` process or port 3118 is already in use.
2. It starts `pnpm dev`, then requests `/`, `/settings`, `/meeting-details` and `/notes` until Next.js has compiled them.
3. It runs `pnpm tauri dev` with `beforeDevCommand` disabled and the GPU feature from `scripts/auto-detect-gpu.js` (`coreml` on Apple Silicon).

All of these processes are in 1 process group of their own. The script records the group's pid in `/tmp/meetily-verify/state/launcher.pid`, and the live log goes to `/tmp/meetily-verify/state/app.log`.

Ready means all of these are true:
- The `Meetily-Own` window exists.
- At least 1 labeled web button is visible.
- There is no "Unhandled Runtime Error" overlay.

`launch` prints `ready: ...` when this is so.

From an empty data dir, the app runs its database migrations at start and shows onboarding step 1 ("Welcome to Meetily"). No seed data exists. Meetings must come from a real recording or an import.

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
- **The data dir is not isolated.** The app has no env var or flag that changes the data dir. This is acceptable because the user develops on a different Mac from the one with the installed Meetily. Still, `launch` refuses to run beside another `meetily-own` process. `reset-data` only moves data aside.
- **Never press "Let's Go" in onboarding.** It starts downloading about 670 MB (Parakeet) and 1.2–2.6 GB (summary model). The user decided that no models are installed: the refactor replaces local models with external STT and LLM services (`docs/architecture/system-design.md` section 9). If a run started a download by mistake, `stop`, then delete `~/Library/Application Support/work.kovalchuk.yurii.meetily-own-preview/models/*` and report it.

## Helpers

- `scripts/control-meetily`: bash. `control-meetily help` lists all commands.
- `scripts/ax.js`: the JXA tree walker. Run it as `osascript -l JavaScript scripts/ax.js tree|press <role> <text>|set <role> <label> <value>`. `control-meetily` calls it for you.

Keep the map current with `/pstack:maintain-verification-skill`.
