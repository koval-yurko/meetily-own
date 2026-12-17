# Meeting detection

When a watched app (Zoom, Teams, Slack, Chrome, Safari) starts a call, Meetily shows a small start window over it (also over a full-screen app) with the call name, a pencil to edit it, Cancel and Start. When a recording that the detector started ends with the call, Meetily saves it and shows an end window with the name, Discard and Save. Spec: `docs/superpowers/specs/2026-12-14-meeting-detection-design.md`.

## Sub-features

- `detect-start-window`: the start window opens about 2-4 s after a call starts, top right, 360×110; the call app stays frontmost.
- `detect-edit-name`: the pencil turns the name into a field; typing goes into it, not into the call app.
- `detect-start`: Start records through the hidden main window; no Meetily window shows during the call.
- `detect-end-window`: the call ends 8 s after the app releases the microphone; the recording then stops and saves (`keep_title = 1`) once the recording had 60 s without speech (VAD on microphone and system), then the end window opens. Stay quiet during the test, or the stop comes later.
- `detect-mute`: the call app back on the microphone within 2 min of its end (a Zoom mute) is the same call: a detected recording does not stop, and a start window cancelled for that call does not open again.
- `detect-save` / `detect-discard`: Save renames (if changed); Discard deletes the row and the recording folder.
- `detect-manual`: a manual recording gets no start window and no automatic stop.
- `detect-stop-ask`: a manual recording during which a watched app had a call: after the call ends and 60 s without speech, a "The call ended. Stop recording?" panel (label `call-stop-ask`) shows Stop, Keep going (asks again after 5 min) and X (no more questions for this recording).
- `detect-off`: Settings → Recordings → "Detect calls" off: no start window.

## How to get to it (user POV)

- Start a call in a watched app. The setting is in Settings → Recordings → "Detect calls" (on by default).

## Driving it with control-meetily

- **The sidecar must run this checkout.** `frontend/src-tauri/binaries/meetily-own-backend-aarch64-apple-darwin` (gitignored) must point `--project` at this worktree's `python-backend`; a stub copied from another checkout runs the old schema (`no such column: keep_title`).
- **A call stand-in without a real call:** a fake app bundle with Zoom's id that only records the microphone. Build it in its own temp dir:
  - `/tmp/sp7/FakeZoom.app/Contents/Info.plist` with `CFBundleIdentifier` `us.zoom.xos` and `CFBundleExecutable` `ffmpeg`, and a copy of `frontend/src-tauri/binaries/ffmpeg-aarch64-apple-darwin` as `Contents/MacOS/ffmpeg`.
  - Start: `/tmp/sp7/FakeZoom.app/Contents/MacOS/ffmpeg -hide_banner -loglevel error -f avfoundation -i ":0" -t 120 -y /tmp/sp7/call.wav &`. End the call: `pkill -f /tmp/sp7/FakeZoom.app/Contents/MacOS/ffmpeg`.
  - Zoom needs only microphone input to count as a call. Browsers and Slack also need output, so this stand-in does not test them.
- **Full screen:** a TextEdit document with `AXFullScreen` set through System Events.
- **Positions (2026-12-14, 1 Retina display 1728×1117 pt):** the panel is at 1348,40 size 360×110. Pencil `1682,66`; Start / Save `1671,121`; Cancel / Discard `1607,121`; the end window name field `1553,91`. The panel content is not in `tree` (it is not the main window): click with `/tmp/sp4_click x y` (a CGEvent click helper) or `click-at`.
- **Log lines:** `Call started: us.zoom.xos (Zoom call)`, `Meeting detection: asking to record the call in us.zoom.xos`, `Starting recording in the main window (detected: true)`, `Call ended: us.zoom.xos`, `Meeting detection: the call ended, stopping the detected recording`; for a manual recording `Meeting detection: the call of a manual recording ended, asking to stop`.
- **Side effects:** `$C db "select title,keep_title,folder_path from meetings order by created_at desc limit 1"`; after Discard the row and the folder are gone.
- **Settings switch:** "Detect calls" is the last `AXCheckBox` on the Recordings tab, below the 700 pt window: enlarge the window (`set size of window 1 of process "meetily-own" to {1100, 900}`) and `click-at` its center. The value is `meeting_detection_enabled` in `recording_preferences.json`. Turn it back on after the test.

## Gotchas

- The first open of `/call-prompt` in the dev build shows an empty panel for a few seconds while Next.js compiles the page.
- The tray "Start Recording" shows the main window (the tray path focuses it on purpose); only the detector path keeps it hidden.
- Not covered by this recipe: real Zoom/Teams/Slack calls, browser calls with tab names (Automation permission), the signed build.
