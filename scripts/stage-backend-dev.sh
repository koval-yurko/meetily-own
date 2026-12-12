#!/usr/bin/env bash
# Stage a placeholder for the backend sidecar, so that `tauri dev` compiles
# without a PyInstaller build. The placeholder runs python-backend/ from source
# with uv. To run the backend yourself instead, set MEETILY_BACKEND_URL (and
# MEETILY_BACKEND_TOKEN) before `pnpm run tauri:dev`: the app then starts no sidecar.
# Do not use the placeholder for a release build: it needs this checkout and uv.
# It loads the repository's .env (git-ignored), so dev runs use CLAUDE_OCP_* from there.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TRIPLE="$(rustc -vV | awk '/^host:/ {print $2}')"
DEST="$ROOT/frontend/src-tauri/binaries/meetily-own-backend-$TRIPLE"
UV="$(command -v uv)"

mkdir -p "$(dirname "$DEST")"
cat > "$DEST" <<SH
#!/bin/sh
# Dev placeholder written by scripts/stage-backend-dev.sh.
# Dev only: the local .env (CLAUDE_OCP_*, ...) overrides Settings; see model-interfaces.md section 9.
if [ -f "$ROOT/.env" ]; then set -a; . "$ROOT/.env"; set +a; fi
exec "$UV" run --quiet --project "$ROOT/python-backend" meetily-own-backend "\$@"
SH
chmod +x "$DEST"
echo "Staged $DEST"
