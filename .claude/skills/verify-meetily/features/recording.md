# Record a meeting

A user starts a recording. Meetily captures the microphone and the system audio, and it shows a live transcript. When the user stops, the app saves the mixed audio and the transcript as a new meeting and opens its details page.

## Sub-features

- `record-start`: start from the main page mic button, the sidebar "Start Recording", or the tray.
- `record-live-transcript`: segments appear while speech plays. The empty state is "Listening for speech...".
- `record-pause-resume`: the "Pause recording" / "Resume recording" controls. The paused state shows "Recording paused".
- `record-stop-save`: "Stop recording", then "Stopping..." and "Processing recording...", then the toast "Recording saved successfully!", then the app opens `/meeting-details?id=...`.
- `record-files`: `~/Movies/meetily-own-recordings/<meeting>/` holds `audio.mp4`, `transcripts.json` and `metadata.json`.

## How to get to it (user POV)

- The main page red mic button. It has no accessible name; its tooltip is "Start recording".
- The sidebar "Start Recording" (expanded sidebar).
- The tray menu: "Start Recording", "⏸ Pause Recording", "▶ Resume Recording", "⏹ Stop Recording".

## Driving it with control-meetily

Preconditions:

- Onboarding completed ([onboarding.md](./onboarding.md)). Blocked on this project until Phase 4: the current app needs the Parakeet download for transcription, and no models may be installed. After Phase 4: STT settings that pass "Test connection".
- Microphone and System Audio permission granted to `target/debug/meetily`.
- A synthetic speech source: `say -o /tmp/meetily-verify/speech.aiff "This is a synthetic test meeting about the quarterly budget."`, played with `afplay` during the recording. The system audio path captures it.

- **Start (sidebar).** Run `$C tree "Start Recording"`. If an `AXButton | Start Recording` exists, run `$C click AXButton "Start Recording"`. Otherwise use the main page mic button. Take its position from `$C tree AXButton` and report it.
- **Live transcript.** Run `afplay /tmp/meetily-verify/speech.aiff`, then `$C wait-for "quarterly" 60` and `$C shot record-live`.
- **Stop.** Find the stop control with `$C tree AXButton` (icon only, tooltip "Stop recording"). Press it, then run `$C wait-for "Recording saved successfully" 120` and `$C shot record-saved`.
- **Side effects.**
  - `$C db "select id,title,created_at from meetings order by created_at desc limit 1"` shows the new row.
  - `$C db "select count(*) from transcripts where meeting_id=(select id from meetings order by created_at desc limit 1)"` is greater than 0.
  - `ls ~/Movies/meetily-own-recordings/` has a new folder with `audio.mp4`.

## Gotchas

- Not proven yet. The record, pause and stop controls are icon buttons whose text is only in tooltips. Expect unnamed `AXButton`s in `tree`.
- The first recording triggers macOS permission dialogs for the dev binary. They are system dialogs, not part of the app window. A user must answer them.
- `transcript-update` arrives only for speech that VAD selected. Silence gives no segments, which is correct behavior and not a failure.
- The recording folder is set in Settings → Recordings ("Save Location"). Read it there if `~/Movies/meetily-own-recordings` is empty.
