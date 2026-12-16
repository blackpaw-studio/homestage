#!/usr/bin/env bash
# Regenerate every docs screenshot: UI shots (Playwright on the e2e fake backends) into
# site/src/assets/screenshots/ and rendered cards (the director's renderers on fixture data) into
# site/src/assets/cards/. Run by hand when the UI changes; CI never does. Wrap it in `heavy` on the build host.
# Uses this machine's Chromium (macOS fonts), so it ignores PW_TEST_CONNECT_*.
# Needs the repo venv with the local pyatv patch: run ./setup.sh once on a fresh checkout.
set -euo pipefail
cd "$(dirname "$0")/../.."

npm --prefix web ci
npm --prefix web run build
npm --prefix web run shots:docs
uv run --frozen python scripts/docs-cards.py
