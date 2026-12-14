# Meeting Detection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Detect a call in Zoom, Teams, Slack, Chrome or Safari, offer to record it from a small window over the call, stop and save when the call ends, then let the user rename (Save) or delete (Discard) the meeting.

**Architecture:** A Rust thread polls the Core Audio process list each 1 s and feeds the existing `CallDetector`; a pure `DetectionFlow` turns call events into actions (show the start window, close it, stop the detected recording). Start and save reuse the hidden main window's existing path (approach A). The start and end windows are non-activating `tauri-nspanel` panels that load one Next.js page in two modes.

**Tech Stack:** Rust (Tauri 2.11, `cidre`, `tauri-nspanel` 2.1.1, `tauri-plugin-store`), Next.js/React (bun tests), Python sidecar (FastAPI, SQLite migrations, pytest).

**Spec:** [docs/superpowers/specs/2026-12-14-meeting-detection-design.md](../specs/2026-12-14-meeting-detection-design.md). Research and spike results: [docs/research/meeting-detection.md](../../research/meeting-detection.md) section 8.

## Global Constraints

- Watched apps and names: Zoom `us.zoom.xos` "Zoom call"; Teams `com.microsoft.teams2` and `com.microsoft.teams` "Teams call"; Slack `com.tinyspeck.slackmacgap` "Slack call"; Chrome `com.google.Chrome` meeting tab name or "Google Chrome call"; Safari `com.apple.Safari` meeting tab name or "Safari call".
- Call timing comes from `CallDetector` (start after 2 s, end 8 s after); do not change its rules.
- Never call `focus_main_window` from the detector path. Never show the main window during a call.
- Never log or store a tab URL. Log only the app bundle id and the meeting name.
- Close a panel only through `get_webview_panel(label)` → `to_window()` → `close()` on the main thread. Panels have no native close button (`decorations(false)`); a direct `close()` crashes the app.
- The start window never takes the keyboard focus, except after a click on its pencil button.
- Detection runs only when `meeting_detection_enabled` is true and onboarding is complete. Default: true (`#[serde(default = "default_true")]` and `Default`).
- The AI summary never changes the title of a meeting saved with `keep_title = true`.
- Discard deletes the meeting rows and its `folder_path`, and only a folder inside the configured `save_folder`.
- Rust runs blocking work (osascript, the Core Audio poll) off the async runtime, on its own thread.

## Review Focus

1. The call ends while the user edits the name in the start window: the window closes, nothing is recorded (Task 3 test `call_end_closes_open_start_window`).
2. The user starts a manual recording while the start window is open: the window closes, and the later call end stops nothing (Task 3 test `manual_recording_while_prompt_open_closes_it`).
3. `osascript` hangs or the user refused Automation: the poller is not blocked; the name falls back after at most 3 s (Task 4 test `browser_name_falls_back_on_error`, and the timeout in `browser_meeting_name`).
4. The sidecar is down when the call ends: the end window shows the error, has no Discard, and the audio folder stays (Task 6 page test `end_window_without_meeting_id_shows_error`).
5. A `folder_path` outside `save_folder` (or a `..` path) reaches Discard: it is refused and nothing is deleted (Task 2 test `refuses_folder_outside_save_folder`).

---

### Task 1: Detection setting

**Files:**
- Modify: `frontend/src-tauri/src/audio/recording_preferences.rs` (struct at line 13, `Default` at line 32, tests at line 500)
- Modify: `frontend/src/components/RecordingSettings.tsx` (interface at line 12, a new Switch after the notification toggle near line 236)
- Test: same Rust file, `mod tests`

**Interfaces:**
- Produces: `RecordingPreferences.meeting_detection_enabled: bool`; `fn default_true() -> bool` in the same file.

- [ ] **Step 1: Write the failing tests**

```rust
#[test]
fn old_preferences_json_turns_meeting_detection_on() {
    let json = r#"{"save_folder":"/tmp/r","auto_save":true,"file_format":"mp4"}"#;
    let p: RecordingPreferences = serde_json::from_str(json).unwrap();
    assert!(p.meeting_detection_enabled);
}

#[test]
fn default_preferences_turn_meeting_detection_on() {
    assert!(RecordingPreferences::default().meeting_detection_enabled);
}
```

- [ ] **Step 2: Run, expect a compile failure (no field)**

Run: `cd frontend/src-tauri && cargo test --lib recording_preferences`
Expected: FAIL, "no field `meeting_detection_enabled`".

- [ ] **Step 3: Add the field** `#[serde(default = "default_true")] pub meeting_detection_enabled: bool`, set `true` in `Default`.

- [ ] **Step 4: Run the tests**

Run: `cargo test --lib recording_preferences`
Expected: PASS.

- [ ] **Step 5: Add the UI switch.** Add `meeting_detection_enabled: boolean` to the TS interface and its initial state (`true`). Add a row like the notification toggle: title "Detect calls", text "Ask to record when a call starts in Zoom, Teams, Slack, Chrome or Safari", a `Switch` that saves through the existing `savePreferences`.

- [ ] **Step 6: Commit**

```bash
git add frontend/src-tauri/src/audio/recording_preferences.rs frontend/src/components/RecordingSettings.tsx
git commit -m "feat(meeting-detection): detection on/off setting, on by default"
```

### Task 2: Keep the title and delete the folder

**Files:**
- Create: `python-backend/src/meetily_backend/migrations/20261214000000_add_meeting_keep_title.sql`
- Modify: `python-backend/src/meetily_backend/meetings.py` (`NewMeeting` line 29, `create_meeting` line 65)
- Modify: `python-backend/src/meetily_backend/summary.py` (`run()`, the title `UPDATE` near line 474)
- Modify: `frontend/src/services/storageService.ts` (`saveMeeting` line 40)
- Create: `frontend/src-tauri/src/audio/recording_folder.rs`; register in `audio/mod.rs` and the command list in `lib.rs`
- Test: `python-backend/tests/test_summary.py`, Rust `mod tests` in `recording_folder.rs`

**Interfaces:**
- Produces: `NewMeeting.keep_title: bool = False`; `storageService.saveMeeting(title, transcripts, folderPath, keepTitle = false)`; new `storageService.renameMeeting(meetingId: string, title: string): Promise<void>` (`PATCH /meetings/{id}` with `{ title }`) and `storageService.deleteMeeting(meetingId: string): Promise<void>` (`DELETE /meetings/{id}`), the same calls `Sidebar/index.tsx` makes at lines 190 and 246; Tauri command `delete_recording_folder(folder_path: String) -> Result<(), String>`; pure `fn folder_inside(folder: &Path, root: &Path) -> bool`.

- [ ] **Step 1: Write the failing Python test** (reuse the `configure`, `run` and `llm` helpers of `test_summary_of_a_short_meeting`, with a meeting created with `keep_title: True` and title "Zoom call")

```python
def test_summary_keeps_a_kept_title(app_client, llm):
    # meeting posted with {"meeting_title": "Zoom call", "keep_title": True, ...}
    ...
    assert evs[-1]["status"] == "completed"
    assert app_client.get(f"/meetings/{meeting_id}").json()["title"] == "Zoom call"
```

- [ ] **Step 2: Run it**

Run: `cd python-backend && uv run --frozen pytest -q tests/test_summary.py -k kept_title`
Expected: FAIL (title is "Weekly budget sync").

- [ ] **Step 3: Implement.** Migration: `ALTER TABLE meetings ADD COLUMN keep_title INTEGER NOT NULL DEFAULT 0;`. `create_meeting` writes `body.keep_title`. In `summary.run()` update `meetings.title` and `transcript_chunks.meeting_name` only when `keep_title = 0`; the event's `meetingName` then carries the kept title.

- [ ] **Step 4: Run the Python suite**

Run: `uv run --frozen pytest -q`
Expected: PASS, including the existing `test_summary_of_a_short_meeting` (a normal meeting still gets the AI title).

- [ ] **Step 5: Write the failing Rust tests** in `recording_folder.rs`:

```rust
#[test]
fn accepts_folder_inside_save_folder() { /* tempdir root, root/"Meeting x" exists */ assert!(folder_inside(&sub, &root)); }
#[test]
fn refuses_folder_outside_save_folder() {
    assert!(!folder_inside(&other_tempdir, &root));
    assert!(!folder_inside(&root.join("../escape"), &root));
    assert!(!folder_inside(&root, &root)); // never the root itself
}
```

- [ ] **Step 6: Run** `cargo test --lib recording_folder` — Expected: FAIL (no function).

- [ ] **Step 7: Implement** `folder_inside` with `canonicalize` on both paths and `starts_with`, rejecting equality. `delete_recording_folder` loads `RecordingPreferences`, checks `folder_inside(folder, save_folder)`, then `std::fs::remove_dir_all`; errors are user-friendly strings. Add `keepTitle` to `saveMeeting` (`keep_title: keepTitle` in the body), and add `renameMeeting` and `deleteMeeting`.

- [ ] **Step 8: Run** `cargo test --lib recording_folder` — Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add python-backend frontend/src/services/storageService.ts frontend/src-tauri/src
git commit -m "feat(meeting-detection): keep the title of detected meetings, safe folder delete"
```

### Task 3: Detection flow rules

**Files:**
- Create: `frontend/src-tauri/src/audio/detection_flow.rs`; register in `audio/mod.rs`
- Test: same file

**Interfaces:**
- Consumes: `CallEvent` from `audio::meeting_detection` (`Started { app_bundle, app_name }`, `Ended { app_bundle }`).
- Produces:

```rust
pub enum FlowAction { ShowStart { app_bundle: String }, CloseStart, StopDetected }
pub struct DetectionFlow { /* prompt_for: Option<String>, detected_for: Option<String> */ }
impl DetectionFlow {
    pub fn new() -> Self;
    pub fn on_call(&mut self, event: &CallEvent, recording_active: bool) -> Vec<FlowAction>;
    pub fn on_start_clicked(&mut self);   // the prompt's app becomes the detected recording
    pub fn on_cancel(&mut self);          // closes the prompt for this call
    pub fn on_recording_stopped(&mut self); // any stop (tray, main window, auto) clears detected_for
    pub fn on_recording_started_elsewhere(&mut self) -> Vec<FlowAction>; // manual start: CloseStart if a prompt is open
}
```

- [ ] **Step 1: Write the failing tests**

```rust
#[test] fn call_start_shows_prompt_when_idle()            // Started(zoom), false -> [ShowStart{zoom}]
#[test] fn no_prompt_while_recording()                    // Started(zoom), true -> []
#[test] fn second_call_while_prompt_open_shows_nothing()  // Started(zoom), Started(teams) -> [] for teams
#[test] fn call_end_closes_open_start_window()            // Started(zoom), Ended(zoom) -> [CloseStart]
#[test] fn cancel_then_end_does_nothing()                 // ..., on_cancel, Ended(zoom) -> []
#[test] fn detected_recording_stops_at_its_call_end()     // Started, on_start_clicked, Ended(zoom) -> [StopDetected]
#[test] fn other_app_end_does_not_stop()                  // detected zoom, Ended(teams) -> []
#[test] fn manual_stop_before_call_end_means_no_auto_stop() // on_start_clicked, on_recording_stopped, Ended -> []
#[test] fn manual_recording_while_prompt_open_closes_it() // prompt open, on_recording_started_elsewhere -> [CloseStart]; Ended -> []
```

- [ ] **Step 2: Run** `cargo test --lib detection_flow` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `DetectionFlow` with the two `Option<String>` fields.
- [ ] **Step 4: Run** `cargo test --lib detection_flow` — Expected: 9 passed.
- [ ] **Step 5: Commit** `git commit -m "feat(meeting-detection): detection flow rules"`

### Task 4: Call names and the process poller

**Files:**
- Create: `frontend/src-tauri/src/audio/meeting_detector.rs`; register in `audio/mod.rs`
- Modify: `frontend/src-tauri/src/audio/meeting_detection.rs` (add `call_name`)
- Test: both files

**Interfaces:**
- Consumes: `CallDetector::{new, tick}`, `ProcSample`, `meeting_name` (existing).
- Produces:
  - `pub fn call_name(app_bundle: &str, browser_meeting: Option<&str>) -> String` in `meeting_detection.rs`.
  - `pub fn first_meeting_name(osascript_stdout: &str) -> Option<&'static str>` in `meeting_detector.rs`.
  - `fn browser_meeting_name(bundle: &str) -> Option<&'static str>`: runs the `is running`-guarded script from `examples/browser_tabs_probe.rs`, kills it after 3 s, returns `None` on any error.
  - `fn read_samples(own_pid: i32) -> Vec<ProcSample>`: `ca::System::processes()` plus `responsibility_get_pid_responsible_for_pid` (copy the `extern` from `examples/audio_process_probe.rs`); the sample's `app_bundle` is the responsible process's bundle id.
  - `pub fn spawn_meeting_detector<R: Runtime>(app: AppHandle<R>, on_event: impl Fn(&AppHandle<R>, CallEvent, String) + Send + 'static)`: a `std::thread` that each 1 s ticks the detector and calls `on_event(app, event, name)`; the name for `Started` comes from `call_name` (browser lookup only for Chrome and Safari). The thread always ticks: it drops `Started` events while `meeting_detection_enabled` is false or onboarding is incomplete, but always delivers `Ended`, so a detected recording still stops at its call end after the switch is turned off (spec section 9).

- [ ] **Step 1: Write the failing tests**

```rust
#[test] fn call_names() {
    assert_eq!(call_name("us.zoom.xos", None), "Zoom call");
    assert_eq!(call_name("com.microsoft.teams2", None), "Teams call");
    assert_eq!(call_name("com.microsoft.teams", None), "Teams call");
    assert_eq!(call_name("com.tinyspeck.slackmacgap", None), "Slack call");
    assert_eq!(call_name("com.google.Chrome", Some("Google Meet")), "Google Meet");
    assert_eq!(call_name("com.google.Chrome", None), "Google Chrome call");
    assert_eq!(call_name("com.apple.Safari", None), "Safari call");
}
#[test] fn first_meeting_name_picks_a_meeting_tab() {
    assert_eq!(first_meeting_name("https://example.com\nhttps://meet.google.com/abc-defg-hij\n"), Some("Google Meet"));
}
#[test] fn browser_name_falls_back_on_error() {
    assert_eq!(first_meeting_name("NOT_RUNNING"), None);
    assert_eq!(first_meeting_name(""), None);
}
```

- [ ] **Step 2: Run** `cargo test --lib meeting_detect` — Expected: FAIL.
- [ ] **Step 3: Implement** the functions above. Log `Started`/`Ended` with the bundle id and name only.
- [ ] **Step 4: Run** `cargo test --lib` — Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "feat(meeting-detection): process poller and call names"`

### Task 5: Shared start and stop, detected-recording save

**Files:**
- Create: `frontend/src-tauri/src/recording_control.rs`; register in `lib.rs`
- Modify: `frontend/src-tauri/src/tray.rs` (`toggle_recording_handler` line 56, `stop_recording_handler` line 155)
- Create: `frontend/src/lib/auto-start.ts`
- Modify: `frontend/src/hooks/useRecordingStart.ts` (auto-start effect near line 131), `frontend/src/hooks/useRecordingStop.ts` (save near line 257)
- Test: `frontend/tests/lib/auto-start.test.ts`

**Interfaces:**
- Produces (Rust): `pub fn start_recording_in_main_window<R: Runtime>(app: &AppHandle<R>, title: Option<&str>, detected: bool)`; `pub async fn stop_recording_and_save<R: Runtime>(app: &AppHandle<R>) -> Result<(), String>` (the current tray stop body, emits `recording-stop-complete`). Neither calls `focus_main_window`; the tray handlers call `focus_main_window` and then these.
- Produces (TS): `AUTO_START_KEYS = { flag: 'autoStartRecording', title: 'autoStartMeetingTitle', detected: 'autoStartDetected' }`; `takeAutoStartRequest(storage: Storage): { title: string | null; detected: boolean } | null` (reads and removes the 3 keys; `null` without the flag); `DETECTED_RECORDING_KEY = 'detectedRecording'`.
- Produces (event): after a save, when `sessionStorage[DETECTED_RECORDING_KEY]` is set, the main window calls `invoke('detected_meeting_saved', { meetingId, folderPath, title })` and removes the key; when the save fails it calls `invoke('detected_meeting_saved', { meetingId: null, folderPath, title, error })`.

- [ ] **Step 1: Write the failing bun test**

```ts
test('takeAutoStartRequest reads and clears the keys', () => {
  sessionStorage.setItem('autoStartRecording', 'true');
  sessionStorage.setItem('autoStartMeetingTitle', 'Zoom call');
  sessionStorage.setItem('autoStartDetected', 'true');
  expect(takeAutoStartRequest(sessionStorage)).toEqual({ title: 'Zoom call', detected: true });
  expect(sessionStorage.getItem('autoStartRecording')).toBeNull();
  expect(takeAutoStartRequest(sessionStorage)).toBeNull();
});
test('a tray start has no title and is not detected', () => { /* only the flag -> { title: null, detected: false } */ });
```

(bun has no `sessionStorage`; pass a small in-memory `Storage` stub.)

- [ ] **Step 2: Run** `cd frontend && bun test --isolate ./tests/lib/auto-start.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `auto-start.ts`; use it in `useRecordingStart` (title = request title or `generateMeetingTitle()`; when detected, set `DETECTED_RECORDING_KEY`); in `useRecordingStop` pass `keepTitle` = detected to `saveMeeting` and send `detected_meeting_saved`. Move the tray bodies into `recording_control.rs`; `start_recording_in_main_window` sets the 3 keys with `serde_json` string escaping for the title.
- [ ] **Step 4: Run** `bun test --isolate ./tests` and `cargo test --lib` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "refactor(recording): shared start/stop without focusing the main window"`

### Task 6: Start and end panels

**Files:**
- Modify: `frontend/src-tauri/Cargo.toml` (move `tauri-nspanel = "2.1.1"` from dev-dependencies to dependencies), `frontend/src-tauri/src/lib.rs` (`.plugin(tauri_nspanel::init())`, commands, detector spawn, `on_window_event`)
- Create: `frontend/src-tauri/src/call_windows.rs`
- Modify: `frontend/src-tauri/tauri.conf.json` (capability `windows`: add `call-start`, `call-end`)
- Create: `frontend/src/app/call-prompt/page.tsx`, `frontend/src/components/CallPrompt.tsx`
- Test: `frontend/tests/components/call-prompt.test.tsx`

**Interfaces:**
- Consumes: `DetectionFlow` (Task 3), `spawn_meeting_detector` (Task 4), `start_recording_in_main_window`, `stop_recording_and_save` (Task 5), `delete_recording_folder`, `saveMeeting(…, keepTitle)` (Task 2).
- Produces (Rust, `call_windows.rs`): `open_start_window(app, name: &str)`, `open_end_window(app, meeting_id: Option<&str>, folder_path: Option<&str>, title: &str, error: Option<&str>)`, `close_call_window(app, label: &str)`. Panel `PromptPanel` via `tauri_panel!` with `can_become_key_window: true`, `becomes_key_only_if_needed: true`, `can_become_main_window: false`, `is_floating_panel: true`; style `nonactivating_panel`; collection behavior and status level as in `examples/prompt_window_probe.rs`; `decorations(false)`, `focused(false)`, `accept_first_mouse(true)`, 360×110 at the top right. URL `/call-prompt?mode=start&name=…` or `mode=end&meetingId=…&folderPath=…&title=…&error=…` (URL-encoded).
- Produces (commands): `call_prompt_start(name: String)` (closes the start window, then starts), `call_prompt_cancel()` (closes it), `call_prompt_begin_edit()` (makes the start panel key), `call_prompt_close_end()`, `detected_meeting_saved(meeting_id: Option<String>, folder_path: Option<String>, title: String, error: Option<String>)`. A shared `Mutex<DetectionFlow>` in app state; the detector's `on_event` and these commands lock it and run the returned `FlowAction`s.
- Produces (TS): `<CallPrompt mode="start"|"end" … />`. Start: name text + pencil (`aria-label="Edit name"`) that calls `call_prompt_begin_edit` and shows an input; "Cancel", "Start". End: input with the title, "Discard", "Save", and "×" (`aria-label="Close"`) that behaves like Save without a rename; with no `meetingId` it shows the error, no Discard, and "Close".

- [ ] **Step 1: Write the failing component tests** (bun + `react-test-renderer`, mock `@tauri-apps/api/core` like `tests/components/analytics-consent-switch.test.tsx`)

```tsx
test('start sends the shown name', ...)            // press Start -> invoke('call_prompt_start', { name: 'Zoom call' })
test('pencil enables editing and asks for focus', ...) // press Edit name -> invoke('call_prompt_begin_edit'); input present
test('save renames only when the name changed', ...)   // unchanged -> no PATCH; changed -> storageService rename called once
test('discard deletes the meeting then the folder', ...) // DELETE meeting, then invoke('delete_recording_folder', { folderPath })
test('end_window_without_meeting_id_shows_error', ...)   // error text shown, no Discard button
```

- [ ] **Step 2: Run** `bun test --isolate ./tests/components/call-prompt.test.tsx` — Expected: FAIL.
- [ ] **Step 3: Implement** the page, the component (use `storageService.renameMeeting` and `deleteMeeting` from Task 2), `call_windows.rs`, the commands, and the wiring in `lib.rs`: spawn the detector in `setup`; `FlowAction::ShowStart` → `open_start_window` with the event's name; `CloseStart` → `close_call_window("call-start")`; `StopDetected` → `stop_recording_and_save` (the end window opens on `detected_meeting_saved`). Tell the flow about every recording start and stop (`on_recording_started_elsewhere`, `on_recording_stopped`) where `IS_RECORDING` changes in `recording_commands.rs`.
- [ ] **Step 4: Run** `bun test --isolate ./tests` and `cargo test --lib` — Expected: PASS.
- [ ] **Step 5: Focus check (early, by hand in the dev build).** With a full-screen TextEdit as the call, open the start window: TextEdit stays frontmost after a click on Start or Cancel; after a click on the pencil, typing goes into the field. If a button click takes the focus, set `becomes_key_only_if_needed` off and call `make_key_window` only in `call_prompt_begin_edit`; record the result in the spec's research doc section 8.
- [ ] **Step 6: Commit** `git commit -m "feat(meeting-detection): start and end panels"`

Ruling (capability): no `call-start`/`call-end` entry in the `main` capability. Tauri 2.11 checks the ACL only for plugin commands, an app ACL manifest, or a remote origin (tauri-2.11.1 `src/webview/mod.rs:1823`); the panels use only app commands (incl. `get_backend_url`) and a plain `fetch` to the sidecar (CSP `connect-src`). Start windows use per-open labels `call-start-{n}`. Task 7 verifies that Start, Cancel, the pencil, Save and Discard work in the panels.

### Task 7: Automation permission and end-to-end check

**Files:**
- Modify: `frontend/src-tauri/Info.plist` (or the bundle's `macOS.infoPlist` in `tauri.conf.json`, whichever the app uses): `NSAppleEventsUsageDescription` = "Meetily reads the address of the open browser tab to name a detected call. It never saves the address."
- Modify: `frontend/src-tauri/entitlements.plist`: `com.apple.security.automation.apple-events` = true
- Modify: `.claude/skills/verify-meetily/features/` (new `meeting-detection.md`, row in `README.md`)
- Modify: `docs/research/meeting-detection.md` (status line: implemented; results)

- [ ] **Step 1: Dev build with `verify-meetily`** (`launch`, `doctor` all ok). Full-screen TextEdit as the call; start a call stand-in that uses the microphone and plays sound in Chrome (for example a Meet test call, or `say` with a page that records), or a real Zoom test call if available. Expect within about 3 s: the start window over the full-screen app, TextEdit still frontmost, the main window hidden (`count windows` of the app = 0 besides the panel).
- [ ] **Step 2:** Edit the name with the pencil, press Start. Expect the tray state "recording" and log `IS_RECORDING to true`; main window still hidden.
- [ ] **Step 3:** End the call. Expect within about 10 s: the recording stopped, a new `meetings` row with the edited title and `keep_title = 1`, then the end window.
- [ ] **Step 4:** Save with a new name → `$C db` shows it; after an auto-summary the title is unchanged. Repeat a call and Discard → no row, no folder.
- [ ] **Step 5:** Turn the setting off → a new call shows no window. A manual recording during a call → no window, no auto-stop.
- [ ] **Step 6:** Write the recipe file and the results; commit.

```bash
git commit -m "feat(meeting-detection): Automation permission, verification recipe and results"
```

- [ ] **Step 7 (signed build, by the user):** a real Zoom or Teams call and a Meet tab in Chrome; the Automation prompt names Meetily; a refusal gives "Google Chrome call". Report the results on the card.
