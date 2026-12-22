#!/usr/bin/env bash
# Prints the CHANGELOG.md section for a release tag; fails if the tag or the section is missing.
#   scripts/release-notes.sh v0.2.0 [CHANGELOG.md]
set -euo pipefail

tag="${1:?usage: release-notes.sh <tag> [changelog]}"
changelog="${2:-CHANGELOG.md}"

if ! [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "Not a release tag (want vX.Y.Z or vX.Y.Z-pre.N): $tag" >&2
  exit 1
fi

notes=$(awk -v heading="## [${tag#v}]" '
  /^## / { found = index($0, heading) == 1; next }
  found
' "$changelog")

if [[ -z "${notes//[[:space:]]/}" ]]; then
  echo "No notes under '## [${tag#v}]' in $changelog" >&2
  exit 1
fi
printf '%s\n' "$notes"
