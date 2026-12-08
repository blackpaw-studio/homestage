# HomeStage: python -m director --config <path>
FROM --platform=$BUILDPLATFORM node:22-bookworm-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.10.0 /uv /usr/local/bin/uv

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg patch \
 && rm -rf /var/lib/apt/lists/*

# Copy (never hardlink) installs: the pyatv patch edits installed files.
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1 \
    AIRPLAY_MR_REGISTER=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY director/ director/
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist /app/web

COPY patches/ patches/
COPY scripts/apply-pyatv-patch.sh scripts/
RUN scripts/apply-pyatv-patch.sh "$(/app/.venv/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" \
 && /app/.venv/bin/python -c 'import pyatv.protocols.raop.protocols.mr_register, pyatv.protocols.raop.protocols.observer, director.runner' \
 && ffmpeg -hide_banner -version | head -1

ARG GIT_SHA=dev
ENV HOMEVIEW_VERSION=$GIT_SHA

RUN useradd --system --uid 10001 --no-create-home director \
 && mkdir -p /data /hls \
 && chown 10001:10001 /data /hls
# Named volumes mounted at /data and /hls inherit this ownership.
USER director

ENTRYPOINT ["/app/.venv/bin/python", "-m", "director"]
