# Contributing to HomeStage

Issues and pull requests are welcome. HomeStage is a personal alpha project, so a short issue before
a large change saves everyone effort.

## Set up

The [Development page of the docs](https://blackpaw-studio.github.io/homestage/project/development/) has the commands. In short:

```sh
./setup.sh                                   # .venv with stock pyatv 0.18.0 plus the local patch
uv run --frozen pytest -q                    # Python tests
(cd web && npm ci && npm run typecheck && npm test && npm run build)
(cd web && npx playwright install chromium && npx playwright test)   # browser e2e
```

You need Python 3.12 with [uv](https://docs.astral.sh/uv/), `ffmpeg` and Node 22. Run `./setup.sh`
rather than `uv sync`: it applies the pyatv patch to the installed package, and tests that touch
pyatv depend on it. Without the patch, a few tests in `tests/test_patch.py` fail.

## Tests

- Write the failing test first for a behaviour change, and watch it fail before you fix it. A bug
  fix gets a test that reproduces the bug.
- Test behaviour through public interfaces. Don't assert exact values the OS, fonts or timing
  supply, and don't add real sleeps or network calls; inject a clock or a fake.
- **Card baselines** in `tests/fixtures/cards/` are pinned PNGs of the renderer's output. Don't
  edit them by hand. After an intentional visual change, regenerate them with
  `uv run --frozen python scripts/card-baselines.py --write` (`--only <prefix>` limits it), and
  look at every changed frame. A pull request that changes baselines should say which, and why.
  Frames depend on the Pillow version pinned in `uv.lock`.
- If you change a README screenshot, regenerate it with `scripts/readme-cards.py` or
  `npm run shots` in `web/` rather than editing the image.

## Synthetic data only

Everything checked in must be invented: names, addresses, coordinates, entity ids, restaurant and
app names, and IP addresses (use `192.168.x.x` or other private examples). Never commit tokens,
pairing credentials, a real `director.yaml`, or screenshots of your own home. Test fixtures should
use made-up businesses and places.

## Pull requests

- Branch from `main` and keep one change per pull request.
- Use a short conventional commit prefix (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- CI must pass: the Python tests, and the web typecheck, unit tests, build and browser smoke test.
- Explain what changed and why, and how you checked it. For a visual change, attach before and
  after images.
- Update the docs (`site/`) or `config/director.example.yaml` when you change behaviour or a config key,
  and add a line under **Unreleased** in [CHANGELOG.md](CHANGELOG.md).
- Report security problems privately, as [SECURITY.md](SECURITY.md) describes, not in a pull request.
