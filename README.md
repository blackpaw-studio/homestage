# HomeStage

**An ambient director for Apple HomeView.** Rules you set decide what the HomeView shows over
AirPlay: a camera stream at sunset, a delivery tracker while dinner is on its way, what the Apple TV
is playing. When no rule matches, HomeStage stops, and the HomeView's own face comes back.

> [!WARNING]
> **Alpha software (0.x).** Expect breaking changes to settings and APIs between releases.
> It relies on a [patched pyatv](#development), because stock pyatv can't drive a HomeView. It is
> a personal project with no support guarantees. Issues and pull requests are welcome.

![Three HomeStage cards on a HomeView: a delivery ETA with the door PIN, Now Playing for music, and a laundry progress card with its end time](docs/images/hero.png)

## What it does

- **Plays camera streams.** It plays HLS or RTSP, or a Home Assistant `camera.*` entity, either
  copied as-is or re-encoded to a square crop of your choice for the HomeView's 1088 × 1088 screen.
  A stream can carry a frosted progress panel and the clock over the live video, for watching a
  print job or anything with an end time.
- **Draws info cards from Home Assistant.** An info card shows entity states and attributes, with
  an optional picture and an optional map of anything that has a location. The delivery layout was
  built for food-delivery orders. It follows the order through its phases, shows the courier on a
  live map, counts down the ETA and puts the door PIN up large. The progress layout tracks a
  washer, an oven or a print job with its end time and a bar, optionally over a camera snapshot.
- **Shows Now Playing**, from a paired Apple TV or from a Home Assistant `media_player`, with
  artwork, title, series and episode, an app icon and progress.
- **Runs on rules.** Rules can follow the sun, a weekly schedule, a Home Assistant state, what the
  Apple TV or a Home Assistant media player is playing, weather alerts and rain, a team's live game,
  or a Home Assistant event such as a doorbell press. They run in priority order, and the top rule that matches plays.
- **Comes with a web UI.** It has a setup wizard that pairs the HomeView, a dashboard with Play now
  and Skip today, editors for rules and sources, and a card preview that can replay a past
  activation from Home Assistant history.

**Tested device:** Apple HomeView `HomeAccessory17,1`, OS 27.2. Other AirPlay receivers are
untested, and the sender is tuned to the HomeView's behaviour.

## Screenshots

The delivery card moves through four phases: preparing, on the way, nearby and at the door. The
PIN shows up once the courier is close.

![The delivery card in its four phases](docs/images/cards-delivery.png)

![Now Playing for a TV episode with artwork, a progress card for a dishwasher with its end time, and Now Playing without artwork](docs/images/cards-more.png)

The dashboard shows the camera preview, the next show and the rules coming up:

![Web UI dashboard: camera preview, next show, and the rules up next](docs/images/ui-dashboard.png)

The setup gallery adds ready-made cards and rules in a few taps: pick a topic, answer the one or two things it asks, and Add. Open it from the Dashboard, Activities or Rules page, or at `#/gallery`. Here, a team's live score plus the camera while their game is on:

![Setup gallery topic page for My team, with the camera switch on](docs/images/ui-gallery.png)

<details>
<summary>More of the web UI: rules, a card source and the setup wizard</summary>

Rules run in priority order:

![Rules list in priority order](docs/images/ui-rules.png)

A card source previews the card exactly as the HomeView will show it, here a progress card for a washer:

![Card source editor with the progress layout and the rendered card preview](docs/images/ui-card-source.png)

The setup wizard finds and pairs the HomeView:

<img src="docs/images/ui-setup.png" width="480" alt="Setup wizard, step 1: find your HomeView">

</details>

Every image is synthetic: the cards come from the real renderer with invented data (the delivery
maps are public streets in downtown Portland, Oregon, and the "home" pin is a street corner), and
the UI shots come from the e2e test server's fake devices. `scripts/readme-cards.py` and
`npm run shots` in `web/` regenerate them.

## Requirements

- An Apple HomeView on the same LAN as the machine that runs HomeStage.
- Docker on **Linux**. The images are `linux/amd64` and `linux/arm64`. The compose file uses
  `network_mode: host`, because the HomeView fetches the stream from HomeStage's own LAN address,
  and host networking doesn't work the same on Docker Desktop. On macOS or Windows, run from
  source: Python 3.12 with [uv](https://docs.astral.sh/uv/), `ffmpeg`, and Node 22 to build the
  web UI (see below).
- Optional:
  - a camera stream URL (HLS or RTSP);
  - Home Assistant, for state rules and cards;
  - an Apple TV, or a Home Assistant `media_player`, for Now Playing;
  - a map-tile API key, for cards with a map.

## Quick start

```sh
git clone https://github.com/blackpaw-studio/homestage && cd homestage
cp config/director.example.yaml config/director.yaml
```

Edit `config/director.yaml`. Only two keys need your values:

```yaml
api:
  bind_ip: 192.168.1.10   # this host's LAN address; the web UI listens here
location: {lat: 37.7749, lon: -122.4194, tz: America/Los_Angeles}   # for sun times
```

To find the LAN address for `api.bind_ip`, run `hostname -I` on Linux (use the first one) or
`ipconfig getifaddr en0` on a Mac (`en0` is usually Wi-Fi; try `en1` for Ethernet). It must be a
private address, not `0.0.0.0`.

You don't need a camera to start: add one later from the [Gallery](#web-ui-gallery) or the Sources
page. To have first start seed a camera, set `source_url` (below).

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
   [Gallery](#web-ui-gallery) (`#/gallery`) for ready-made cards and rules: Rain, Weather alerts,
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
  ghcr.io/blackpaw-studio/homestage:latest --config /config/director.yaml
```

```sh
./setup.sh                                   # .venv with the patched pyatv (see Development)
(cd web && npm ci && npm run build)
cp config/director.example.yaml config/director.yaml
```

In `config/director.yaml`, set `api.bind_ip` to this host's LAN address (`ipconfig getifaddr en0` on
a Mac, `hostname -I` on Linux), and use local paths instead of the Docker volumes: `state_path:
./data/state.json` and `hls.out_dir: ./hls`. Then check it and run:

```sh
.venv/bin/python -m director --config config/director.yaml --check-config
.venv/bin/python -m director --config config/director.yaml --web-root web/dist
```

</details>

State, settings and pairing credentials persist in the `director-data` volume (`/data`). HLS
segments go to `director-hls` (`/hls`) and can be thrown away. The container runs as UID 10001,
so if you use a bind mount instead of a named volume, `chown 10001:10001` it first.

## Configuration

`config/director.yaml` holds what HomeStage needs to start, and every key is documented in
[`config/director.example.yaml`](config/director.example.yaml). Everyday settings live in the web
UI: sources, rules, crop, retries and map tiles. The UI saves them to `settings.json` next to
`state_path`, and they override the file's values.

### Sources

A source is what plays. There are three kinds:

| Kind | What it shows |
| --- | --- |
| Stream | An HLS or RTSP URL, or a Home Assistant `camera.*` entity. A URL without a crop is copied as-is. With a square crop, it is re-encoded for the 1088 × 1088 screen, and you can drag the crop on a live snapshot. A camera entity is pulled through Home Assistant's MJPEG camera stream (the token stays in HomeStage, never in ffmpeg) and always re-encoded, centre-cropped to a full-height square unless you set a crop on its snapshot. It plays at a constant 5 frames a second; a camera that Home Assistant can only snapshot (some 3D printers' chamber cameras, for one) delivers fewer, so its video moves in steps. Any stream can also take an **overlay card**: a progress card drawn as a frosted panel at the bottom of the video, with the clock at the top, kept current from Home Assistant. Without an end time, the panel keeps its title, details and bar. |
| Card | Drawn by HomeStage from Home Assistant: up to 8 fields (an entity's state or an attribute), one of them highlighted, an optional `image.*` or `camera.*` picture and an optional map. **Info** lays the fields out largest-first. **Delivery** maps order-status values to phases and gives fields the roles of status, ETA, origin and PIN. **Progress** (a washer, an oven, a print job) gives fields the roles of end (a time, or minutes left), start, percent and up to three details, and draws the end time, a bar and the time left; label the end field "Done". A progress card can also take an `image.*` or `camera.*` entity as its backdrop, centre-cropped under a scrim, or cropped to a square you choose in the card editor (the same crop editor a stream uses, over a snapshot of that entity). A camera's snapshot is fetched from Home Assistant every 5 seconds, a "Snapshot 7:29 PM" chip shows when the last one was taken, and if the camera stays unreachable for a minute the card goes back to the plain layout. |
| Now Playing | What a paired Apple TV, or a Home Assistant `media_player`, is playing. See [Now Playing](#now-playing). |

### Rules

A rule plays one source while its trigger matches. There are seven triggers:

| Trigger | Matches |
| --- | --- |
| Sun | Around sunrise, sunset or either golden hour, with start and end offsets. |
| Schedule | Chosen weekdays, between two times. |
| Home Assistant state | While an entity equals a value, or is above or below a number. It keeps playing for a set number of minutes after it stops matching (5 by default), with an optional cap. |
| Now Playing | While an Apple TV or a Home Assistant media player plays, in any app or in the apps you pick. |
| Weather | While an NWS alert at or above a severity (moderate, severe or extreme) is active, while it is raining, or while rain is due within 5 to 60 minutes. See [Weather alerts and rain](#weather-alerts-and-rain). |
| Sports | While a team you pick is playing a live game. See [Sports scores](#sports-scores). |
| Camera / event pop-up | When a Home Assistant `event.*` entity fires or a `binary_sensor.*` turns on, for 10 to 600 seconds (30 by default). See [Camera pop-up](#camera-pop-up). |

Any rule can also be limited to active hours. The top rule that matches plays, and when it ends,
the next rule that still matches takes over. If someone stops the show on the HomeView, or another
AirPlay sender takes over, HomeStage leaves that activation alone until it would have ended. For
a state or Now Playing rule, that is midnight at the latest. A dropped connection is retried,
as `retry` (or Settings) sets.

**Take over or rotate.** A rule's mode decides what happens when several rules match at once.

- **Take-over** (the default) is the behaviour above: the top matching rule owns the screen. Take-over
  rules always win, wherever they sit in the list.
- **Rotate** rules share the screen. When two or more rotating rules match and no take-over rule does,
  each plays for one slot, in list order, then the next takes its turn, wrapping round. The slot
  length is **Settings → Rotation interval** (15 seconds to 60 minutes, 5 minutes by default). A lone rotating rule
  plays like any other rule.

Rotation details:

- A rule that stops matching, hits its cap or is dismissed hands over at once, and the next rule gets a
  fresh slot. A rule that starts matching mid-slot waits its turn.
- When a take-over rule, Play now or a skip ends, rotation carries on with the rule after the one last
  shown, so rules lower in the list don't starve. A restart of HomeStage begins again from the top.
- If someone stops the show (on the HomeView or with Stop on the dashboard), another AirPlay sender
  takes over, or the receiver is busy, every rotating rule that matches at that moment is dismissed,
  so rotation doesn't take the screen back. A rule whose retries run out is the exception: only that
  rule is dismissed, and rotation moves on.
- Consecutive slots on the same source keep playing; a different source is cut in, inside the same session.
- Rotation never changes a rule's own timing. Its hold and cap keep running from when it matched, even
  while it waits its turn, so a rule can expire off screen.

### Now Playing

A Now Playing source draws what a player is playing, and a Now Playing rule plays while it plays.
Each source and rule picks one player, either **Apple TV** or **Home Assistant media player**.

- **Apple TV.** Add it under Settings → Apple TVs, which pairs it with two on-screen codes.
- **Home Assistant media player.** Pick any `media_player.*` entity, for a Sonos, a Plex client or
  anything else Home Assistant already knows. It needs `ha.url` and a token (see
  [Home Assistant](#home-assistant)), and HomeStage follows the entity over Home Assistant's
  websocket, so there is no polling. Artwork is fetched through Home Assistant's own media-player
  proxy, and a player that is unavailable, or Home Assistant being down, draws nothing and matches
  no rule.

The card shows the artwork, the title, and a progress bar with times when the player reports a
duration (without one, it says Live or Paused). For
a TV episode the series is the headline, with the season and episode (`S2 · E5`) and the episode
title below it. Portrait posters fill the whole card (cropped toward the top), and landscape stills from the top. With
no artwork, the card glows in the colour of the app's icon. The clock at the top is 84 px, shared
with the delivery and progress cards.

**App icons.** Each card shows the app that is playing. HomeStage looks the icon up by bundle id
in the iTunes Search API, and caches it on disk. A bundle id without an icon shows the app's name alone, with
no tile, over a neutral glow.

- **Settings → Icon lookup** sets the App Store country (two letters, `us` by default) that apps
  are looked up in.
- **Settings → App icons** lists the apps your players have reported. Upload a PNG or JPEG
  (64 to 2048 px, up to 1 MiB) to replace an icon, or remove the upload to go back to the lookup.
  A Home Assistant player that doesn't report a bundle id (`app_id`) is listed under its own name
  and takes an upload. It is never looked up.

### Weather alerts and rain

Neither needs Home Assistant. A fresh install seeds a **Weather alerts** activity and a **Rain**
activity (see [Built-in rain](#built-in-rain)), and a **Weather** rule trigger can play a source when
one applies:

- **Alert.** An active US National Weather Service alert at or above the severity you pick
  (default severe). NWS alerts cover the United States only.
- **Raining** or **Rain within N minutes** (5 to 60, default 30), from the rain nowcast.

Both use your home location (Settings, or `location` in the config). The gallery's *Rain* and
*Weather alerts* topics add the activity and a rule in one step.

### Sports scores

A built-in score activity follows a team with no Home Assistant, using ESPN's public scoreboard.
Teams come from the NBA, NFL, MLB, NHL and WNBA, and are identified as
`sports.<league>_<ESPN team id>`, such as `sports.nba_18`. The card shows the live score beside the
clock while the team plays, then the final. A **Sports** rule trigger plays a source (the camera, say)
only while that team's game is live, and ends the moment it stops. The gallery's *My team* topic sets
up both: pick a team, and optionally the camera while their game is on.

### Camera pop-up

An **event** trigger shows a source for a short time when something happens, then goes back to
whatever was playing. It watches a Home Assistant `event.*` entity (optionally only for chosen
`event_type` values, such as `person`) or a `binary_sensor.*` turning on. It needs Home Assistant.
The gallery has two ready-made versions, which add a camera source and the rule:

- **Doorbell.** Pick the camera and the doorbell entity.
- **Someone at the camera.** Pick the camera and its person-detection `event.*` entity.

### Web UI gallery

The gallery adds ready-made cards and rules in a few taps. Open it from the Dashboard, Activities
or Rules page, or at `#/gallery`.

### Home Assistant

Home Assistant is optional. Set `ha.url` and put a long-lived access token in `HOMEVIEW_HA_TOKEN`
(or in the variable that `ha.token_env` names):

```yaml
ha:
  url: http://192.168.1.20:8123   # your Home Assistant
```

This turns on state rules, cards, card replay, camera streams and Now Playing from a media player.
Without it, state rules never match, camera streams can't start and Home Assistant media players
draw nothing.

### Map tiles

Cards with a map fetch XYZ raster tiles from a provider you choose, under that provider's terms.
The default is CARTO Dark Matter in its keyed form, so you supply a key. Set it under Settings in
the web UI or in `map_tiles` in the config. The key is write-only: it never appears in API
responses or logs. Without a usable key, map cards draw without the map.

A [Mapbox](https://docs.mapbox.com/api/maps/static-tiles/) token is a good fit. Put it in
`HOMEVIEW_TILE_KEY`, then add:

```yaml
map_tiles:
  url_template: https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/256/{z}/{x}/{y}@2x?access_token={key}
  attribution: "© Mapbox © OpenStreetMap"
  key_env: HOMEVIEW_TILE_KEY
```

### Built-in rain

A rain activity can read the built-in weather source, so it needs no Home Assistant entity. Choose
**Built-in weather** when you add a rain activity (a fresh install gets one called Rain). The
director then serves a virtual entity, `weather.rain`, for your home location. It polls only while an
enabled activity reads it.

- **Open-Meteo** is the default. It needs no key and gives 15-minute steps, so the header reads
  "Rain around 2:45", never a countdown. It is polled every 10 minutes.
- **Pirate Weather** gives minute-by-minute rain. Paste a key under Settings › Weather and it is used
  automatically, polled every 5 minutes. The key is checked once when you save and is never shown
  again or returned by the API. If Pirate Weather fails, that poll falls back to Open-Meteo.

The id `weather.rain` is reserved for this source: a Home Assistant entity with that exact id would
be shadowed (other `weather.*` entities work as usual).

### Environment

| Variable | Purpose |
| --- | --- |
| `HOMEVIEW_HA_TOKEN` | Home Assistant long-lived access token. |
| `HOMEVIEW_TILE_KEY` | Map tile API key. |
| `HOMEVIEW_CREDS_FILE` / `HOMEVIEW_CREDS` | Pairing credentials, only when `device` is set in the config (see below). |

Compose passes these through from your shell or a `.env` file.

### Seamless switching

One AirPlay session stays open for as long as something should play. A new source (a rotation slot,
a take-over, Play now) starts in the background while the current one keeps playing, then cuts in at
a segment boundary: a hard cut, with no clock face between sources. If a source fails, a dark
"Reconnecting…" card naming it fills in while that source is retried. When nothing should play, the
session ends. During a switch two ffmpeg processes run for a few seconds. This is always on: the
`hls.seamless_switch` setting from earlier releases is deprecated and ignored (a config that still
sets it loads; `false` logs a warning).

**Rotation interval.** Settings → Rotation interval picks how long each rotating rule holds the
screen: 15 s, 30 s, 1, 2, 5, 10, 15, 30 or 60 min (5 min by default). The setting is stored in
seconds (`rotate_interval_s`, 15 to 3600); a stored value that matches no preset shows as "Custom".
`GET /api/settings` reports it in `info.rotate_interval_effective_s`, which equals the stored value.
The old `rotate_interval_min` is still accepted on PUT and converted (sending both keys is rejected).

### Managing the receiver from the config file

The wizard is the easy path, and the one to use. Pairing by hand with `device` and
`HOMEVIEW_CREDS_FILE` needs a source checkout (`./setup.sh`), because it uses the patched
`atvremote` from the `.venv`. To pin the receiver in the config instead, set `device` and
`hls.bind_ip`, and pair by hand with the patched `atvremote`. Stock pyatv omits a header that the
HomeView needs before it shows a code.

```sh
AIRPLAY_CLIENT_NAME="HomeStage" .venv/bin/atvremote --scan-hosts <homeview-ip> --protocol airplay pair
```

Store the printed credentials as a secret, and expose them as `HOMEVIEW_CREDS_FILE` or
`HOMEVIEW_CREDS`. Use the same name for `device.client_name`. A HomeView on another subnet ignores
mDNS, so in that case set `device.airplay_service`; see
[`docs/homeview-airplay-service.yaml`](docs/homeview-airplay-service.yaml) for the shape.

### Play now from Home Assistant

`POST /play-now` puts a source on the TV for a set time, above every rule. `duration_min` is a whole
number of minutes from 1 to 720 and defaults to 60. When it ends, the rules take over again. A push
for the source that is already playing only ever extends it, so a motion sensor that fires repeatedly
keeps it on screen. A push for another source replaces the current one.

```yaml
# configuration.yaml
rest_command:
  homestage_play_now:
    url: http://192.168.1.10:8780/play-now
    method: post
    content_type: application/json
    payload: '{"source_id": "{{ source_id }}", "duration_min": {{ duration_min | int(60) }}}'
```

```yaml
# automation
- alias: Doorbell on the TV
  triggers:
    - trigger: state
      entity_id: binary_sensor.doorbell
      to: "on"
  actions:
    - action: rest_command.homestage_play_now
      data:
        source_id: camera
        duration_min: 2
```

To check it from a shell first (use your `api.bind_ip` and the id of one of your sources; with no
body it plays the default source for the default length):

```sh
curl -X POST http://192.168.1.10:8780/play-now \
  -H 'Content-Type: application/json' \
  -d '{"source_id": "camera", "duration_min": 2}'
# {"ok": true, "status": {...}}
```

Errors come back as `{"error": "<code>"}`: `unknown_source` (404), `no_source` and
`receiver_not_ready` (409), `bad_body` or `bad_json` (400). A request whose Host isn't allowed gets
`403 {"error": "forbidden_host"}`, for example when you call it by a hostname or address that
isn't in the list.

The URL's `host:port` must be in `allowed_hosts`, or the request is refused. By default that list already
includes `api.bind_ip:port`, plus `localhost` and `127.0.0.1` on the same port.

## How it works

```mermaid
flowchart LR
  HA[Home Assistant] -->|states, history| R
  ATV[Apple TV] -->|now playing| R
  Sun[sun, schedule] --> R
  R[Runner: rules → source] --> F[ffmpeg → HLS]
  Cam[camera HLS / RTSP] --> F
  HA -->|camera MJPEG| F
  Cards[card renderer] -->|frames| F
  F --> H[HLS server on hls.bind_ip]
  R -->|AirPlay play URL| HV[HomeView]
  H -->|fetches playlist| HV
```

One Python process (aiohttp) does the work. The runner works out which rule should play from the
sun, the schedule, Home Assistant and the Apple TV. It then starts or stops a session to match,
using a small state machine that owns retries and dismissals. For a stream, ffmpeg remuxes or
re-encodes the source into fMP4 HLS. A card or Now Playing source is rendered with Pillow and fed
to ffmpeg as frames. A camera entity's MJPEG is read from Home Assistant by HomeStage and piped to
ffmpeg; a stream's overlay panel is rendered like a card and composited by ffmpeg over a blurred
patch of the video. HomeStage serves the HLS on its LAN address and tells the HomeView to play it
over AirPlay 2, through a patched pyatv. The same process serves the API and the Preact web UI.

## Security

- The web UI and API have **no authentication**. Keep them on a trusted LAN. `api.bind_ip` and
  `hls.bind_ip` must be private or loopback addresses, and wildcards such as `0.0.0.0` are refused.
  Never expose the port to the internet.
- The API answers only to the Host headers in `allowed_hosts`, as a guard against DNS rebinding.
  The default is the API address and localhost. Add your reverse-proxy name if you use one.
- Pairing credentials control the HomeView. They stay in the data volume. Treat them as secrets,
  and never commit them.
- The map key and the Home Assistant token come from the environment, or from Settings for the map
  key. They are never returned by the API.
- Outbound requests: the map provider you configure, Home Assistant, and, for app icons,
  `itunes.apple.com` (the bundle id of an app that is playing, plus the App Store country) and its
  image host `mzstatic.com`. Uploaded icons never leave the machine.

## Development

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
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The patch is applied to the installed package,
so uv must copy rather than hardlink (`UV_LINK_MODE=copy`, which `setup.sh` and the Dockerfile
set).

The card render baselines in `tests/fixtures/cards/` are pinned. After an intentional visual
change, regenerate them with `scripts/card-baselines.py`.

## Credits and licence

MIT. See [LICENSE](LICENSE).

- [pyatv](https://github.com/postlund/pyatv) (MIT), with a local patch under the same terms.
- [Inter](https://github.com/rsms/inter) (SIL OFL 1.1), bundled for card rendering.
- Map tiles come from the provider you configure. HomeStage ships no tile data.
- Rain data by [Open-Meteo.com](https://open-meteo.com/), licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Pirate Weather, if you add a key, is
  [pirateweather.net](https://pirateweather.net/).

Full notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

Not affiliated with or endorsed by Apple. HomeView and Apple TV are trademarks of Apple Inc.
