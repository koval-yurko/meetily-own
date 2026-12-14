# Retranscript: Meeting Detection and a Tauri Port

2026-11-13

## Summary

Retranscript (v0.4.9, macOS 14.4+) detects a meeting when an app uses the microphone, not by hooking into Zoom, Teams or Chrome. A Tauri app can do the same on macOS by calling the same Core Audio APIs from Rust.

- **Start and stop:** an app that captures the microphone for 2 seconds starts a call. A call ends 8 seconds after the capture stops.
- **Which app:** helper processes are mapped to the main app with a private macOS function.
- **Meet or Teams in a browser:** the app reads the open tab URLs with AppleScript.
- **Tauri:** all parts are possible in Rust. The private function and the permission setup need care. Windows and Linux need separate code.

## Evidence and method

The analysis is static. I did not run the app or capture its traffic.

| Source | What it gave |
| --- | --- |
| `Info.plist` (parsed with REA) | Bundle ID `com.defsquare.transcriptor`, version 0.4.9, permission texts, URL scheme, update feed |
| `codesign` entitlements | Apple Events, audio input, calendars |
| Mach-O imports (`nm -u`) | `AudioHardwareCreateProcessTap`, `AudioObjectAddPropertyListenerBlock`, aggregate device calls |
| Binary strings | Class names `MeetingDetector`, `AudioProcessMonitor`; bundle IDs; Meet and Teams URL patterns; the AppleScript fragment |
| `Resources/README.md` in the bundle | The maintainer's own description of the detection rules and timings |

**Not done:** I did not decompile any function. The Hopper provider timed out. The exact property selectors and edge cases are therefore not confirmed. The timings (2 s and 8 s) come from the shipped README and from a help string in the binary. They match each other.

## How detection works now

The app watches the system audio process list. It does not talk to the meeting apps.

1. **List audio processes.** `AudioProcessMonitor` reads `kAudioHardwarePropertyProcessObjectList` from Core Audio. It adds property listeners with `AudioObjectAddPropertyListenerBlock`. Each process reports `isRunningInput` and `isRunningOutput`.
2. **Find the owner app.** The private libsystem function `responsibility_get_pid_responsible_for_pid` maps a helper process to the app that macOS holds responsible. This covers Teams and Chrome helpers, Safari WebKit processes and the `avconferenced` daemon for FaceTime. The result is stored as `responsibleBundleID` and `responsiblePath`.
3. **Apply the timing rules.** `MeetingDetector` starts a call when an app has captured the microphone for 2 seconds. It ends the call 8 seconds after the capture stops. A mute or a device switch does not end the call.
4. **Reject false calls.** Slack, WhatsApp and browsers must also play audio. This ignores voice messages and dictation.

| App | Bundle ID in the binary |
| --- | --- |
| Zoom | `us.zoom.xos` |
| Microsoft Teams | `com.microsoft.teams` |
| Slack (huddles) | `com.tinyspeck.slackmacgap` |
| WhatsApp | `net.whatsapp.WhatsApp`, `desktop.WhatsApp` |
| FaceTime | `com.apple.FaceTime` |
| Chrome | `com.google.Chrome` |
| Safari | `com.apple.Safari` |

## Browser meetings

A browser does not tell the app which site uses the microphone. The app asks the browser.

1. A browser call starts under the rules above.
2. The app runs AppleScript (`tell application id "…"`). The script loops over all windows and tabs and prints `URL of aTab`.
3. The app matches the URLs.

| URL pattern | Meeting type |
| --- | --- |
| `meet.google.com/abc-defg-hij` | Google Meet |
| `teams.microsoft.com`, `teams.live.com`, `teams.cloud.microsoft` | Microsoft Teams |
| `*.zoom.us`, `zoom.us/j/…`, `zoom.us/wc/…` | Zoom (web; the binary has these test URLs) |

The match is strict. The binary has a test URL `notmeet.google.com.evil.example`, so a lookalike host must not match. If the user refuses the Apple Events permission, the call is still recorded. It is not named Meet or Teams.

## Recording, calendar and permissions

- **System audio:** a Core Audio process tap (`AudioHardwareCreateProcessTap`) inside a private aggregate device. It taps all system output, or only the app in the call (a setting). It needs no screen recording permission and no virtual audio driver.
- **Microphone:** recorded as a separate track. The two tracks are mixed to AAC (48 kHz stereo, 128 kbps) after the call, per the README.
- **Calendar:** EventKit reads the event at call time and names the recording after it.
- **Entitlements:** audio input, Apple Events, calendars.
- **Info.plist texts:** `NSMicrophoneUsageDescription`, `NSAudioCaptureUsageDescription`, `NSAppleEventsUsageDescription`, `NSCalendarsFullAccessUsageDescription`.

## Tauri (Rust) port

Tauri does not block any of these parts. The Rust core calls native macOS APIs. Run the detector in a background thread and send events to the front end with Tauri events.

| Part | Rust approach | Note |
| --- | --- | --- |
| Audio process list and `isRunningInput` | `objc2-core-audio` crate, or `extern "C"` calls to `AudioObjectGetPropertyData` | Add property listeners. Fall back to a 1 s poll if a listener is missed. |
| Responsible process | Declare `responsibility_get_pid_responsible_for_pid` with `extern "C"` | Private API. It can change in a macOS update and may fail Mac App Store review. |
| Timing rules | Plain Rust state machine per app: 2 s start timer, 8 s stop timer | Use `tokio::time` or a thread with `Instant`. |
| Known apps | A static table of bundle IDs | Same IDs as in the table above. |
| Browser URL | `std::process::Command` running `osascript` | Needs the Apple Events entitlement and usage text. |
| URL matching | Parse with the `url` crate. Compare the host exactly or by suffix | Do not use a substring match. |
| System audio tap | `AudioHardwareCreateProcessTap` and aggregate device through FFI | macOS 14.4 or later. |
| Microphone | `cpal` crate, or AVFoundation through `objc2` | |
| Calendar | `objc2-event-kit` crate | Needs the calendar entitlement. |
| Permissions | Merge the usage texts into `Info.plist`. Add entitlements in `tauri.conf.json` under `bundle > macOS` | Sign the app. |

**Build order:**

1. Process list and `isRunningInput` events, printed to a log.
2. Responsible-process mapping and the timing state machine.
3. Browser URL check.
4. System audio tap, microphone and mixing.
5. Calendar naming.

## Risks, limits and other platforms

- **Private API:** `responsibility_get_pid_responsible_for_pid` is not documented. Test it on each macOS release. A fallback is to walk the parent process chain with `sysctl`, which is less exact.
- **Permissions in dev mode:** microphone, Apple Events and calendar prompts do not work reliably in `tauri dev`. Test in a signed bundle.
- **Muted microphone:** the rules use capture state, so a mute does not end a call. The 8 s delay handles short gaps.
- **Web meetings:** only Chrome and Safari are known to the original app. Other browsers need their bundle IDs and AppleScript support.
- **Windows:** list audio sessions with WASAPI `IAudioSessionManager2` and find sessions that capture the microphone.
- **Linux:** read PulseAudio or PipeWire source outputs.
- **Mobile:** Tauri mobile has no equivalent.

## Next steps and open questions

- [ ] Decompile `MeetingDetector` and `AudioProcessMonitor` with Ghidra to confirm the exact Core Audio properties and edge cases.
- [ ] Build a small Rust prototype that logs `isRunningInput` per app.
- [ ] Decide whether the product ships on the Mac App Store (this rules out the private API).
- [ ] Decide whether Windows and Linux are in scope.
- [ ] Confirm which browsers beyond Chrome and Safari must be supported.

---

# Appendix A: Full feature inventory (what Tauri must implement)

**Source and confidence.** This list comes from the `README.md` that ships inside the app bundle (version 0.4.9), checked against the binary's strings, `Info.plist`, entitlements, imports and `Resources/Models/*.json`. The README is the maintainer's own description. I did not decompile the code or run the app, so a feature is "documented", not "verified in code". One README sentence says the account server is "nothing of it is in the app yet", but another section describes the account sign-in in detail. Treat the account feature as unconfirmed until the code is read.

Priority: **P0** = core product, **P1** = important, **P2** = nice to have.

## A1. Call detection and recorder

| # | Feature | Behavior in Retranscript | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 1 | Call detection | Core Audio process list; 2 s start, 8 s stop; responsible-process mapping (see main report) | Rust background thread, `objc2-core-audio` | P0 |
| 2 | Watched apps | Teams, Zoom, Slack huddles, FaceTime, WhatsApp, Chrome, Safari. The user chooses which apps to watch (Settings; key `enabledAppIDs`) | Static bundle ID table plus a stored list of enabled IDs | P0 |
| 3 | Web call naming | Reads tab URLs by AppleScript; Meet and Teams named. Other browser calls named "Google Chrome call" or "Safari call" | `osascript` through `std::process::Command` | P0 |
| 4 | Mini Recorder | Small floating panel with a Record button. It appears when a call starts, when it ends and during transcription. Draggable, can be sent behind other windows, Escape hides it. Shortcut Shift+Cmd+P shows it | Second Tauri window: `always_on_top`, no decorations, `skip_taskbar`; global shortcut plugin | P0 |
| 5 | Record calls automatically | Optional setting. A new call replaces the last recording in the panel; the last one is kept but not transcribed | Setting plus the detector event | P1 |
| 6 | Manual record | Start and stop with Shift+Cmd+R; Dock icon shows "REC" while recording; Dock menu and optional menu bar icon have the controls | Tauri global shortcut, tray icon, macOS dock badge through `objc2` | P0 |
| 7 | Consent notice | First recording shows a notice instead of the Record button. The text depends on the UI language (for example German needs everyone's agreement). Buttons "I Understand, Record" and "Got It" | UI plus a stored flag | P0 |
| 8 | Message to others | A ready text for the call chat, with a Copy button. The text is editable or can be turned off (Settings, General, Calls) | UI plus the clipboard plugin | P1 |
| 9 | Discard recording | Stops without saving, or moves a saved recording to the Trash with its tracks and transcript | `trash` crate | P1 |
| 10 | Silent-track warning | Warns when a track came out completely silent (missing permission gives silence, not an error) | Check the RMS data after recording | P1 |

## A2. Audio capture and mixing

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 11 | System audio | Core Audio process tap in a private aggregate device. All system output, or only the app in the call | FFI to `AudioHardwareCreateProcessTap` | P0 |
| 12 | Microphone | IOProc on the chosen input device. "Same as the app in the call" (default), "System default", or a named device | Core Audio FFI (`cpal` does not follow the call app's device) | P0 |
| 13 | Switch microphone while recording | The file continues in one track; a short silence; sample-rate conversion | Writer that accepts a new input stream; `rubato` crate | P1 |
| 14 | Track files | One 16-bit CAF file per track in `~/Library/Application Support/Retranscript/Sessions/`. Gaps filled with silence. Clock drift corrected with the host clock. Sample-exact alignment | `hound` or a custom writer; mach host-time FFI | P0 |
| 15 | Loudness per frame | RMS per 20 ms frame kept for both tracks | Same, saved beside the track | P0 |
| 16 | Mix | Offline mix with a peak limiter to AAC, 48 kHz stereo, 128 kbps, `.m4a`. Optional separate `.m4a` per track. If export fails, raw tracks stay | AudioToolbox or AVFoundation through `objc2`, or `symphonia` plus an AAC encoder (check licence) | P0 |
| 17 | Microphone activity | Finds when the person at the microphone spoke: floor of -50 dBFS (or 3 times the quietest tenth, up to -20 dBFS); more than twice the leak from system audio; runs under 300 ms apart merge; runs under 200 ms drop. Saved in the mix tags as a `uiso/RTma` box (JSON, centiseconds) | Port the algorithm. Write the MP4 box with the `mp4ameta` crate or a custom atom writer | P0 |
| 18 | Tags | Title, date, encoder "Retranscript" and a recording ID in the audio tags. The ID also sits in an extended attribute on every related file | `mp4ameta`, `xattr` crate | P1 |
| 19 | Recording ID and file family | One recording has: audio, tracks, transcript, answers, edited copies. Rename or Trash applies to all. A rename in Finder is detected and the other files follow | `notify` crate for file watching; xattr ID | P0 |
| 20 | Folder | Default `~/Documents/Retranscript`; changeable in Settings. File name `YYYY-MM-DD HH.MM <call name>.m4a`. Old "Transcriptor" folders are renamed at launch | Same naming rule; migration code if needed | P0 |

## A3. Calendar

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 21 | Name after the event | Picks the event with the call's link first; else the only event in progress with attendees. Example `2026-09-29 14.00 Weekly sync (Google Meet).m4a`. On by default | `objc2-event-kit` | P1 |
| 22 | Attendees | Names and emails go into the transcript header (`Attendees:` line) and the `uiso/RTat` tag. Name Speakers offers them | Same | P1 |
| 23 | Privacy note | Title and attendees are part of the transcript, so they go to the models | Show the same note | P1 |

## A4. Transcription

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 24 | Auto transcribe | After saving, with a 1-minute countdown that the user can cancel | Timer in the UI and core | P0 |
| 25 | Slicing | Equal slices up to the part length; each re-encoded as mono 16 kHz AAC; overlap of 20 s (parts of 5 min or less) or 10 s (longer) when word timestamps are on; words matched across slices so speakers link and no word repeats | Port the algorithm | P0 |
| 26 | Gemini route | `gemini-3.5-transcribe`, Interactions API, Files API upload and delete. Diarization and word timestamps. Parts of 4 min by default, one at a time. A 429 is retried after 65 s | `reqwest` | P0 |
| 27 | OpenRouter route | `/api/v1/audio/transcriptions`, base64 JSON, 3 slices at a time, `verbose_json`, `diarize`, `timestamp_granularities`, `keyterms`, language. Formats M4A, FLAC or WAV by model. Max 18 MB audio per slice. A 400 that refuses an option causes a retry without it; the refusal is remembered per model (`refusedSpeechOptions`) | `reqwest` | P0 |
| 28 | Model capability data | `speech-models.json` says what each model takes. OpenRouter lists are cached a day in `~/Library/Caches/Retranscript/Models`. Bundled snapshots are the fallback | Bundle the JSON files; cache in the Tauri cache dir | P0 |
| 29 | Transcription options | Identify speakers, word timestamps, languages, longest part (Automatic, or a set length), vocabulary, "I'm the only one speaking into my microphone" with "Your name" | Settings UI | P0 |
| 30 | Model picker | Recommended, favorites, recently used, "Browse All Models" with search, price, context length, abilities, star. "Speakers only" filter. Route named next to each model | UI | P1 |
| 31 | Transcribe With / Try Again | Per-recording model choice. Try Again uses the model that failed or the current default | UI plus state | P1 |
| 32 | Failure helpers | Set Up a Model, Add Credits, Keys on OpenRouter, Transcribe With MAI-Transcribe 2 (after a zero-data-retention refusal) | UI plus error mapping | P1 |
| 33 | Transcript file | `<name>.txt`: 2 header lines (plus an Attendees line), one line per turn `[00:12:03] Speaker 2: …`, a blank line and a footer "Transcribed with https://retranscript.app". The parser reads "Speaker N" back | Keep the same format so files stay compatible | P0 |
| 34 | Import audio or video | File menu "Transcribe Audio File…" (Cmd+O) and drag and drop. M4A is copied; other formats are converted. MP4 and MOV give their sound. Named with the recording date plus the file name. The original is unchanged | `symphonia` or AVFoundation; Tauri drag-drop events | P1 |
| 35 | Drop wait | Dropped files wait 1 minute with "Transcribe Now" and "Don't Transcribe" | UI | P2 |

## A5. Speakers

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 36 | Own-voice labeling | Words that fall in the microphone-activity intervals get the user's name (Mac account name, or "Your name"). With no speaker data, others are "Others". With no times, no labels | Port | P0 |
| 37 | Name Speakers | Plays 4 to 8 s samples per speaker; several speakers can share a name; attendees suggested; Undo | Audio playback in the UI | P1 |

## A6. Analysis with models (prompts)

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 38 | Prompts | User-editable prompts (summary, decisions, action items, follow-up email). Each has its own model and effort. Placeholders are supported | Settings store | P0 |
| 39 | Routes | Claude Code CLI; Anthropic API; Gemini; OpenRouter chat (SSE streaming) | `reqwest` with streaming | P0 |
| 40 | Claude Code isolation | `claude -p`, transcript on stdin, `--effort`, empty working directory, `--tools ""`, `--strict-mcp-config`, `--setting-sources project`, `--disable-slash-commands`, own `--system-prompt`, `--no-session-persistence`. Finds `claude` in usual places or through the login shell; the path can be set | `std::process::Command` | P1 |
| 41 | Settings | Answer with, Effort (only levels the model takes), Longest answer (default 16,000 tokens). A too-long transcript is not sent or cut; the analysis fails and names the limit | Settings plus token estimate | P1 |
| 42 | Run options | On demand with Ask; optionally after each transcription (off at first); Ask With (another model once); Custom Prompt (Cmd+Enter) | UI | P1 |
| 43 | Answers | Saved as `<name> - <prompt>.md` with a "Written by" line. "Ask again" moves the old answer to the Trash. Copy as Markdown or Formatted Text (HTML plus plain text on the clipboard) | `pulldown-cmark`; clipboard with two formats | P1 |

## A7. Transcript tools (local, no model)

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 44 | Edited copy | Saved as `<name> - <copy>.txt`. Options: clock or no times, names, blank line between turns, join a speaker's lines, remove hesitations (per language, using language detection), remove a repeated word, a part of the call, keep chosen speakers (others dropped or cut to 10 words). Header ends with `Edited: …`. Undo moves the copy to the Trash | Port; `whatlang` crate for language | P1 |
| 45 | Find and Replace | Whole words, ignore case by default, Unicode word boundaries. Works on transcript, edited copies and answers. Keeps xattrs. Undo | `unicode-segmentation` | P1 |
| 46 | Export subtitles | SRT or WebVTT, speaker names, a cue per line, up to 2.5 words per second | Port | P1 |
| 47 | Undo | Rename, Trash, Name Speakers, Edited copy, Find and Replace | Command-history stack | P1 |

## A8. Main window and library

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 48 | Window | Recorder at the top (Cmd+1), History below. Opens on the last recording. Closing the window keeps the app running and detecting | Main Tauri window; keep the process alive on close | P0 |
| 49 | History | Recordings by day, search that also searches inside transcripts (Cmd+F) | SQLite (FTS5) index or a file scan | P0 |
| 50 | Recording page | Playback (Space), transcript, analyses, switch between transcript and edited copies, play from a transcript time | HTML audio element or Rust player | P0 |
| 51 | Menus | Recording, File, Transcript, Edit, Window menus with the shortcuts listed in the README | Tauri menu API | P1 |
| 52 | Activity window | Log of calls, recordings, transcriptions and renames (Option+Cmd+L). Stored as `activity.jsonl` (last 1,000 entries restored at launch). An "Audio Processes" view lists every audio client process with its owner app and a Copy Report button | Log file plus a UI view | P1 |
| 53 | Launch at login | Supported (`make install`) | `tauri-plugin-autostart` | P1 |

## A9. Settings, keys and accounts

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 54 | Settings tabs | General, Permissions, Models, Transcription, Prompts | UI | P0 |
| 55 | Keys | Gemini, Anthropic and OpenRouter keys in the login keychain. Also read from `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` | `keyring` crate | P0 |
| 56 | OpenRouter connect | OAuth PKCE: random verifier, S256 challenge, a one-shot listener on 127.0.0.1 (callback `/callback`, stops after 10 min), code exchange at `/api/v1/auth/keys`. Reads key limit and usage from `/api/v1/key` | `oauth2` crate or hand-written; `tiny_http` for the listener | P1 |
| 57 | OpenRouter regions | Global, EU (`eu.openrouter.ai`), US (`us.openrouter.ai`); different model lists per region; messages about workspace limits | Setting plus base URL switch | P2 |
| 58 | Zero data retention | Marks models that have a zero-retention provider; "Zero retention only" filter; OpenRouter's refusal is the final answer | Use the `openrouter-*-zdr.json` lists | P2 |
| 59 | Retranscript account | Email sign-in link; credit in euros; packs of 10, 25 and 50 EUR through Stripe in the browser; welcome credit; referral by email invitation (1 EUR each). Credit has priority over saved keys. Default model MAI-Transcribe 2 when needed. **Needs the vendor's server, not part of the app** | Decide whether to build or drop. The server (a Cloudflare Worker in front of OpenRouter) is separate work | P2 |
| 60 | Telemetry | Optional "Share anonymous usage statistics" (on by default in release builds). Random ID, app and macOS versions, chip, language, success or failure by type, route, model, length, time. Posts to `/v1/events`; queue kept up to a week | Decide whether to include. Make it opt-in in a new product | P2 |
| 61 | Permissions page | Shows Microphone, System Audio Recording, Documents folder, Calendar and Automation state | macOS permission checks through `objc2` | P0 |

## A10. Distribution, updates and quality

| # | Feature | Behavior | Tauri approach | Pri |
| --- | --- | --- | --- | --- |
| 62 | Updates | Daily check of `latest.json`; DMG download; SHA-256 check; same Developer ID team and bundle ID required; swap and relaunch | `tauri-plugin-updater` (signature scheme differs) | P1 |
| 63 | Release | GitHub Actions: signed universal build, notarized and stapled, DMG plus ZIP, DMG copied to Cloudflare R2 | Tauri CI with `tauri-action`, Apple signing secrets | P1 |
| 64 | Languages | English and French shipped as per the README text; the bundle has en, de, es, fr, it, nl, pt (UI strings and permission texts). Transcripts, log entries and file names stay English | `i18next` or `fluent`; localized `InfoPlist.strings` through the bundle resources | P1 |
| 65 | Self-tests | `make selftest` suites: capture, synthetic mixing, transcription with canned responses, analysis with a fake `claude`, updates, models, catalog, localization | Rust integration tests with the same fixtures | P1 |
| 66 | Extra | URL scheme `retranscript://` is registered | `tauri-plugin-deep-link` | P2 |

## A11. Permissions and entitlements Tauri must declare

| Item | Value |
| --- | --- |
| Minimum macOS | 14.4 |
| Entitlements | `com.apple.security.device.audio-input`, `com.apple.security.automation.apple-events`, `com.apple.security.personal-information.calendars` |
| Info.plist texts | `NSMicrophoneUsageDescription`, `NSAudioCaptureUsageDescription`, `NSAppleEventsUsageDescription`, `NSCalendarsFullAccessUsageDescription` |
| Other prompts | Documents folder access; Automation prompt per browser |
| Keychain item | Name kept from the old app so keys carry over |

## A12. Suggested delivery phases

1. **Phase 1 (detection and capture):** items 1-3, 11-16, 20. Result: a recording file after a call.
2. **Phase 2 (transcript):** items 24-29, 33, 36, 54-55, 17. Result: a transcript with speaker names.
3. **Phase 3 (product shell):** items 4-10, 19, 48-53, 61.
4. **Phase 4 (analysis and tools):** items 38-47.
5. **Phase 5 (extras):** items 21-23, 30-32, 34, 56-60, 62-66.

## A13. Open questions for the Tauri port

- [ ] Is the Mac App Store a target? It rules out the private `responsibility_get_pid_responsible_for_pid` call.
- [ ] Will the product keep the Retranscript account and credit system? It needs a server.
- [ ] Should telemetry exist, and should it be opt-in?
- [ ] Must transcript, tag and file formats stay compatible with Retranscript files (`.txt` format, `uiso/RTma` and `uiso/RTat` boxes, xattr ID)?
- [ ] Which audio encoder is allowed for AAC output on the other platforms?
- [ ] Windows and Linux: which features have a platform equivalent? System-audio capture, microphone detection and calendar need separate designs.
