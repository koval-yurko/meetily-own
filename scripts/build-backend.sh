#!/usr/bin/env bash
# Freeze python-backend/ with PyInstaller into the Tauri sidecar
# frontend/src-tauri/binaries/meetily-own-backend-<target-triple>.
#
# Usage: scripts/build-backend.sh [codesign-identity]
#   With an identity, PyInstaller signs every .so and .dylib it collects (and the
#   binary) with it. Use the Developer ID of the app: macOS library validation
#   refuses libraries from another team. Tauri signs the binary again when it bundles.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IDENTITY="${1:-}"
TRIPLE="${TARGET_TRIPLE:-$(rustc -vV | awk '/^host:/ {print $2}')}"
VERSION="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['version'])" "$ROOT/frontend/src-tauri/tauri.conf.json")"
NAME="meetily-own-backend-$TRIPLE"
OUT="$ROOT/frontend/src-tauri/binaries"

cd "$ROOT/python-backend"
echo "VERSION = \"$VERSION\"" > src/meetily_backend/_build_version.py
uv sync --frozen

args=(--onefile --noconfirm --clean --name "$NAME" --paths src
      --distpath "$OUT" --workpath build/pyinstaller --specpath build
      --add-data "$ROOT/python-backend/src/meetily_backend/migrations:meetily_backend/migrations"
      --add-data "$ROOT/python-backend/src/meetily_backend/templates/*.json:meetily_backend/templates"
      # uvicorn imports its WebSocket protocol by name at run time (WS /transcribe); PyInstaller cannot see it.
      --collect-submodules uvicorn --collect-submodules websockets)
if [[ -n "$IDENTITY" ]]; then
  args+=(--codesign-identity "$IDENTITY")
fi
uv run --frozen pyinstaller "${args[@]}" meetily-own-backend.py

test "$("$OUT/$NAME" --version)" = "$VERSION"
echo "Built $OUT/$NAME ($VERSION)"
