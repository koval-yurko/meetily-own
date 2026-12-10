#!/bin/zsh
# Install and register the GitHub Actions runner for this repository.
#
#   actions-runner/register.sh            download (if missing), register, write the job environment
#   actions-runner/register.sh --replace  register again, e.g. after GitHub removed the runner (14 days offline)
#
# The runner program, its credentials, its own Rust toolchains and its work
# folder go to actions-runner/runner/ (gitignored). It is started by the
# LaunchAgent actions-runner/ai.meetily.runner.plist; this script starts
# nothing. See actions-runner/README.md.

set -eu

readonly SCRIPT_DIR="${0:A:h}"
readonly REPO_ROOT="${SCRIPT_DIR:h}"
readonly EXPECTED_ROOT=/Users/koval/dev/test/meetily-own
readonly RUNNER_DIR=$SCRIPT_DIR/runner
readonly REPO_URL=https://github.com/koval-yurko/meetily-own
readonly RUNNER_NAME=meetily-mac
readonly RUNNER_LABEL=meetily-mac
readonly LOG_DIR=$HOME/Library/Logs/meetily-own
# The runner's own rustup and cargo. dtolnay/rust-toolchain runs `rustup default`,
# which must not change the owner's ~/.rustup.
readonly RUSTUP_HOME_DIR=$RUNNER_DIR/rustup
readonly CARGO_HOME_DIR=$RUNNER_DIR/cargo

# The plist and the hook path are baked to this root.
if [[ $REPO_ROOT != "$EXPECTED_ROOT" ]]; then
  print -u2 "[runner] refusing: this checkout is $REPO_ROOT, the plist is baked to $EXPECTED_ROOT"
  exit 1
fi

replace=0
case ${1:-} in
  '') ;;
  --replace) replace=1 ;;
  *) print -u2 "usage: ${0:t} [--replace]"; exit 2 ;;
esac

command -v jq >/dev/null || { print -u2 "[runner] jq is missing (macOS 15+ ships /usr/bin/jq, or brew install jq)"; exit 1; }

# ---- 1. Download and verify ----------------------------------------------
if [[ ! -x $RUNNER_DIR/config.sh ]]; then
  release=$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest)
  version=$(print -r -- "$release" | jq -r '.tag_name | ltrimstr("v")')
  expected_sha=$(print -r -- "$release" | jq -r '.body | capture("<!-- BEGIN SHA osx-arm64 -->(?<h>[0-9a-f]{64})<!-- END SHA osx-arm64 -->").h')
  archive=actions-runner-osx-arm64-$version.tar.gz
  [[ -n $version && ${#expected_sha} == 64 ]] || { print -u2 "[runner] could not read the latest release and its SHA-256"; exit 1; }

  mkdir -p "$RUNNER_DIR"
  print "[runner] downloading $archive"
  curl -fL -o "$RUNNER_DIR/$archive" "https://github.com/actions/runner/releases/download/v$version/$archive"
  actual_sha=$(shasum -a 256 "$RUNNER_DIR/$archive" | cut -d' ' -f1)
  if [[ $actual_sha != "$expected_sha" ]]; then
    rm -f "$RUNNER_DIR/$archive"
    print -u2 "[runner] SHA-256 mismatch for $archive: got $actual_sha, release notes say $expected_sha"
    exit 1
  fi
  tar -xzf "$RUNNER_DIR/$archive" -C "$RUNNER_DIR"
  rm -f "$RUNNER_DIR/$archive"
  print "[runner] unpacked runner $version (SHA-256 verified)"
fi

# ---- 2. Register ------------------------------------------------------------
if [[ ! -f $RUNNER_DIR/.runner ]] || (( replace )); then
  print "Registration token: repo Settings > Actions > Runners > New self-hosted runner (valid 1 hour)."
  print -n "Paste the token: "
  read -rs token
  print
  [[ -n $token ]] || { print -u2 "[runner] no token given"; exit 1; }
  (cd "$RUNNER_DIR" && ./config.sh --url "$REPO_URL" --token "$token" \
    --name "$RUNNER_NAME" --labels "$RUNNER_LABEL" --work _work --unattended --replace)
  unset token
else
  print "[runner] already registered as $(jq -r '.agentName // "?"' "$RUNNER_DIR/.runner" 2>/dev/null) (use --replace to register again)"
fi

# config.sh writes .credentials readable by every user; it holds the runner's identity.
chmod 600 "$RUNNER_DIR"/.credentials(N) "$RUNNER_DIR"/.credentials_rsaparams(N)

# ---- 3. Service entry point -------------------------------------------------
# The plist starts runsvc.sh in the runner root, the file `svc.sh install` would
# copy. Copied on every run, so a self-updated runner gets the current one.
cp "$RUNNER_DIR/bin/runsvc.sh" "$RUNNER_DIR/runsvc.sh"
chmod u+x "$RUNNER_DIR/runsvc.sh"
mkdir -p "$LOG_DIR"
print "[runner] placed runsvc.sh, log folder $LOG_DIR"

# ---- 4. The runner's own rustup ---------------------------------------------
# --no-modify-path: the rustup installer must not edit the owner's shell profile.
# With rustup on .path, dtolnay/rust-toolchain skips its own installer (which edits it).
if [[ ! -x $CARGO_HOME_DIR/bin/rustup ]]; then
  print "[runner] installing rustup into $CARGO_HOME_DIR"
  curl --proto '=https' --tlsv1.2 -fsSL https://sh.rustup.rs |
    RUSTUP_HOME=$RUSTUP_HOME_DIR CARGO_HOME=$CARGO_HOME_DIR sh -s -- -y --no-modify-path --default-toolchain none
fi

# ---- 5. Job environment -----------------------------------------------------
# The runner reads .env and .path in its own folder at start. config.sh writes
# both; replace only the lines this setup owns.
readonly OWN_KEYS=(RUSTUP_HOME CARGO_HOME ACTIONS_RUNNER_HOOK_JOB_STARTED)
touch "$RUNNER_DIR/.env"
grep -v -E "^($(IFS='|'; print -r -- "${OWN_KEYS[*]}"))=" "$RUNNER_DIR/.env" > "$RUNNER_DIR/.env.tmp" || true
cat >> "$RUNNER_DIR/.env.tmp" <<ENV
RUSTUP_HOME=$RUSTUP_HOME_DIR
CARGO_HOME=$CARGO_HOME_DIR
ACTIONS_RUNNER_HOOK_JOB_STARTED=$SCRIPT_DIR/hooks/job-started.sh
ENV
mv -f "$RUNNER_DIR/.env.tmp" "$RUNNER_DIR/.env"
print -r -- "$CARGO_HOME_DIR/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" > "$RUNNER_DIR/.path"
print "[runner] wrote $RUNNER_DIR/.env and .path"

print "[runner] done. Next: link the plist and bootstrap ai.meetily.runner (actions-runner/README.md). Nothing was started."
