#!/usr/bin/env bash
# Change the app version in one place.
#   bash scripts/bump_version.sh          # 0.6.2 -> 0.6.3
#   bash scripts/bump_version.sh minor    # 0.6.2 -> 0.7.0
#   bash scripts/bump_version.sh 1.0.0    # set an exact version
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v node >/dev/null 2>&1; then
  echo "Node.js is not in PATH. Install Node.js 20 or newer first." >&2
  exit 1
fi

node "$ROOT/scripts/bump_version.mjs" "${1:-patch}"
