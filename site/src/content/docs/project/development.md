---
title: Development
description: Contributing to HomeStage.
sidebar:
  order: 1
---

```sh
./setup.sh                                   # .venv: stock pyatv 0.18.0 plus the local patch
uv run --frozen pytest -q
(cd web && npm ci && npm run typecheck && npx vitest run && npm run build)
(cd web && npx playwright install chromium && npx playwright test)   # browser e2e against tests/e2e_server.py
```

**Why the pyatv patch.** Stock pyatv 0.18.0 can't drive a HomeView. Its PIN pairing omits the
`X-Apple-Client-Name` header the HomeView needs. Its URL playback lacks the AirPlay 2 play-queue
flow. It doesn't answer the receiver's `unhandledURL` requests. And it doesn't do the MediaRemote
registration the HomeView expects before playback. `patches/pyatv-0.18.0-local.patch` backports or
works around the open upstream pull requests, which are listed in
[THIRD_PARTY_NOTICES.md](https://github.com/blackpaw-studio/homestage/blob/main/THIRD_PARTY_NOTICES.md). The patch is applied to the installed package,
so uv must copy rather than hardlink (`UV_LINK_MODE=copy`, which `setup.sh` and the Dockerfile
set).

The card render baselines in `tests/fixtures/cards/` are pinned. After an intentional visual
change, regenerate them with `scripts/card-baselines.py`.
