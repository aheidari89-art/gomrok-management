#!/usr/bin/env bash
# When frontend/package.json gets a new version, CHANGELOG.md and the documents
# that state the app version must mention it too.
#   bash scripts/check_version_docs.sh            # base ref from GITHUB_BASE_REF
#   bash scripts/check_version_docs.sh main       # base ref as an argument
set -euo pipefail

PKG="frontend/package.json"
DOCS=(
  CHANGELOG.md
  README.md
  docs/testing.md
  docs/api.md
  docs/known_limitations.md
  docs/user_guide.md
  BUILD-ALL-GUIDE-FA.txt
)

BASE_REF="${1:-${GITHUB_BASE_REF:-}}"
CURRENT="$(node -p "require('./${PKG}').version")"

if [ -z "$BASE_REF" ]; then
  echo "No base branch, so there is nothing to compare. Skip."
  exit 0
fi

BASE="origin/${BASE_REF}"
git fetch --no-tags --depth=1 origin "$BASE_REF" >/dev/null 2>&1 || true
if ! git rev-parse --verify -q "$BASE" >/dev/null; then
  echo "Cannot read ${BASE}. Skip the docs check."
  exit 0
fi

if ! git diff --name-only "$BASE" HEAD -- "$PKG" | grep -q .; then
  echo "${PKG} did not change. The docs check is not needed."
  exit 0
fi

BASE_VERSION="$(git show "${BASE}:${PKG}" | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' | head -1)"
if [ "$BASE_VERSION" = "$CURRENT" ]; then
  echo "${PKG} changed, but the version is still ${CURRENT}. The docs check is not needed."
  exit 0
fi

echo "The version changed from ${BASE_VERSION:-unknown} to ${CURRENT}. Checking the docs."

missing=()
for file in "${DOCS[@]}"; do
  [ -f "$file" ] || continue
  if ! grep -qF "$CURRENT" "$file"; then
    missing+=("$file")
  fi
done

if [ "${#missing[@]}" -gt 0 ]; then
  echo "FAIL: these files do not mention ${CURRENT}:"
  printf ' - %s\n' "${missing[@]}"
  echo "Update the CHANGELOG heading and the version line of each document."
  exit 1
fi

echo "OK: CHANGELOG.md and the documents mention ${CURRENT}."
