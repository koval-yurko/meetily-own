# Yogurt: speaker names and meeting start/stop, compared with Meetily-Own

Status: research only. No application code changed.
Date: 2026-12-17.
Yogurt source: <https://github.com/frigadehq/yogurt>, commit `11cd00af` (2026-12-17). Paths below start at `app/` in that repo.
Meetily-Own source: `origin/master` at `0a6758b` (meeting detection #23/#24, speaker labels #26). The local `master` branch is older and does not have this code.

All Yogurt facts come from a read of the code. Nothing from Yogurt was built or run.

## 1. Summary

| Topic | Yogurt | Meetily-Own today | Recommendation |
| --- | --- | --- | --- |
| Live speaker names | Reads the call window through the macOS Accessibility (AX) tree every 400 ms. Takes the "active speaker" mark and names each remote line by time overlap. | The STT service diarizes live (`/v1/listen/speakers`) and gives "Speaker N". Names come from the voice library on the service, or from the user in Name Speakers. | Add the AX reader as a second name source. Keep diarization. See section 4. |
| "Me" | The microphone track is always "me". | "Me" when the microphone was active for at least 50 % of a segment (`mic_activity.json`). | Same idea. No change. |
| Call detection | CoreAudio listeners, not polling. Browser counts with a calendar link or a tab title with meet/teams/zoom. | Poll of `ca::System::processes()` each 1 s. Browser name from the tab URL (AppleScript). | Keep ours. Our URL match is stricter. |
| Call end | 3 signals: microphone released 4 s **and** 60 s of silence on both tracks; or call window gone 8 s; or Zoom/FaceTime hang-up 2 s. | 1 signal: the app releases the microphone for 8 s (Teams: also no audio output). | Add the "call window gone" signal and a silence check. See section 5. |
| Manual recording | Never stopped by the microphone signal. A "Stop recording?" card asks. The window signal does stop it. | Never stopped and never asked. | Add the "Stop recording?" card. |
| Crash safety | `.m4a` in 5 s fragments, parts joined at launch. | Not in scope of this card. | Not checked. |

## 2. Yogurt: live speaker names

### 2.1 How Yogurt gets the names

- A native helper reads the AX tree of the call window: `<helper> call-watch 400` (`src/main/callNames/watch.ts:11-12`). macOS code: `native/yogurt-mac/main.swift:288-636` (Swift, `AXUIElement`). Linux uses AT-SPI, Windows uses UI Automation (`native/yogurt-system/src/calls.rs`, `wincalls.rs`).
- Constants (`src/main/callNames/index.ts:52-67`): `WATCH_EVERY_MS = 400`, `APP_LAG_MS = 750` (Zoom shows the speaker mark late), restart of a quiet reader after `QUIET_MS = 5000`, at most 20 restarts.
- Limits per read: depth 14 / 1500 elements for Zoom, depth 40 / 4000 elements for others, at most 4 windows, 2 s per read. Text fields are never copied.
- For Chromium and Electron apps it sets `AXManualAccessibility` and `AXEnhancedUserInterface` so that the page builds its AX tree (`askTree`, `main.swift:303-317`).
- Permission: Accessibility. It is optional. Without it, every remote line is "Them".
- No calendar, browser extension, DOM script or OCR is used for names.

Per app (`src/main/callNames/parse.ts`):

| App | Signal for "who talks" | Where |
| --- | --- | --- |
| Zoom desktop | Tile description "Name, …, Active speaker"; floating window "Talking: Name"; participants list. Text in 10 languages. Fallbacks: last tile when unmuted; "only 1 other person unmuted". | `readZoom` 125-196 |
| Google Meet (browser) | The talking tile has the CSS class `v5h6Xc` (`MEET_TALKING_CLASSES`, line 205). The name is a text 7 levels below the tile. | `readMeet` 255-291 |
| Teams desktop | Class `vdi-frame-occlusion` on the tile (`TEAMS_TALKING_CLASS`, line 375); roster ids; "Name, speaking" (English, German). 1:1 call: name from the window title. | `readTeams` 484-533 |
| Webex | Participants list and a tile regex. | `readWebex` 549-577 |

### 2.2 How Yogurt assigns names to lines

- `src/main/asr/pipeline.ts:114` `speakerOf`: a microphone line is `me`; a system-audio line gets `nameFor(start, end)` or `null` ("Them").
- The name is set once, when the line is final.
- Rules (`src/main/callNames/attribute.ts`):
  - A reading is valid until the next reading, at most `HOLD_MS = 2000`.
  - A name needs more than 50 % of the line time (`MOST = 0.5`, `nameFor` 116-136).
  - In a call with 1 other person, that person gets every remote line.
  - Else exactly 1 person (not the user) must be marked as talking. 2 marks or 0 marks give `null`.
  - `steadyMarks` (74-86) drops a mark that stays on all the time (a Meet bug).
  - `fillFromLast`: when 2/3 of remote lines have a name, an unnamed line takes the name of the line before.
- After stop (`callNames/index.ts:231-268`) Yogurt names all remote lines again from the full timeline and saves the timeline (`recording_speakers` table, `src/main/store.ts:377`).
- Optional "voices" step after the meeting (Settings → Beta): TitaNet embeddings through sherpa-onnx (`src/main/voices/`). It corrects or fills names from the named lines. It keeps no voice data between meetings.
- No UI to rename a speaker in a transcript was found.

### 2.3 Weak points in Yogurt

- The selectors are fragile: `v5h6Xc` is a Google build class; Teams words are only English and German; Zoom 7.2.5 shows no speaker words.
- Zoom marks a speaker only with 3 or more tiles.
- 2 people that talk at the same time give "Them".
- Short remarks often take the name of the previous speaker (`fillFromLast`).
- `AXEnhancedUserInterface` can slow window animations in the browser.

## 3. Yogurt: meeting start and stop

### 3.1 Detection

- A Swift helper (`mic-watch`, `main.swift:641-693`) registers CoreAudio listeners on the process list and on `IsRunningInput`. It also reads again each 3 s (1.5 s while recording). Reason: a helper started each few seconds broke `coreaudiod` after about 1 hour (issue #143).
- Apps (`src/main/detect.ts:15-43`): Zoom, Teams (old and new), Webex, FaceTime (also through the Phone app on macOS 26), Slack, Discord, WhatsApp, and 8 browsers. Helper processes map to their owner app.
- A browser counts only when a calendar event near now has a call link, or the front tab title has `meet`, `teams` or `zoom` (`decide`, `detect.ts:132-155`).
- `NEW_CALL_MS = 2 min` (`watch.ts:39`): the app must be off the microphone for 2 min before its next use is a new call. A mute in Zoom does not give a second prompt.

### 3.2 Prompt

- Own frameless, always-on-top panel that takes no focus (`src/main/prompts.ts`, `src/renderer/src/windows/Prompt.tsx`).
- "Take notes?" with **Start recording** / **Not now**. It closes after 12 s unless the pointer is on it.
- 1 prompt per call: key `event:<id>:<start>` or `app:<bundle>`.
- Optional calendar reminder 3 min before a meeting with **Join and record**: it opens the call link and starts the recording when the call app takes the microphone (`src/main/preCall.ts`).

### 3.3 Automatic stop (`Watcher.recording()`, `src/main/watch.ts:165-237`)

- **Microphone signal** (`callGone`, `detect.ts:177`): the app released the microphone for `CALL_GONE_MS = 4 s` **and** both tracks were quiet for `CALL_SILENCE_MS = 60 s`. Silence comes from Yogurt's own VAD and transcript (`liveSilentMs`, `src/main/asr/index.ts:129-136`). "No audio frames" is not silence.
- **Window signal**: the call window (Zoom meeting window, "Leave" button of Teams/Meet) was seen with people and is gone for `WINDOW_GONE_MS = 8 s`. A minimized or covered window is not "gone".
- **Hang-up**: Zoom window gone and Zoom off the microphone for `HUNG_UP_MS = 2 s`; FaceTime or Phone quit.
- **Manual recording** (`byHand`): the microphone signal never stops it. After 30 s off the microphone and 1 quiet minute, a "Stop recording?" card shows **Stop** / **Keep going** (asks again after 5 min) / close. The window signal does stop it.
- The calendar never stops a recording.
- No countdown before a stop. A notification "Recording stopped when the call ended." shows only when the Yogurt window is hidden.
- A wrong window stop is undone: for 2 min (`LOOK_BACK_MS`), if the call window comes back, Yogurt offers to record again.
- Setting `stopWhenCallEnds` (on by default): when off, every signal only shows the card.

## 4. Speakers: compare and recommend

Meetily-Own today (`origin/master`):

- Live: `ListenStream` in `python-backend/src/meetily_backend/stt.py` connects to `/v1/listen/speakers` (line 200). At the first connection `speaker_library()` (line 204) loads the voice library and sends `Configure`. `SpeakerMatch` messages map "Speaker N" to a library name (lines 459, 577). `_speaker_runs` (line 560) splits a final result into 1 line per speaker.
- "Me" / "Others": `python-backend/src/meetily_backend/speakers.py` `label()` uses `mic_activity.json` from Rust.
- Names per meeting: `meetings.speaker_names`, Name Speakers dialog. The voice library UI is on branch `kanban/speakers-library-993f42` (not merged).

Compare:

| | Yogurt (AX tree) | Meetily-Own (diarization + voice library) |
| --- | --- | --- |
| Name of a new person | Yes, from the call UI, at once. | No. "Speaker N" until the user names the voice or adds it to the library. |
| Known person in a later call | Yes, if the call UI shows the name. | Yes, if the voice is in the library. |
| In-room meeting, phone call, unsupported app | No ("Them"). | Yes (diarization works on any audio). |
| 2 people at once | "Them". | Diarization splits per word. |
| Fragility | High: breaks when Zoom/Meet/Teams change their UI. | Low on our side; depends on the STT service. |
| Permission | Accessibility. | None extra. |

Recommendation:

1. Keep diarization as the base. It already does what Yogurt cannot: rooms, overlap, any app.
2. Add the AX name reader as a **name source for diarized labels**, not as a replacement. For each "Speaker N" on the system channel, count the time overlap with "X is talking" marks. When 1 name has most of the time (Yogurt uses > 50 % per line; per label we can ask for > 60 % over at least 20 s), propose that name for the label. Write it to `meetings.speaker_names` the same way Name Speakers does. This is more stable than Yogurt's per-line rule, because 1 diarized voice collects evidence over the whole meeting.
3. Start with Zoom and Google Meet on macOS only. Copy the rules, not the code: AX read each 400 ms, lag 750 ms, hold 2 s, "1 other person gets all remote lines", ignore a mark that never goes away.
4. Do the AX read in Rust (native work, `AGENTS.md`), send a small timeline (`[t_ms, names_talking[]]`) to the sidecar with the recording, and do the overlap match in Python next to `speakers.py`. Never log names (meeting content).
5. Use the names that the AX reader finds as a **hint to add the voice to the library** ("Save Anna to the library?"). The library then names Anna in all later calls, also in apps without AX support.
6. Do not copy Yogurt's local TitaNet step. Our STT service already gives voice vectors (decision: no local models).

## 5. Start/stop: compare and recommend

Meetily-Own today (`origin/master`):

- Detector: `frontend/src-tauri/src/audio/meeting_detector.rs` polls `ca::System::processes()` each 1 s (line 131), maps helpers with `responsibility_get_pid_responsible_for_pid`, and gets the browser meeting name from tab URLs through `osascript` (3 s timeout).
- Rules: `frontend/src-tauri/src/audio/meeting_detection.rs`: `START_AFTER = 2 s`, `END_AFTER = 8 s`; Teams keeps the call while the process plays audio (mute case); browsers and Slack also need audio output.
- Flow: `frontend/src-tauri/src/audio/detection_flow.rs` and `frontend/src-tauri/src/call_windows.rs`. Only a detected recording stops at call end. A manual recording is never stopped and never asked.

Where Yogurt is better, and what to adopt (in order of value):

Items 1, 2 and 3 are implemented (2026-12-17): `CALL_SILENCE`, `ASK_AGAIN_AFTER` and the stop card in `frontend/src-tauri/src/audio/detection_flow.rs`, `NEW_CALL_AFTER` in `meeting_detection.rs`, the VAD speech time in `audio/speech_clock.rs`.

1. **Silence check before an auto stop.** Our only signal is "microphone released for 8 s". Zoom can release the microphone on mute (Yogurt code comments say so), so a long mute can stop a recording during the call. Yogurt asks for 60 s of silence on both tracks too. We have VAD in `frontend/src-tauri/src/audio/vad.rs` and the microphone intervals in `mic_activity.json`: add "no VAD speech on both channels for 60 s" to the `Ended` decision. Small change, high value.
2. **"Stop recording?" card for manual recordings.** When a known call app was on the microphone during a manual recording, released it 30 s ago and there was 1 quiet minute, show a card with Stop / Keep going (5 min) / close. Reuse the existing prompt window in `call_windows.rs`.
3. **Do not prompt again after a mute.** Yogurt waits `NEW_CALL_MS = 2 min` before a new use of the microphone is a new call. Check that our flow does not show a second start prompt after an 8 s mute in Zoom. If it does, add the same 2 min rule to `CallDetector`.
4. **Call window gone** as a stop signal. It is the fastest true "call ended" signal, but it needs the AX reader from section 4. Do it together with the speaker work, not before.
5. **Auto-close of the start prompt** after about 12 s when the pointer is not on it, counted as "Not now". Small UI change. Not checked in our `CallPrompt.tsx`.

Where ours is already as good or better:

- Browser naming: we match the tab URL host exactly (`meeting_name`, `meeting_detection.rs:49-67`). Yogurt only checks the tab title for "meet|teams|zoom", which is easier to fool.
- Polling cost: we read Core Audio in-process each 1 s. Yogurt's issue #143 came from a new helper process every few seconds; we start `osascript` only for a browser call event. No change needed. CoreAudio listeners are optional.
- Teams mute: our "process still plays audio" rule covers the same case that Yogurt covers with the silence minute.

Not adopted:

- Calendar reminders and "Join and record": the app has no calendar integration today. A separate card if wanted.
- Windows/Linux detection: the app is macOS only.

## 6. Not checked

- Yogurt's crash recovery, device change handling and the Windows/Linux AX readers were only read in outline.
- The behavior of our detector during a Zoom mute was not tested in the app.
- Our `CallPrompt.tsx` auto-close behavior was not checked.
