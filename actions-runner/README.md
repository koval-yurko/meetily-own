# actions-runner — the GitHub Actions runner on this Mac

This folder holds the self-hosted runner `meetily-mac`. It builds, signs and uploads the macOS
release when `.github/workflows/release.yml` runs on `master`. Only the `build-macos` job runs
here (through `.github/workflows/build.yml` with the `runs-on` input). The tests, the draft
release, the updater check and the publish step stay on GitHub-hosted runners.

The setup is a copy of the runner in `koval-yurko/mastra-factory` (`actions-runner/`).

| Path | In git | What it is |
| --- | --- | --- |
| `register.sh` | yes | Downloads the runner, checks its SHA-256, registers it, installs the runner's own rustup, writes its job environment. |
| `ai.meetily.runner.plist` | yes | The LaunchAgent that keeps the runner running. |
| `hooks/job-started.sh` | yes | Runs before every job (as `/bin/bash -e`, so plain bash only). Fails every job that is not the owner's `release.yml` on `master`. |
| `hooks/test-job-started.sh` | yes | Self-test of the hook. Run it after every change to the hook. |
| `runner/` | no | The runner program, its credentials (`.runner`, `.credentials*`), its `.env`, `.path`, its own `rustup/` and `cargo/`, and `_work/`. |

Warning: `git clean -fdx` deletes `runner/`, including the registration. Use `git clean -fd`.

## Install

Do these steps in order, once, in the main checkout `/Users/koval/dev/test/meetily-own` on
`master`. The plist and `register.sh` contain this path. A worktree does not work.

**Before you start**

- Xcode Command Line Tools (`xcode-select -p` prints a path), and `cmake` (`brew install cmake`).
  The build compiles `llama-helper` and whisper.cpp.
- `jq` is installed (`/usr/bin/jq` ships with macOS 15+, or `brew install jq`).
- You are logged in to macOS as your normal user. A LaunchAgent runs only in a logged-in session.
- The "Developer ID Application" certificate and its private key are in your login keychain, and
  `/usr/bin/codesign` may use the key. See "Code signing on this Mac" below. Without it, the
  "Verify certificate" step of `build-macos` fails.

1. **GitHub settings.** Apply "Security" below.

2. **Registration token.** Repo Settings > Actions > Runners > New self-hosted runner. Copy the
   token from the `./config.sh` line. It is valid for 1 hour.

3. **Register.**

   ```sh
   actions-runner/register.sh       # paste the token when asked; it is not echoed
   ```

   Expected last line: `[runner] done. … Nothing was started.`

4. **Place the LaunchAgent.**

   ```sh
   ln -sf /Users/koval/dev/test/meetily-own/actions-runner/ai.meetily.runner.plist ~/Library/LaunchAgents/
   ```

5. **Start the runner.**

   ```sh
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ai.meetily.runner.plist
   launchctl kickstart gui/$(id -u)/ai.meetily.runner
   tail -n 5 ~/Library/Logs/meetily-own/runner.log
   ```

   Expected: `√ Connected to GitHub`, then `Listening for Jobs`. Settings > Actions > Runners
   shows `meetily-mac` as **Idle**.

6. **Check the guard.** Do "Check it" at the end of "Security" below.

7. **First release.** Push to `master` (or Actions > Release > Run workflow on `master`). The
   `build-macos` job shows `meetily-mac` as its runner, and the release gets the `.dmg`, the
   `.app.tar.gz` and its `.sig`.

   **Stay at the screen for the first release.** About 5–6 minutes after the build starts, the DMG
   step asks Finder to place the icons in the DMG window. macOS shows "… wants access to control
   Finder". Click **Allow** within 2 minutes, or the step times out (`AppleEvent timed out (-1712)`).
   macOS remembers the answer (System Settings > Privacy & Security > Automation). A Finder window
   of the new DMG opens and closes during this step: do not touch it.

### What register.sh does

1. Downloads the newest `actions-runner-osx-arm64-<version>.tar.gz` into `runner/` and checks its
   SHA-256 against the value in the release notes. Skipped when `runner/config.sh` exists.
2. Registers with `config.sh --name meetily-mac --labels meetily-mac --work _work --unattended --replace`.
   GitHub adds the labels `self-hosted`, `macOS` and `ARM64`. Skipped when `runner/.runner`
   exists, unless you pass `--replace`.
3. Sets `runner/.credentials` to mode 600 (`config.sh` writes it readable by every user).
4. Copies `runner/bin/runsvc.sh` to `runner/runsvc.sh`, which the plist starts, and makes
   `~/Library/Logs/meetily-own/`. `./svc.sh install` is not used: it writes its own plist.
5. Installs rustup into `runner/cargo` and `runner/rustup` with `--no-modify-path`. The build
   uses `dtolnay/rust-toolchain`, which runs `rustup default` and, without rustup on the PATH,
   installs rustup with a change to your shell profile. The runner's own rustup keeps your
   `~/.rustup`, `~/.cargo` and shell profile unchanged.
6. Writes these keys to `runner/.env` (the runner's file), and keeps the lines `config.sh` wrote:

   | Key | Value |
   | --- | --- |
   | `RUSTUP_HOME` | `runner/rustup` |
   | `CARGO_HOME` | `runner/cargo` |
   | `ACTIONS_RUNNER_HOOK_JOB_STARTED` | `hooks/job-started.sh` |

7. Writes `runner/.path` with `runner/cargo/bin` first, then Homebrew and the system folders.

It is safe to run again, and it starts nothing. Run it again after a runner self-update, then
restart the runner, because the runner reads `.env` and `.path` only at start.

### Code signing on this Mac

`release.yml` signs (`sign-binaries: true`). On this runner the build signs with the
"Developer ID Application" identity in your **login keychain**:

- `build.yml` skips "Import Apple Developer Certificate" and does not pass `APPLE_CERTIFICATE` to
  Tauri on this runner. Both would put a new keychain in front of yours.
- Import the certificate into the login keychain once. In Keychain Access, open the private key >
  Access Control and allow `/usr/bin/codesign`, or the first job waits for a dialog.
- Check it: `security find-identity -v -p codesigning | grep "Developer ID Application"` prints
  at least 1 line.
- Let `codesign` use the key without a dialog (asks for your login password):
  `security set-key-partition-list -S apple-tool:,apple:,codesign: -s ~/Library/Keychains/login.keychain-db`
- The plist has no `SessionCreate` (GitHub's template has it): in a new security session the login
  keychain is not unlocked, and `codesign` fails with `errSecInternalComponent`.

**Notarization is off in the build.** Tauri notarizes when `APPLE_ID`, `APPLE_PASSWORD` and
`APPLE_TEAM_ID` exist, and then waits for Apple's queue (40 seconds to more than 30 minutes). The
build passes them only with `notarize: true`. Notarization only removes the Gatekeeper warning when
a browser-downloaded DMG is opened; the signature alone keeps the app identity and its macOS
permissions, and updates through the updater do not need it. To notarize without waiting, set the
repository variable `NOTARIZE_AFTER_RELEASE` to `true`: the `notarize` job then sends the published
DMG to Apple with `--no-wait` and writes the submission id in the run summary.
- Notarization still uses the `APPLE_ID`, `APPLE_PASSWORD` and `APPLE_TEAM_ID` secrets.

The updater signature uses the `TAURI_SIGNING_PRIVATE_KEY` secrets, as on GitHub-hosted runners.

### Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `register.sh`: `refusing: this checkout is …` | You ran it in a worktree or another clone | Run it in `/Users/koval/dev/test/meetily-own` |
| `launchctl list` shows `-` and a non-zero status for `ai.meetily.runner` | The service exits at start | Read `runner.err.log` first, then `runner/_diag/` |
| `build-macos` waits in "Queued" | The runner is offline, or its labels do not match | Settings > Actions > Runners; restart the runner |
| Runner gone from Settings > Actions > Runners | GitHub removes a runner after 14 days offline | New token, then `actions-runner/register.sh --replace` and a runner restart |
| Job fails in "Set up runner" with `exit code 127` | The hook uses a non-bash command | Keep `hooks/job-started.sh` plain bash |
| Job fails in "Set up runner" with `[runner-guard] refused` | The hook refused it: wrong branch, workflow, actor or event | Expected for anything but the owner's release. The log line names the field. |
| "Build with Tauri" fails with `errSecInternalComponent` | `codesign` cannot use the key: it needs a dialog, or the runner runs in a separate security session | `security set-key-partition-list -S apple-tool:,apple:,codesign: -s ~/Library/Keychains/login.keychain-db`; keep `SessionCreate` out of the plist |
| DMG step fails after about 2 minutes; local `bundle_dmg.sh` shows `AppleEvent timed out (-1712)` | No Automation permission to control Finder (dialog not answered) | System Settings > Privacy & Security > Automation: allow Finder for the runner entry, or watch the next run and click Allow |
| "install Rust" fails: `rustc: command not found`, and rustup says "self-update is disabled" (the Homebrew rustup) | `runner/cargo/bin/rustup` was deleted; `swatinem/rust-cache` with `cache-bin: true` removes it after a job | `actions-runner/register.sh` (reinstalls it); keep `cache-bin` off for the self-hosted runner in `build.yml` |
| Build fails with `cmake` not found | No cmake on `.path` | `brew install cmake` |

## Operate

| Task | Command |
| --- | --- |
| Restart the runner | `launchctl kickstart -k gui/$(id -u)/ai.meetily.runner` |
| Stop the runner | `launchctl bootout gui/$(id -u)/ai.meetily.runner` |
| Logs | `~/Library/Logs/meetily-own/runner.log`, `runner.err.log`; job logs in `runner/_diag/` |
| Why did the last job fail? | `grep -E 'Arguments\|exit code\|Step result' "$(ls -t actions-runner/runner/_diag/Worker_*.log \| head -1)" \| tail -n 20` |
| Register again | `actions-runner/register.sh --replace`, then restart the runner |
| After a runner self-update | `actions-runner/register.sh`, then restart the runner |
| Test the hook | `actions-runner/hooks/test-job-started.sh` (expected: `all cases pass`) |
| Free disk space | `actions-runner/runner/_work/` holds the last job checkout with its `target/` folder. `actions/checkout` deletes `target/` at the start of each job (`git clean -ffdx`), so builds compile again from the `swatinem/rust-cache` cache. To free space, stop the runner, then `rm -rf actions-runner/runner/_work/meetily-own` |
| Remove | Stop it, then `cd actions-runner/runner && ./config.sh remove --token <removal token>` (Settings > Actions > Runners > the runner > Remove) |

The runner updates itself. A self-update restarts the runner process only.

## Security — only the owner can use this runner

A job on this runner runs as your macOS user. It can read your files and your login keychain.
The repository is **public**, and GitHub advises against self-hosted runners on public repos:
anyone can fork one and open a pull request whose workflow asks for this runner. Four layers keep
other people's code off it.

### 1. Who can start a workflow

- Settings > Actions > General > "Approval for running fork pull request workflows from
  contributors" = **Require approval for all external contributors**. Never approve a run you did
  not read. The hook (layer 3) still refuses every job that is not `release.yml` on `master` by
  the owner, before any step runs.
- Settings > Collaborators: nobody.
- Settings > Deploy keys: no key with write access.
- Account Settings > Applications: remove every app with access to this repo that does not need it.
- Personal access tokens: fine-grained, limited to the repos they need. Delete unused classic
  tokens with `repo` or `workflow` scope.
- Two-factor authentication on, with a passkey or security key.

### 2. Repository settings

Settings > Actions > General:

| Setting | Value |
| --- | --- |
| Actions permissions | Allow `koval-yurko`, and select non-`koval-yurko`, actions; allow actions created by GitHub. Add every action `release.yml` and `build.yml` use. |
| Fork pull request workflows | Require approval for all external contributors. |
| Workflow permissions | Read repository contents. (`release.yml` asks for `contents: write` per job.) |
| Allow GitHub Actions to create and approve pull requests | Off. |

Settings > Rules > Rulesets, target `master`: restrict deletions, block force pushes.

Settings > Actions > Runners: one runner, `meetily-mac`.

### 3. The hook

`hooks/job-started.sh` fails a job unless the repository, `refs/heads/master`, the workflow file
(`release.yml` on `master`; a job of `build.yml` that `release.yml` calls carries the ref of
`release.yml`), the actor, the triggering actor (`koval-yurko`) and the event (`push` or
`workflow_dispatch`) all match. Its path is in `runner/.env`, outside git, so a pushed commit
cannot switch it off. A changed hook takes effect only after a pull into this checkout. Run
`hooks/test-job-started.sh` after every change to the hook.

### 4. The workflow

Only `push` to `master` and `workflow_dispatch` start `release.yml`. The first job (`test`) and the
`build-macos` job have `if:` checks on the repository, branch and actor. All other jobs depend on
`test`, so a refused run skips every job and makes no draft release. The `build-macos` checkout uses
`persist-credentials: false`. Never add `pull_request`, `pull_request_target`, `issue_comment` or
`workflow_run` to `release.yml`.

### Check it

1. Push a branch `test/runner-guard` with a workflow that runs on that branch with
   `runs-on: [self-hosted, meetily-mac]`. Expected: the job fails in "Set up runner" with
   `[runner-guard] refused`. No step runs.
2. Run `Release` with `workflow_dispatch` on a branch other than `master`. Expected: all jobs are
   skipped, and Releases shows no new draft.
3. Delete the branch.
