# Meeting detection: design

Date: 2026-12-14. Status: draft for review.
Research, decisions and spike results: [docs/research/meeting-detection.md](../../research/meeting-detection.md) (sections 2, 4 and 8). This document is the source for the plan; where the two differ, this document wins.

## 1. Intent

The user forgets to start Meetily when a call starts, and forgets to stop it when the call ends. Meetily must notice a call by itself, offer to record it with a good name, stop when the call ends, and let the user keep or throw away the result. The user must never be pulled out of a full-screen call.

## 2. Goals

- Detect a call in Zoom, Teams (new and classic), Slack, and in Chrome or Safari (Google Meet, Teams web, Zoom web) within about 3 s of the call start.
- Show a small Meetily window over the call (also over a full-screen call) with an editable meeting name and Start / Cancel.
- Stop a detector-started recording when the call ends, save it at once, then show a small window to rename it (Save) or delete it (Discard).
- One on/off switch in Recording settings, on by default.

## 3. Non-goals

- No automatic recording without a click. No per-app switches. No "never ask for this app" choice.
- No FaceTime, WhatsApp or other apps in this version.
- No mini recorder during the call (no timer, pause or stop in a small window). The tray shows the state and has Stop.
- No calendar names, no speaker labels (research doc sections 5 and 6).

## 4. Anti-goals (a failure even if it works)

- The main window appears during a call, or macOS switches the user away from a full-screen call.
- A manual recording is stopped or prompted about by the detector.
- A recording is lost because the app quit while a small window was open.
- A tab URL (it can hold a Zoom password, `pwd=`) is logged or stored.
- Discard leaves the audio on disk.

## 5. User flow

### 5.1 Call starts

Conditions: detection is on, no recording is running (manual or detected), and the detector reports `CallEvent::Started` for an app.

```
┌ Meetily-Own ───────────────────┐
│ Meeting  Zoom call          ✎  │
│               [Cancel] [Start] │
└────────────────────────────────┘
```

- The start window opens at the top right of the screen with the call's name in the field:
  - Zoom: "Zoom call". Teams: "Teams call". Slack: "Slack call".
  - Chrome or Safari: the name from the meeting tab ("Google Meet", "Microsoft Teams", "Zoom"). If no meeting tab matches, or the user refused Automation: "Google Chrome call" / "Safari call".
- The name shows as text with a small pencil button. The window does not take the keyboard focus when it opens, and Start and Cancel do not take it either: the call app keeps the keyboard.
- A click on the pencil turns the name into a text field and takes the keyboard focus, so the user can type. This is the only moment the window takes the focus.
- Start records with the shown name (an empty name: the default title from `generateMeetingTitle()`).
- Cancel closes the window for this call only. The next call in any app asks again.
- With no answer, the window stays until the call ends (`CallEvent::Ended`), then closes. Nothing is recorded.
- After Start, the window closes. The tray shows the recording state, as for a tray start.
- A second call that starts while a recording runs or while a start window is open: no second window.

### 5.2 Call ends (detector-started recording only)

- On `CallEvent::Ended` for the app whose call started the recording, Meetily stops the recording and saves the meeting at once, through the existing stop and save path (the same as a tray stop). The live transcript is part of that save.
- Then the end window opens:

```
┌ Meetily-Own ───────────────────────────┐
│ Call ended. Save this recording?       │
│ Meeting  [ Zoom call               ]   │
│                  [Discard]   [Save]    │
└────────────────────────────────────────┘
```

- The name is a text field the user can edit at once (the call is over, so the focus does not matter here).
- Save, or closing the window: keep the meeting. If the name changed, rename it (existing title update, `PATCH /meetings/{meeting_id}` in the sidecar).
- **The AI summary never changes the title of a detector-started meeting**, also when the title is the default ("Zoom call"). Today the summary job always overwrites `meetings.title` (`summary.py`, `run()`), and auto-summary starts after a recording save (`meeting-details/page.tsx`). Manual recordings keep today's behavior.
- Discard: delete the meeting (existing `DELETE /meetings/{id}`) and its recording folder (`folder_path` of the meeting). Ask nothing more.
- The window stays until the user acts. It never closes by itself.
- If the user stops a detector-started recording by hand (tray or main window) before the call ends, it is an ordinary stop: no end window.
- A manual recording is never stopped by the detector, and no end window opens for it.

## 6. Constraints (from the spikes)

- **The small windows are non-activating panels** made with `tauri-nspanel` (already a dev-dependency; becomes a normal dependency, `.plugin(tauri_nspanel::init())`). A normal window cannot appear over a full-screen call (spike 4). Settings that passed spike 4: `can_become_main_window: false`, `is_floating_panel: true`, `nonactivatingPanel` style, collection behavior `canJoinAllSpaces | fullScreenAuxiliary | stationary | ignoresCycle`, status window level, `accept_first_mouse(true)`.
- **Keyboard focus:** the start window must not take the focus on open or on a Start/Cancel click (spike 4 setting `can_become_key_window: false` does this). Only the pencil may make it the key window, so the user can type (for example `becomes_key_only_if_needed: true` with a text field that appears on the pencil click, or a panel class whose `canBecomeKeyWindow` is switched on for editing). Spike 4 tested only `can_become_key_window: false`; check the editing case early in the plan.
- **Close a panel** with `get_webview_panel(label)` → `to_window()` → `close()`, on the main thread. A direct `close()` crashes the app (spike 4).
- **Never call `focus_main_window`** from the detector path. The tray start and stop call it today (`tray.rs`); move the start and stop into shared functions that do not, and keep the focus call in the tray only (spike 5).
- **Start and save go through the hidden main window** (approach A, below). Spike 5 proved that the `autoStartRecording` flag plus `location.assign('/')` starts a recording in a hidden main webview, and that `recording-stop-complete` saves it, with the window hidden for 2 min.
- Detection: `CallDetector` in `frontend/src-tauri/src/audio/meeting_detection.rs` (already built and unit-tested) fed by a 1 s poll of `ca::System::processes()`, with `responsibility_get_pid_responsible_for_pid` to map helpers to apps (spike 1).
- Browser names: `osascript` once per browser call start, off the async runtime, guarded by `is running`; `meeting_name()` matches the URL. Add `NSAppleEventsUsageDescription` (Info.plist) and `com.apple.security.automation.apple-events` (entitlements). Never log or store a URL.
- Detection state lives in Rust. The setting is a `RecordingPreferences` field with `#[serde(default = "default_true")]`, and `Default` sets it to `true` (AGENTS.md: native preferences stay in Rust stores).

## 7. Approaches

| Approach | Trade-off | Decision |
| --- | --- | --- |
| **A. Reuse the hidden main window.** Start triggers the existing auto-start in the main webview with the edited name; the stop uses the existing stop and `recording-stop-complete` save. The small windows only ask. | Smallest change, proven in spike 5. Untested: a main window hidden for hours. | **Chosen** by the user (2026-12-14). No long hidden-window test before shipping (user decision): a failure after hours hidden is a known limit, fixed if it happens. |
| B. The small window records by itself (calls start/stop, runs the save). | Two webviews hold recording state and can disagree. | Rejected. |
| C. Rust starts the recording and asks the sidecar to save, no webview. | Independent of the hidden webview, but a large refactor, and it moves save ownership out of the frontend. | Rejected for this version. Fallback if A fails for long hidden times. |

## 8. Decided by the user (2026-12-13 and 2026-12-14)

- Ask before recording; the start window has an editable name, Start and Cancel.
- Unanswered start window stays until the call ends.
- Cancel = this call only.
- One on/off switch in Recording settings, on by default.
- Small windows are a second window, not the main window in a compact mode.
- After Start the window closes; the tray shows the recording.
- At call end: save at once, then the end window with an editable name, Save (default, also on close) and Discard (deletes the meeting and its audio).
- Watched apps: Zoom, Teams, Chrome, Safari (tested), Slack (untested). Browser names with the Automation permission.
- The start window shows the name as text with a pencil button; only the pencil takes the keyboard focus.
- The AI summary never replaces the title of a detector-started meeting.
- No long hidden-window test; approach C is not in this version.

## 9. Left to the builder

- How the edited name reaches the auto-start (for example a second `sessionStorage` key read by `useRecordingStart.ts` instead of `generateMeetingTitle()`).
- How Rust learns the saved meeting id and folder for the end window (for example an event or command from `useRecordingStop` after the save, carrying the id), and whether Discard deletes the folder in Rust (native file work) or in the sidecar. Delete only that meeting's `folder_path`, and only inside the configured recordings folder.
- One page with a mode (`/call-prompt?mode=start|end`) or two pages; the window labels and the capability in `tauri.conf.json`.
- Feedback for a start with the main window hidden beyond the tray state.
- Whether the end window disables Discard and Save until the save has finished.
- How the sidecar knows a meeting was detector-started, so the summary keeps its title (for example a column set when the detector start saves the meeting, or a flag on the summary request).

Calls made by the designer (correct them if wrong):

- If the save fails (for example the sidecar is down), the end window shows the error, offers no Discard, and keeps the audio folder.
- Detection does not run before onboarding is complete.
- Turning the switch off during a detector-started recording does not cancel its stop at the end of the call; it only stops new detections.
- The end window's name field is editable at once (the call is over).

## 10. Verification

- Unit tests: `CallDetector` and `meeting_name` (exist), the preferences default (`true` for old JSON without the field), the name choice for each app and for the browser fallbacks, the "one window at a time" and "never for a manual recording" rules.
- Python test: a summary of a detector-started meeting keeps its title; a summary of a manual meeting still sets the AI title.
- Dev build with `verify-meetily`: a full-screen stand-in call, start window shown over it, the call app keeps the focus after Start, pencil edit of the name, tray state, end of call, end window, Save with a new name (database title), Discard (no row, no folder). The main window stays hidden throughout.
- Signed build, by hand: a real Zoom or Teams call and a Meet tab in Chrome; the Automation prompt names Meetily; refusal gives "Google Chrome call".
