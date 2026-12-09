# Settings

The Settings page lets a user change general preferences, recording options (save audio, save location, default devices), the transcription model and the summary provider. Changes are saved at once and persist across restarts.

## Sub-features

- `settings-open`: the sidebar "Settings" or the tray "Settings" opens `/settings`.
- `settings-tabs`: the tabs "General", "Recordings", "Transcription", "Summary" and "Beta".
- `settings-recordings`: "Recording Settings" with "Save Audio Recordings", "Save Location" and "Default Audio Devices".
- `settings-general`: "Notifications" and "Data Storage Locations".
- `settings-persist`: a changed value is still set after `stop` and `launch`.

## How to get to it (user POV)

- The sidebar item "Settings".
- The tray menu item "Settings".

## Driving it with control-meetily

Preconditions:

- Onboarding completed. Settings is not reachable during onboarding.

- **Open.** Run `$C click AXButton "Settings"` (check the role first with `$C tree "Settings"`). Then run `$C wait-for "General"` and `$C shot settings-open`.
- **Recordings tab.** Click the "Recordings" tab (its role comes from `tree`; a Radix tab is usually `AXRadioButton` or `AXButton`). Then run `$C wait-for "Save Location"` and `$C shot settings-recordings`. The tree shows the current save folder path.
- **Persist.** Toggle "Save Audio Recordings". Then run `$C stop`, `$C launch` and open the tab again. The toggle keeps the new value. Read the stored value with `$C db "select * from settings"`.

## Gotchas

- Not proven yet.
- Radix switches report their state in `value` (0/1) in the AX tree, not in the name. Compare `value` before and after the toggle.
- Turning off "Save Audio Recordings" changes the recording feature. Turn it back on in cleanup.
