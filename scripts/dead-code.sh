#!/usr/bin/env bash
# Report dead code: knip (frontend TS), vulture and ruff F401 (Python sidecar).
# Runs every check, then exits 1 if any check found something. Rust: rustc warnings.
set -uo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
status=0

echo "== knip (frontend)"
(cd "$root/frontend" && pnpm exec knip --no-progress) || status=1

echo "== vulture (python-backend)"
(cd "$root/python-backend" && uv run --frozen vulture) || status=1

echo "== ruff F401 unused imports (python-backend)"
(cd "$root/python-backend" && uv run --frozen ruff check --select F401 src tests) || status=1

exit $status
