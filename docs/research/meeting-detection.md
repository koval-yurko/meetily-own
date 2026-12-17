# Meeting detection: plan and decisions

Status: implemented on branch kanban/meeting-detection-04b5b2 (plan docs/superpowers/plans/2026-12-14-meeting-detection.md). Dev-build results: section 8, "Implementation check".
Date: 2026-12-13.
Source: [Retranscript analysis](retranscript-analysis.md).

## 1. Goal

Detect a call when a known app uses the microphone, ask the user to record it, and stop the recording when the call ends.

## 2. Decisions

| Question | Decision |
| --- | --- |
| Record automatically or ask? | Ask. A small always-on-top start window shows the meeting name (a pencil button edits it), "Cancel" and "Start". |
| Stop when the call ends? | Yes, for recordings that the detector started, after the call ends and 60 s without speech. A manual recording is not stopped: a "Stop recording?" panel asks (2026-12-17, [Yogurt comparison](yogurt-comparison.md) section 5). |
| Browser call names (Google Meet, Teams, Zoom web) in the first version? | Yes. |
| Watched apps in the first version? | Zoom, Teams, Chrome, Safari (tested) and Slack (not tested). No FaceTime or WhatsApp. Decision 2026-12-13. |
| Browser call names need the Automation permission. Keep them? | Yes (decision 2026-12-13). Detection works without the permission; a refusal only changes the title to "Google Chrome call" or "Safari call". |
| Private API `responsibility_get_pid_responsible_for_pid`? | Acceptable. The app ships as a GitHub DMG, not on the Mac App Store. |

## 3. What exists already

- System audio tap: `frontend/src-tauri/src/audio/capture/core_audio.rs` (through `cidre`).
- The pinned `cidre` (rev `a9587fa`) has `ca::System::processes()`, `Process::pid()`, `bundle_id()`, `is_running_input()`, `is_running_output()` and `add_prop_listener_block()`. No new crate is needed.
- The `url` crate is already a dependency.
- Tray start and stop: `frontend/src-tauri/src/tray.rs` (`toggle_recording_handler`, `stop_recording_handler`).
- Auto-start in the UI: the `autoStartRecording` flag in `frontend/src/hooks/useRecordingStart.ts`; the title comes from `generateMeetingTitle()`.

## 4. First version: changes

1. **Detector** (`frontend/src-tauri/src/audio/meeting_detector.rs`, started in `lib.rs`).
   - Poll `ca::System::processes()` each 1 s. Add property listeners later if needed.
   - Map a helper process to its app with `responsibility_get_pid_responsible_for_pid` (`extern "C"`).
   - State machine per app: a call starts after 2 s of microphone input and ends 8 s after the input stops.
   - Watched apps: Zoom `us.zoom.xos`, Teams `com.microsoft.teams2` (new Teams, verified in spike 1) and `com.microsoft.teams` (classic Teams), Slack `com.tinyspeck.slackmacgap` (not tested in the spikes), Chrome `com.google.Chrome`, Safari `com.apple.Safari`.
   - Ignore our own PID. Our recorder also captures the microphone.
   - Slack and browsers must also play audio (`is_running_output`).
   - FaceTime and WhatsApp are not in the first version (decision 2026-12-13). Add them after a probe run.
2. **Shared start and stop.** Move the logic out of `tray.rs` into functions that the tray and the detector both call. The tray calls `focus_main_window` before a start and a stop; the shared functions must not, so the detector never shows the main window over a call (spike 5 in section 8).
3. **Prompt window.** Rust creates it with `WebviewWindowBuilder`: `always_on_top`, no decorations, `skip_taskbar`, `focused(false)`, `accept_first_mouse(true)`, about 320×90 px. Tauri flags alone do not show it over a full-screen call: it must be a non-activating `NSPanel` made with the `tauri-nspanel` crate, closed through `to_window()` (see spike 4 in section 8). It loads a new page `frontend/src/app/call-prompt/page.tsx` with "Cancel" and "Start". The panels need no capability entry (see the implementation check in section 8).
4. **Call title.** Pass the detected name (for example "Zoom call", "Google Meet") to the auto-start path instead of `generateMeetingTitle()`.
5. **Automatic stop** when the call ends, only for a recording that the detector started.
6. **Browser names.** Run `osascript` to read the tab URLs of Chrome and Safari. Match the host exactly with `url::Url`, never by substring. Add `NSAppleEventsUsageDescription` to `Info.plist` and `com.apple.security.automation.apple-events` to `entitlements.plist` (needed because `hardenedRuntime` is on). If the user refuses Automation, use "Google Chrome call" or "Safari call".
7. **Settings.** Detection on or off, and the watched apps. Store them in Rust: add `#[serde(default)]` fields to `RecordingPreferences` (`recording_preferences.json` in `tauri-plugin-store`) and a toggle to the existing `RecordingPreferences` UI. Detection is **on** by default: the field needs `#[serde(default = "default_true")]`, because a plain `#[serde(default)]` gives `false`, and `Default for RecordingPreferences` must set it to `true` too. Reason: only the Rust detector reads them, it runs at launch before the sidecar is healthy, and native preferences (recording, notifications, onboarding) already live in Rust stores. The Python `settings` table holds database data (STT, LLM).
8. **Tests.** A unit test for the state machine with fake time and process input. A manual test in a signed build, because permission prompts are not reliable in `tauri dev`.

## 5. Later: speaker tools

Not in the first version. Do this after meeting detection.

- **Own-voice labeling.** Find when the person at the microphone spoke and give those words the user's name. Other speech is "Others". Retranscript keeps the microphone and system tracks separate and uses this rule: floor -50 dBFS (or 3 times the quietest tenth, up to -20 dBFS); more than twice the leak from system audio; runs less than 300 ms apart merge; runs shorter than 200 ms are dropped.
- **Name Speakers.** A dialog plays a 4–8 s sample of each "Speaker N" and lets the user set a name. Several speakers can share one name. Undo is supported.
- **Needed change:** our transcription gets mixed VAD speech, not separate tracks. The pipeline must keep microphone activity times (per-track RMS) so that the words can be matched to them. Preserve both audio outputs (see `AGENTS.md`).

## 6. Not planned

These Retranscript features are out of scope:

- Calendar naming (EventKit, attendees).
- Model picker (OpenRouter model browser, favorites, per-recording model).
- OpenRouter account, regions and the Retranscript credit system.
- Telemetry (we have our own analytics with a consent switch).
- Subtitle export (SRT, WebVTT).

## 7. Risks

- The private API can change in a macOS update. Fallback: walk the parent process chain with `sysctl`.
- Safari uses a WebKit helper for the microphone. ~~Verify that the mapping returns Safari.~~ Verified in spike 1 (section 8).
- ~~Our `cidre` binding of the process list is not yet tested on this macOS version.~~ It works on macOS 26 (Darwin 25.6), see section 8.
- A browser reports one microphone flag for all its tabs. The detector cannot tell which tab uses the microphone. The tab URL check (spike 3) must give the name.

## 8. Spike results

Date: 2026-12-13. Mac: Apple Silicon, macOS 26 (Darwin 25.6). Tool: `frontend/src-tauri/examples/audio_process_probe.rs`, run from Terminal (not signed). It polls each 1 s, so all times have a 1 s resolution.

### Spike 1: process mapping

| Call | Process with the microphone | Bundle ID | Responsible app |
| --- | --- | --- | --- |
| Google Meet in Chrome | `pid 1728` | `com.google.Chrome.helper` | `com.google.Chrome` |
| Google Meet in Safari | `pid 67895` | `com.apple.WebKit.GPU` | `com.apple.Safari` |
| Zoom desktop app | `pid 68834` | `us.zoom.xos` | `us.zoom.xos` (the process is its own owner) |
| Microsoft Teams (new) | `pid 70664` | `com.microsoft.teams2.modulehost` | `com.microsoft.teams2` |

- `ca::System::processes()` and the `cidre` getters work. No permission prompt came up.
- `responsibility_get_pid_responsible_for_pid` maps both helpers to the correct browser. The Safari risk in section 7 is closed.
- The audio helper of Chrome stays in the process list when it is idle, with the same pid. A new list entry does not mean a new call.
- Zoom captures the microphone in its main process, not in a helper. `in` and `out` start in the same tick (21:22:27).
- **New Teams uses the bundle ID `com.microsoft.teams2`, not `com.microsoft.teams`.** Section 4 now watches both. The microphone is in the helper `com.microsoft.teams2.modulehost`, so the responsible-process mapping is required for Teams too.
- Teams also starts a second helper, `com.microsoft.teams2.helper`, with `in=0 out=1` for about 11 s after the call starts (21:27:31 to 21:27:42), probably for the join sound. Both helpers map to the same app, so the detector must merge all processes of one app into one state.
- `systemsoundserverd` (`pid 757`, `resp_pid=-1`) plays system sounds for 1 to 3 s (`in=0 out=1`), also during a call. It is not a watched app, so the detector ignores it.
- System daemons return `resp_pid=-1`. The detector must treat `-1` as "no owner" and use the process's own bundle ID.

### Spike 2: timings and mute

| Time | Event | Chrome flags | Safari flags |
| --- | --- | --- | --- |
| 21:13:53 | Meet opened in Chrome | `in=0 out=1` | |
| 21:14:00 | Microphone starts (7 s after output) | `in=1 out=1` | |
| 21:15:16 | Left the call | both `0` in the same tick | |
| 21:15:37 | Meet in Safari: microphone and output start together | | `in=1 out=1` |
| 21:16:25 | Left the call: input stops | | `in=0 out=1` |
| 21:16:27 | Output stops 2 s later | | both `0` |

- **Mute does not change the flag.** The microphone was muted for 20 s in each browser, and `in` stayed `1`. The log has no change during the calls (Chrome: 76 s, Safari: 48 s). The app keeps the microphone open while muted.
- **Mute per app** (reported by the tester, no log lines):

  | App | Flag while muted | Effect |
  | --- | --- | --- |
  | Meet in Chrome, Meet in Safari, Zoom | `in=1` stays | A mute cannot end the call. |
  | Teams (new) | `in=0` | With the 8 s rule, a mute of more than 8 s ends the call and automatic stop cuts the recording. |

- **Teams call end (log, same call as the spike 1 Teams log):**

  | Time | `modulehost` (microphone) | `helper` |
  | --- | --- | --- |
  | 21:28:01 to 21:32:03 | `in=1 out=1` for 4 min (no mute in this run) | not active |
  | 21:32:03, user leaves | `in=0 out=0` in the same tick | `in=0 out=1` (still on when the log stops) |

- **Rule change for Teams:** the input flag alone cannot end a Teams call, because a mute sets `in=0`. Proposal: for Teams, the call continues while **the process that had the microphone** (`modulehost`) has `out=1`. The call ends 8 s after that process has both `in=0` and `out=0`. Do not count the output of the other Teams helper: it plays sounds at the start (11 s) and still played after the leave, so it can keep a call open too long. Do not use this rule for browsers: a browser can play audio (for example a video) after the call.
- **Rule confirmed (reported by the tester):** during a Teams mute, `modulehost` keeps `out=1`. So the Teams rule above keeps the call open during a mute, and it ends the call when the user leaves.
- **Zoom call end (log):** a second Zoom call started at 21:32:39 (`in=1 out=1` in the same tick). When the user left at 21:32:56, `in` and `out` both went to `0` in the same tick. No Zoom helper stayed active.
- **Call end is clean** in Meet (Chrome, Safari), Zoom and Teams: the microphone process goes to `in=0` within 1 s after the user leaves.
- **Result for the design:** with Meet and Zoom, a mute does not end a call. Automatic stop is safe for them. Teams needs the rule above.
- The output can start before the input (Chrome: 7 s) and stop after it (Safari: 2 s). The start rule must use the input flag, and use the output flag only as the extra filter for browsers and Slack.

### Spike 3: browser tab URLs (Apple Events)

Tool: `frontend/src-tauri/examples/browser_tabs_probe.rs` with `--watch` (every 2 s), run from Terminal. Meeting codes below are replaced with placeholders.

| Browser | Tabs | Time per `osascript` call | Meeting tab found |
| --- | --- | --- | --- |
| Chrome | 20 | 296 to 366 ms (each call) | `https://meet.google.com/aaa-bbbb-ccc?authuser=0` → Google Meet |
| Safari, not running | 0 | 56 to 66 ms | no; the `is running` guard did not start Safari |
| Safari, first 2 calls after it started | 1 | 1420 ms, then 1052 ms | the first call came before the Meet page loaded |
| Safari, after that | 1 | 111 to 149 ms | `https://meet.google.com/ddd-eeee-fff?authuser=0&pli=1` → Google Meet |

- The script reads the tab URLs from both browsers. Automation was allowed for Terminal.
- The URL matcher accepts real Meet URLs with extra query parameters (`authuser`, `pli`).
- **Cost:** 1 call takes about 0.3 s for Chrome with 20 tabs, and up to 1.4 s just after Safari starts. The detector must run `osascript` off the async runtime (for example in `spawn_blocking`), and only when a browser call starts. It must not run on every 1 s poll.
- **More than 1 meeting tab:** a browser has 1 microphone flag for all tabs. If more than 1 tab matches, use a general name ("Google Chrome call").
- The script does not open a closed browser, and it prints only meeting tabs, so other tab URLs stay private.
- **Teams and Zoom on the web (Chrome, 19 tabs, about 0.3 s per call).** IDs and passwords are replaced:

  | Page | URL shape | Matcher result |
  | --- | --- | --- |
  | Teams on the web (call and other pages) | `https://teams.live.com/v2/` | Microsoft Teams |
  | Zoom web client, starting | `https://app.zoom.us/wc/start/webmeeting?fromPWA=1` | Zoom |
  | Zoom web client, in the meeting | `https://app.zoom.us/wc/<meeting id>/start?fromPWA=1&pwd=<password>` | Zoom |
  | Zoom web client, after the meeting | `https://app.zoom.us/wc/home?from=pwa` | not a meeting (fixed, see below) |

  - Teams on the web has the same URL for a call and for chat. The URL gives only the name. The microphone flag decides if there is a call, so this is enough.
  - The first matcher counted `/wc/home` as a meeting. The matcher now accepts only `/j/<id>`, `/wc/<id>/...`, `/wc/start/...` and `/wc/join/...`. The self-test has 23 cases.
  - **Privacy:** a Zoom meeting URL contains the meeting password (`pwd=`). The detector must never log or store a tab URL. It keeps only the meeting name. The probe now prints only the name and the host.
- Safari with no open window returns 0 tabs in about 0.12 s, with no error.

### Spike 4: prompt window over a full-screen call

Probe: `frontend/src-tauri/examples/prompt_window_probe.rs` (`--mode tauri|native|accessory|panel`, `--delay`, `--main-window`, `--close-after`). Test on 2026-12-14, macOS 26 (Darwin 25.6), 1 Retina display, dev build (not signed). A full-screen TextEdit window stood in for the call. Synthetic clicks (CGEvent) and screenshots checked the result.

| Mode | What it sets | Over the full-screen window | 1 click works | Active app after the click |
| --- | --- | --- | --- | --- |
| `tauri` | `always_on_top`, `visible_on_all_workspaces`, no focus (behavior `0x1`, level 5) | no (`isOnActiveSpace=false`) | - | - |
| `native` | + `canJoinAllSpaces`, `fullScreenAuxiliary`, `stationary`, `ignoresCycle` (`0x151`), status level 25 | no (`isOnActiveSpace=false`) | - | - |
| `accessory` | `native` + no Dock icon (`ActivationPolicy::Accessory`) | yes | yes, with `accept_first_mouse` | the call app (focus stays) |
| `panel` (first try) | `native` + the window class swapped to plain `NSPanel` by hand, `nonactivatingPanel` (style `0x8084`); Dock icon kept | yes | yes, with `accept_first_mouse` | our app (keyboard focus leaves the call) |
| `panel` (`tauri-nspanel` 2.1.1) | `native` + a real `NSPanel` subclass: `can_become_key_window: false`, `can_become_main_window: false`, `is_floating_panel: true`, `nonactivatingPanel`; Dock icon kept | yes | yes, with `accept_first_mouse` | **the call app (focus stays)** |

- A regular app (with a Dock icon) cannot put a normal window on the Space of another app's full-screen window, even with `fullScreenAuxiliary` and the status level. An `NSPanel` or an accessory app can.
- Without `accept_first_mouse(true)`, the first click only activates the window, and the button gets the second click.
- With a main window on the desktop, the screen stayed in the full-screen Space after the click, and after the prompt hid. No Space switch happened in any mode.
- `accessory` is not usable: the real app has a Dock icon, and in this mode the probe's main window moved onto the full-screen Space.
- The first `panel` try swapped the window class to plain `NSPanel` by hand. The click made our app active, and `close()` crashed the app (`Rust cannot catch foreign exceptions`).
- **Result: use `tauri-nspanel`** (crates.io, MIT or Apache-2.0, needs Tauri 2.8.5 or later; we have 2.11). With its panel, 1 click works, the call app keeps the keyboard focus, and the screen stays on the full-screen Space (test with `--main-window`, 2 runs).
- Close a panel with `get_webview_panel(label)` → `to_window()` → `close()`, on the main thread. `to_window()` sets the window class back first. A direct `close()` on the panel crashed the app the same way as the first try.
- Register the plugin with `.plugin(tauri_nspanel::init())`. The probe has the crate only as a dev-dependency; the app needs it as a normal dependency.

### Spike 5: recording with the main window hidden

Test on 2026-12-14 in the dev build (`control-meetily launch`), with the tray menu clicked through System Events. A full-screen TextEdit window stood in for the call. Speech: a synthetic `say` file played with `afplay`.

- The tray start and stop call `focus_main_window` (`tray.rs`), so the tray as it is shows the main window. Run 1, tray unchanged, window hidden for 2 min: the recording started about 1 s after the click, and the main window came back on screen.
- For runs 2 and 3, a temporary change (reverted) skipped `focus_main_window` in the tray start and stop when `MEETILY_SPIKE5_NO_FOCUS=1` was set.
- Run 2: window hidden for 2 min, full-screen TextEdit active. The start path (`sessionStorage` flag + `location.assign('/')` in the hidden webview) started the recording in about 1 s. The window stayed hidden, TextEdit stayed active and in full screen.
- Run 3, the full cycle hidden: start after 2 min, 25 s of recording with speech, tray stop. The meeting was saved 8 s after the stop (new `meetings` row, 2 `transcripts` rows that match the speech, `audio.mp4` 25.8 s, `metadata.json`, `transcripts.json`). The window stayed hidden, TextEdit stayed active in full screen.
- **Result:** macOS does not pause the hidden webview in a way that stops the start or the save. The detector can reuse the same start path and the `recording-stop-complete` save path, without `focus_main_window`.
- The "Recording saved successfully" toast shows in the hidden window, so the user does not see it. The detector needs other feedback for a start and a stop (for example the tray state or a system notification).

### Implementation check (2026-12-14, dev build)

A fake app bundle with Zoom's id that records the microphone stood in for the call; a full-screen TextEdit stood in for the call window (recipe: `.claude/skills/verify-meetily/features/meeting-detection.md`).

- Start window over the full-screen app 2-4 s after the call started; TextEdit stayed frontmost.
- Pencil, then typing: the text went into the start window and not into TextEdit; TextEdit stayed frontmost (the panel becomes key without activating Meetily).
- Start: the recording started in 1 s; no Meetily window visible; TextEdit stayed in full screen.
- Call end: "Call ended" 8 s after the fake call stopped; the recording stopped and saved; the end window opened; TextEdit stayed frontmost. A detected meeting has `keep_title = 1`.
- End window: typing works at once; Save renamed the meeting; Discard deleted the row and the recording folder.
- A manual recording during a call: no start window, no automatic stop; saved with `keep_title = 0`.
- "Detect calls" off: no start window; the log shows only "Meeting detection off: ignored call start in <bundle id>".
- The panels need no capability entry (Tauri 2.11 checks the ACL only for plugin commands, an app ACL manifest or a remote origin): invoke and the sidecar fetch worked from both panels.
- Not tested: real Zoom, Teams and Slack calls; browser calls and tab names (Automation prompt); the signed build; a second display.

### Not tested yet

- ~~Teams: how long the `helper` keeps `out=1` after the leave.~~ Not needed: only the process that had the microphone keeps a Teams call (unit test in `meeting_detection.rs`).
- Slack (mapping, mute, huddle end). It is in the first version without a test (decision 2026-12-13).
- Voice messages and dictation (they must not start a call).
- ~~Our own recorder in the list.~~ Not needed: the detector counts only the watched apps, so our microphone use cannot start a call.
- Spike 4 with a real call app (Zoom, Teams) in full screen, with a real mouse, and on a second display.
- Spike 3: the error when the user refuses Automation (expected `-1743`).
- Spike 3 in the signed app: does macOS ask the Automation permission for Meetily itself when Meetily runs `osascript`?
