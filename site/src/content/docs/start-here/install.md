---
title: Install
description: Run HomeStage with Docker Compose, docker run or from source.
sidebar:
  order: 3
---

## Install with an agent

A coding agent with a shell, such as Claude Code, can do the install with you. Paste this to it:

```text
Install HomeStage for me by following https://blackpaw-studio.github.io/homestage/INSTALL_AGENT.md
```

It asks you a few questions, runs the steps with [`director setup`](/homestage/reference/setup-cli/),
and has you add the Home Assistant token yourself so it never sees it. It covers Linux with Docker
Engine, and macOS from source.

:::note
This needs `setup`, which ships from the next release, **0.3**.
:::

## Install by hand

```sh
git clone https://github.com/blackpaw-studio/homestage && cd homestage
cp config/director.example.yaml config/director.yaml
```

Edit `config/director.yaml`. Only two keys need your values:

```yaml
api:
  bind_ip: 192.0.2.10   # this host's LAN address; the web UI listens here
location: {lat: 37.7749, lon: -122.4194, tz: America/Los_Angeles}   # for sun times
```

To find the LAN address for `api.bind_ip`, run `hostname -I` on Linux (use the first one) or
`ipconfig getifaddr en0` on a Mac (`en0` is usually Wi-Fi; try `en1` for Ethernet). It must be a
private address, not `0.0.0.0`.

You don't need a camera to start: add one later from the [Gallery](/homestage/tutorials/05-gallery-cards/) or the Sources
page. To have first start seed a camera, set `source_url` (below).

To connect [Home Assistant](/homestage/reference/home-assistant/) (optional), set `ha.url` in the config
and put its long-lived access token in a `.env` file next to `docker-compose.yml`:

```sh
HOMEVIEW_HA_TOKEN=your-token
```

A variable named by `ha.token_env` or `map_tiles.key_env` goes in `.env` too.

Then start it:

```sh
docker compose up -d
```

Open `http://<api.bind_ip>:8780/`. With no receiver configured, the setup wizard opens:

1. **Find.** The wizard scans for HomeViews. Pick yours, or enter its IP.
2. **Pair.** The HomeView shows a 4-digit code. Type it into the wizard.
3. **Network.** Pick the address the HomeView should stream from. The one on the HomeView's subnet
   is preselected.
4. **Test.** HomeStage plays a test picture on the HomeView. Confirm you see it.
5. **Play something.** Open the Dashboard and press **Play now**, or open the
   [Gallery](/homestage/tutorials/05-gallery-cards/) (`#/gallery`) for ready-made cards and rules: Rain, Weather alerts,
   My team, Now Playing, Golden hour, Mornings, Doorbell and Someone at the camera.

If you set the optional `source_url` (an HLS or RTSP stream), first start turns it and `window` into
a **Camera** source and a **Golden hour** rule that plays from 45 minutes before sunset to 15
minutes after. Without it, nothing is seeded. Add more sources and rules in the web UI. To check the config before you start, run
`docker compose run --rm director --config /config/director.yaml --check-config`.

<details>
<summary>Running with <code>docker run</code>, or from source</summary>

```sh
docker run -d --name homestage --restart unless-stopped --network host \
  -v "$PWD/config/director.yaml:/config/director.yaml:ro" \
  -v director-data:/data -v director-hls:/hls \
  ghcr.io/blackpaw-studio/homestage:0.3 --config /config/director.yaml
```

Image tags: `0.3` is the newest 0.3.x release, `latest` the newest stable release, and `main` the newest
build of `main`.

For Home Assistant, `export HOMEVIEW_HA_TOKEN=your-token` first and add `-e HOMEVIEW_HA_TOKEN` before
the image name.

```sh
./setup.sh                                   # .venv with the patched pyatv (see [Development](/homestage/project/development/))
(cd web && npm ci && npm run build)
cp config/director.example.yaml config/director.yaml
```

In `config/director.yaml`, set `api.bind_ip` to this host's LAN address (`ipconfig getifaddr en0` on
a Mac, `hostname -I` on Linux), and use local paths instead of the Docker volumes: `state_path:
./data/state.json` and `hls.out_dir: ./hls`. Then check it and run:

```sh
export HOMEVIEW_HA_TOKEN=your-token         # only with Home Assistant (or the name in ha.token_env)
.venv/bin/python -m director --config config/director.yaml --check-config
.venv/bin/python -m director --config config/director.yaml --web-root web/dist
```

</details>

State, settings and pairing credentials persist in the `director-data` volume (`/data`). HLS
segments go to `director-hls` (`/hls`) and can be thrown away. The container runs as UID 10001,
so if you use a bind mount instead of a named volume, `chown 10001:10001` it first.
