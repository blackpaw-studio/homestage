#!/bin/bash
# Rebuild .venv from uv.lock: stock pyatv 0.18.0 + srptools<2 + local patches.
set -euo pipefail
cd "$(dirname "$0")"
# Copy, never hardlink/clone from the uv cache: the patch edits installed files.
export UV_LINK_MODE=copy
rm -rf .venv
uv sync -q --frozen -p 3.12
site="$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
scripts/apply-pyatv-patch.sh "$site"
.venv/bin/python -c 'import pyatv.protocols.raop.protocols.mr_register'
echo "ok: $(.venv/bin/python -c 'import pyatv.const as c; print(c.__version__)')"
