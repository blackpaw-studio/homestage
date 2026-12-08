#!/bin/bash
# Apply patches/pyatv-0.18.0-local.patch to an installed pyatv.
# Usage: scripts/apply-pyatv-patch.sh <site-packages dir>
# Dry-runs first so any reject fails the build before files are touched.
set -euo pipefail
site="${1:?usage: $0 <site-packages>}"
patch_file="$(cd "$(dirname "$0")/.." && pwd)/patches/pyatv-0.18.0-local.patch"
[ -d "$site/pyatv" ] || { echo "no pyatv in $site" >&2; exit 1; }
cd "$site"
patch -p1 --forward --dry-run --silent < "$patch_file"
patch -p1 --forward --silent < "$patch_file"
echo "patched pyatv in $site"
