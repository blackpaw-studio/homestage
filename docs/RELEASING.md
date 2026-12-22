# Releasing

1. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` and start a new
   empty `Unreleased` section. The heading must match the tag exactly, prereleases included
   (`## [0.2.0-alpha.1]`).
2. Set `version` in `pyproject.toml` (what a run from source reports) and run `uv lock`.
3. For a new minor line, update the image tag in `docker-compose.yml` once its image is published.
4. Merge to `main`, then tag that commit and push the tag:

   ```sh
   git tag -a vX.Y.Z -m vX.Y.Z
   git push origin vX.Y.Z
   ```

CI (`.github/workflows/build.yml`) then runs the tests, checks the CHANGELOG section, pushes
`ghcr.io/blackpaw-studio/homestage` for amd64 and arm64, and creates the GitHub Release from that
section.

| Tag pushed | Image tags |
| --- | --- |
| `v0.2.0` | `0.2.0`, `v0.2.0`, `0.2`, `latest` |
| `v0.2.0-alpha.1` | `0.2.0-alpha.1`, `v0.2.0-alpha.1` |

`latest` is the newest stable release: it moves only when the tag is the highest `vX.Y.Z` in the
repository. A patch on an older line moves its own `X.Y` and leaves `latest` alone. Pushes to
`main` publish `:<sha>` and `:main`.

Don't re-run an old release's build after a newer patch in the same line; it would move `X.Y` back.
