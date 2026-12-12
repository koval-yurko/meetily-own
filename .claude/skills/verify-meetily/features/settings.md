# Settings

The Settings page lets a user change general preferences, recording options (save audio, save location, default devices), the transcription model and the summary provider. Changes are saved at once and persist across restarts.

## Sub-features

- `settings-open`: the sidebar "Settings" or the tray "Settings" opens `/settings`.
- `settings-tabs`: the tabs "General", "Recordings", "Transcription", "Summary" and "Beta".
- `settings-recordings`: "Recording Settings" with "Save Audio Recordings", "Save Location" and "Default Audio Devices".
- `settings-general`: "Notifications" and "Data Storage Locations" (only "Meeting Recordings" with its path and "Open Folder"; the data dir has no UI).
- `settings-persist`: a changed value is still set after `stop` and `launch`.

## How to get to it (user POV)

- The sidebar item "Settings".
- The tray menu item "Settings".

## Driving it with control-meetily

Preconditions:

- Onboarding completed. Settings is not reachable during onboarding.

- **Open.** The sidebar gear is an icon button with no name. Take its position from a `shot` (2026-12-13: window pixel 63,676, so screen point 346,467 with the window at 314,129) and run `$C click-at <x> <y>`. Then run `$C wait-for "Data Storage Locations"` and `$C shot settings-open`. The General tab opens first.
- **General tab.** `$C tree` shows "Meeting Recordings" and the recordings path. `$C click AXButton "Open Folder"` opens the folder in Finder; the log line is `Opened recordings folder: <path>`.
- **Recordings tab.** Click the "Recordings" tab (its role comes from `tree`; a Radix tab is usually `AXRadioButton` or `AXButton`). Then run `$C wait-for "Save Location"` and `$C shot settings-recordings`. The tree shows the current save folder path.
- **Persist.** Toggle "Save Audio Recordings". Then run `$C stop`, `$C launch` and open the tab again. The toggle keeps the new value. Read the stored value with `$C db "select * from settings"`.

## Gotchas

- `settings-open` and `settings-general` proven 2026-12-13 in the dev build. The other sub-features are not proven yet.
- Radix switches report their state in `value` (0/1) in the AX tree, not in the name. Compare `value` before and after the toggle.
- Turning off "Save Audio Recordings" changes the recording feature. Turn it back on in cleanup.
