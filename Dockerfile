# HomeStage: python -m director --config <path>
# Base images are pinned by digest; Dependabot bumps the tag and digest together.
FROM --platform=$BUILDPLATFORM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# A stage of its own, because Dependabot reads FROM lines, not COPY --from.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

COPY --from=uv /uv /usr/local/bin/uv

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg patch \
 && rm -rf /var/lib/apt/lists/*

# Copy (never hardlink) installs: the pyatv patch edits installed files.
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1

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

# The release version (0.2.0) or a short git sha, reported by /api/status.
ARG VERSION=dev
ENV HOMEVIEW_VERSION=$VERSION

RUN useradd --system --uid 10001 --no-create-home director \
 && mkdir -p /data /hls \
 && chown 10001:10001 /data /hls
# Named volumes mounted at /data and /hls inherit this ownership.
USER director

ENTRYPOINT ["/app/.venv/bin/python", "-m", "director"]
