# HomeStage

An ambient director for Apple HomeView. HomeStage plays a camera stream (HLS or RTSP) on an Apple
HomeView display on a schedule, for example from before sunset until just after, then stops so the
HomeView's own face comes back. A small web UI shows what it is doing and edits everyday settings.
Optional cards (a delivery tracker with a live map, Home Assistant entities, Apple TV Now Playing)
are rendered full-screen in place of a stream.

> HomeStage is an independent project. It is not affiliated with, endorsed by, or sponsored by
> Apple Inc. "Apple", "HomeView" and "Apple TV" are trademarks of Apple Inc., used here only to
> say which device HomeStage works with.

**Tested device:** Apple HomeView `HomeAccessory17,1`, OS 27.2. Other AirPlay receivers are
untested and the sender is tuned to the HomeView's behavior.

## Requirements

- An Apple HomeView on the same LAN as the machine that runs HomeStage.
- Docker (images are `linux/amd64` and `linux/arm64`), **or** Python 3.12 with
  [uv](https://docs.astral.sh/uv/) and `ffmpeg`, plus Node 22 to build the web UI.
- A camera stream URL (HLS or RTSP).
- Optional: Home Assistant (for rules triggered by entities, and entity cards).
- Optional: a map-tile API key for cards with a map (see Map tiles; Mapbox works).

## Run with Docker Compose

```sh
git clone https://github.com/blackpaw-studio/homestage && cd homestage
cp config/director.example.yaml config/director.yaml   # edit: hls.bind_ip, api.bind_ip, source_url, location
docker compose up -d
```

Then open `http://<api.bind_ip>:<api.port>/` (default port 8780) and pair (see Pairing).

`docker-compose.yml` uses host networking: the HomeView fetches the HLS stream from HomeStage's own
LAN address (`hls.bind_ip`). State and settings persist in the `director-data` volume (`/data`);
HLS segments go to `director-hls` (`/hls`). The container runs as UID 10001, so a bind mount in
place of a named volume needs `chown 10001:10001 <dir>` first.

## Run with `docker run`

```sh
docker run -d --name homestage --restart unless-stopped --network host \
  -v "$PWD/config/director.yaml:/config/director.yaml:ro" \
  -v director-data:/data -v director-hls:/hls \
  ghcr.io/blackpaw-studio/homestage:latest --config /config/director.yaml
```

## Run from source

```sh
./setup.sh                          # builds .venv with the patched pyatv (see Third-party notices)
(cd web && npm ci && npm run build)
.venv/bin/python -m director --config config/director.yaml --web-root web/dist
```

`--check-config` validates a config file and exits.

## Config

A minimal `config/director.yaml` (every key is documented in `config/director.example.yaml`):

```yaml
hls:
  bind_ip: 192.168.1.10        # this host's LAN address, where the HomeView fetches the playlist
  port: 8765
  out_dir: /hls
api:
  bind_ip: 192.168.1.10        # unauthenticated: LAN or loopback only
  port: 8780
source_url: https://example.com/camera/index.m3u8   # your HLS or RTSP source
location: {lat: 37.7749, lon: -122.4194, tz: America/Los_Angeles}   # for sunset
window: {before_min: 45, after_min: 15}              # minutes around sunset
retry: {count: 3, delays_s: [15, 60, 180]}
state_path: /data/state.json
```

`device` is left out so the setup wizard can pair the HomeView. Settings saved in the web UI
(sources, rules, crop, window, retries) overlay these values and live next to `state_path`.

- `device.client_name` (default `HomeStage`): the name the HomeView shows for the pairing. If you
  paired under another name, set it to that name.
- `allowed_hosts`: Host headers the API answers to (DNS-rebinding guard). The default is the API
  address and localhost; add a reverse-proxy name if you use one.
- Environment: `HOMEVIEW_CREDS_FILE` or `HOMEVIEW_CREDS` (pairing credentials, only when the
  receiver is managed from the config file), `HOMEVIEW_HA_TOKEN` (Home Assistant), `HOMEVIEW_TILE_KEY`
  (map tiles).

## Pairing

With no `device` in the config, the web UI opens a setup wizard:

1. Open the web UI. The wizard scans the network for HomeViews; pick yours (or enter its IP).
2. The HomeView shows a 4-digit code. Look for the code on your HomeView and type it into the wizard.
3. Pick the streaming address: the host address on the same network as the HomeView.
4. HomeStage plays a test picture on the HomeView. Confirm you see it, and you are done.

The pairing credentials are stored in the data volume and never leave the machine. A HomeView on
another subnet ignores mDNS; the wizard's IP entry covers that, or set `device.airplay_service`
(see `docs/homeview-airplay-service.yaml` for the shape).

To manage the receiver from the config file instead, pair by hand with pyatv's `atvremote` from the
patched `.venv` (stock pyatv omits a header the HomeView needs):

```sh
AIRPLAY_CLIENT_NAME="HomeStage" .venv/bin/atvremote --scan-hosts <homeview-ip> --protocol airplay pair
```

Store the printed credentials as a secret and expose them as `HOMEVIEW_CREDS_FILE` or
`HOMEVIEW_CREDS`, and set `device` and `hls.bind_ip` in the config. Never commit credentials. Use the
same `AIRPLAY_CLIENT_NAME` as `device.client_name`.

## Home Assistant

Optional. Set `ha.url` and provide a long-lived access token in `HOMEVIEW_HA_TOKEN` (or the env var
named by `ha.token_env`). It enables `ha_state` rules and entity cards. Without it those rules
never match.

## Map tiles

Cards with a map fetch XYZ raster tiles from a provider you choose; tiles are governed by that
provider's terms. The default is CARTO Dark Matter in its keyed form, so supply a key. Set
`map_tiles` in the config or use Settings in the web UI (`url_template` with `{z}`, `{x}`, `{y}` and
optional `{key}`, plus `attribution` and `key_env`). The key is write-only: it never appears in
API responses or logs. For example, with a [Mapbox](https://docs.mapbox.com/api/maps/static-tiles/)
token in `HOMEVIEW_TILE_KEY`:

```yaml
map_tiles:
  url_template: https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/256/{z}/{x}/{y}@2x?access_token={key}
  attribution: "© Mapbox © OpenStreetMap"
  key_env: HOMEVIEW_TILE_KEY
```

Without a usable key, map cards draw without a map.

## Security

The web UI and API have no authentication. Keep them on a trusted LAN or loopback: bind to a
LAN address, never expose the port to the internet. Pairing credentials grant control of the
HomeView; treat them as secrets.

## Development

```sh
./setup.sh                                   # patched venv
uv run --frozen pytest -q
cd web && npm ci && npm run typecheck && npx vitest run && npm run build
```

Browser tests: `cd web && npx playwright install chromium && npx playwright test`.

## License

MIT, see `LICENSE` and `THIRD_PARTY_NOTICES.md`.
