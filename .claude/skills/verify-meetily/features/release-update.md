# Install a release and update it

A user installs a published Meetily-Own release from its DMG. The app starts its Python backend sidecar (`meetily-own-backend`), and About shows the backend version. When a newer release exists, the user installs the update while the sidecar runs. macOS must not ask again for Microphone or System Audio (Screen Recording) permission after the update, because the new bundle has the same bundle ID and the same Developer ID team.

## Sub-features

- `release-install`: the DMG from the GitHub release installs into `/Applications`, and the signature is valid (team `4FWU8YBV4X`).
- `release-sidecar`: the app starts 1 backend (2 processes: the PyInstaller bootloader and Python), and About shows "Backend: v<version>".
- `release-sidecar-stop`: after a quit or a crash of the app, no backend process stays.
- `release-permissions`: the first recording asks for System Audio (and Microphone if not granted yet). The user answers.
- `release-update`: "Check for Updates" finds release N+1 and installs it while the sidecar runs. The app restarts with N+1 and a new sidecar.
- `release-permissions-kept`: a recording after the update starts with no permission dialog.

## How to get to it (user POV)

- Install: open the DMG from https://github.com/koval-yurko/meetily-own/releases and drag the app into Applications.
- About: Settings → the "About Meetily-Own" button (top left), or the tray menu "Settings".
- Update: About → "Check for Updates", or the tray menu "Check for Updates".
- Recording: the red mic button at the bottom of the main page.

## Driving it with control-meetily

Preconditions:

- Onboarding is completed in the data dir. About is not reachable before that, and onboarding completes only after "Let's Go" (model downloads). On this Mac the owner completed it on 2026-12-11. Never press "Let's Go" yourself.
- The screen is unlocked. While it is locked, the AX tree has no window and `open-installed` stops with an error.
- No dev instance runs (`$C stop`), because the app is single-instance.

Steps (proven 2026-12-11 with v0.6.13):

1. **Install N.** `$C install-release v0.6.13`. Expect "installed v0.6.13 ... TeamIdentifier=4FWU8YBV4X".
2. **Sidecar.** `$C open-installed`, then `$C click AXPopUpButton "About Meetily-Own"`, `$C wait-for "Backend:"` and `$C tree "v0."`. Expect `AXStaticText | v0.6.13` next to "Backend:". `$C shot release-about`. Close About with `$C click AXButton "Close"`.
3. **Permissions.** Go to the main page. The mic button has no name: in a 1100x700 window at (314,129) it is at about (898,749); take it from a `shot`. `$C click-at 898 749`, then `$C wait-permission`. The user clicks Allow. The menu bar then shows the purple screen-capture indicator. Note: the recording starts at once with the microphone only, while the dialog is still open.
4. **Stop the recording.** The stop button is at about (921,752) while recording. `$C click-at 921 752`, then `$C wait-for "Recording saved" 120`.
5. **Release N+1.** A docs-only commit makes no release. Run `gh workflow run release.yml --repo koval-yurko/meetily-own --ref master` (the owner only) and wait for the run to publish N+1.
6. **Update while the sidecar runs.** `$C backend` (note the pids). About → `$C click AXButton "Check for Updates"`, then follow the update dialog (`$C tree` for its buttons). After the restart: `$C backend` shows new pids and no ORPHAN, and About shows "Backend: v<N+1>".
7. **Permissions kept.** Start a recording again (step 3 position), then `$C wait-permission 10`. Expect "no permission dialog", and take a full-screen `screencapture` as proof. Stop the recording (step 4).
8. **Quit and crash.** `$C quit` must print "no backend process". For a crash: `$C open-installed`, `kill -9 $(pgrep -x meetily-own)`, wait 2 s, `$C backend` must print "no backend process".

## Gotchas

- A script cannot click Allow in a macOS permission dialog: macOS ignores synthetic clicks there. `wait-permission` notifies the user and waits.
- The permission dialog belongs to the process `UserNotificationCenter`. Count its windows to know if it is open; the process `universalAccessAuthWarn` also exists but does not show the window count.
- Do not detect "recording started" with the pattern `recording`: "Start recording to see live transcription" matches it. Use "Listening for speech" or the absence of the start text.
- `install-release` moves an existing `/Applications/Meetily-Own.app` aside instead of deleting it. Clean `/tmp/meetily-verify/app-backup-*` by hand.
- A release DMG is not notarized. A download in a browser gets the quarantine flag, and Gatekeeper then warns. `gh release download` sets no quarantine flag, so the script sees no warning; a user does.
- The installed app and the dev build share the data dir and the permissions entry of the bundle ID. A permission granted to one is granted to the other only when both are signed by the same team; the dev build is ad-hoc signed.
