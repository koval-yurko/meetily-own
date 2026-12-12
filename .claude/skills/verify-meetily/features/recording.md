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

- Onboarding completed ([onboarding.md](./onboarding.md)) with STT settings that pass "Test connection" (the real gateway from `.env`, or the fake gateway).
- Microphone and System Audio permission granted to `target/debug/meetily`.
- A synthetic speech source: `say -o /tmp/meetily-verify/speech.aiff "This is a synthetic test meeting about the quarterly budget."`, played with `afplay` during the recording. The system audio path captures it.

- **Start.** The mic buttons have no accessible name. Take their position from a `shot` (2 pixels per point, plus the window origin from `$C tree AXGroup`). On 2026-12-12 the window origin was 314,129: the sidebar mic was at `click-at 345 311` and the main page mic at `click-at 897 749`; Stop during a recording at `click-at 921 752`. On 2026-12-13 (same origin) Pause/Resume was at `click-at 874 753` (`wait-for "Paused"`) and Stop at `click-at 922 753`; the tray log then has `Tray: Recording state is Paused`.
- **Live transcript.** Run `afplay /tmp/meetily-verify/speech.aiff`, then `$C wait-for "quarterly" 60` (fake gateway: `wait-for "final"`) and `$C shot record-live`.
- **Transcription unavailable.** Stop the STT gateway during a recording (the fake one: kill its process). The toast "Transcription unavailable" shows for 10 s and the recording continues; the log has `Live transcription unavailable`. After Stop, the save toast says the live transcript was unavailable and the meeting page opens with "Retranscribe Meeting": press "Start Retranscription" and check the `transcripts` rows and `retranscribed_at` in `metadata.json`.
- **Stop.** Find the stop control with `$C tree AXButton` (icon only, tooltip "Stop recording"). Press it, then run `$C wait-for "Recording saved successfully" 120` and `$C shot record-saved`.
- **Side effects.**
  - `$C db "select id,title,created_at from meetings order by created_at desc limit 1"` shows the new row.
  - `$C db "select count(*) from transcripts where meeting_id=(select id from meetings order by created_at desc limit 1)"` is greater than 0.
  - `ls ~/Movies/meetily-own-recordings/` has a new folder with `audio.mp4`.

## Gotchas

- The record, pause and stop controls are icon buttons whose text is only in tooltips. Expect unnamed `AXButton`s in `tree`.
- Short toasts (for example "Retranscription complete!") can close before `wait-for` sees them. Check the database or the files instead.
- The first recording triggers macOS permission dialogs for the dev binary. They are system dialogs, not part of the app window. A user must answer them.
- `transcript-update` arrives only for speech that VAD selected. Silence gives no segments, which is correct behavior and not a failure.
- The recording folder is set in Settings → Recordings ("Save Location"). Read it there if `~/Movies/meetily-own-recordings` is empty.
