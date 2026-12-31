# HomeStage

**An ambient director for Apple HomeView.** Rules you set decide what the HomeView shows over
AirPlay: a camera stream at sunset, a delivery tracker while dinner is on its way, what the Apple TV
is playing. When no rule matches, HomeStage stops, and the HomeView's own face comes back.

> [!WARNING]
> **Alpha software (0.x).** Expect breaking changes to settings and APIs between releases.
> It relies on a [patched pyatv](https://blackpaw-studio.github.io/homestage/project/development/), because stock pyatv can't drive a HomeView. It is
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
- **Throws a birthday card:** an animated full-screen "Happy Birthday" with a name, an optional age
  and the song playing on your speaker or Apple TV.
- **Shows Now Playing**, from a paired Apple TV or from a Home Assistant `media_player`, with
  artwork, title, series and episode, an app icon and progress.
- **Shows live activities beside the clock:** rain, National Weather Service alerts, live scores,
  Now Playing, your next calendar event, or a Home Assistant value such as an open garage door.
- **Reads your calendars** from ICS/webcal links (including Google's secret iCal address), CalDAV accounts (iCloud,
  Fastmail and others) or Home Assistant: a morning agenda card and a countdown to the next event (today's events only).
- **Follows your team** (NBA, NFL, MLB, NHL, WNBA), with scores from ESPN, and can play a camera while
  the game is on.
- **Knows the weather** without Home Assistant: rain nowcasts, and NWS alerts in the US.
- **Pops up a camera** when the doorbell rings or someone is seen.
- **Has a setup gallery** that adds ready-made cards, rules and activities in a few taps.
- **Runs on rules.** Rules can follow the sun, a weekly schedule, a Home Assistant state, what the
  Apple TV or a Home Assistant media player is playing, weather alerts and rain, a team's live game,
  or a Home Assistant event such as a doorbell press. They run in priority order, and the top rule that matches plays.
- **Comes with a web UI.** It has a setup wizard that pairs the HomeView, a dashboard with Play now
  and Skip today, editors for rules and sources, and a card preview that can replay a past
  activation from Home Assistant history.

**Tested device:** Apple HomeView `HomeAccessory17,1`, OS 27.2. Other AirPlay receivers are
untested, and the sender is tuned to the HomeView's behaviour.

![The delivery card in its four phases](docs/images/cards-delivery.png)

![Web UI dashboard: camera preview, next show, and the rules up next](docs/images/ui-dashboard.png)

More screenshots are in the [overview](https://blackpaw-studio.github.io/homestage/start-here/overview/). Every image is synthetic: the cards come from the real
renderer with invented data, and the UI shots come from the e2e test server's fake devices.

## Requirements

- An Apple HomeView on the same LAN as the machine that runs HomeStage.
- Docker on **Linux** (`linux/amd64` or `linux/arm64`), because the compose file uses
  `network_mode: host`. On macOS or Windows, run from source.

Details, and the optional extras, are in [Requirements](https://blackpaw-studio.github.io/homestage/start-here/requirements/).

## Quick start

Or let a coding agent install it. Paste:
`Install HomeStage for me by following https://blackpaw-studio.github.io/homestage/INSTALL_AGENT.md`

```sh
git clone https://github.com/blackpaw-studio/homestage && cd homestage
cp config/director.example.yaml config/director.yaml
# edit config/director.yaml: set api.bind_ip to this host's LAN address, and location
docker compose up -d
```

Open `http://<api.bind_ip>:8780/`. The setup wizard finds and pairs your HomeView. Docker run,
running from source and the first-run walkthrough are in the [install guide](https://blackpaw-studio.github.io/homestage/start-here/install/).

## Documentation

Full docs: **<https://blackpaw-studio.github.io/homestage/>**

- [Install](https://blackpaw-studio.github.io/homestage/start-here/install/) and [Tutorials](https://blackpaw-studio.github.io/homestage/tutorials/)
- [Configuration](https://blackpaw-studio.github.io/homestage/reference/configuration/), [Sources](https://blackpaw-studio.github.io/homestage/reference/sources/) and [Rules](https://blackpaw-studio.github.io/homestage/reference/rules/)
- [Environment variables](https://blackpaw-studio.github.io/homestage/reference/environment-variables/) and [Home Assistant](https://blackpaw-studio.github.io/homestage/reference/home-assistant/)
- [How it works](https://blackpaw-studio.github.io/homestage/concepts/how-it-works/) and [Security](https://blackpaw-studio.github.io/homestage/concepts/security/)
- [Development](https://blackpaw-studio.github.io/homestage/project/development/)

## Credits and licence

MIT. See [LICENSE](LICENSE).

- [pyatv](https://github.com/postlund/pyatv) (MIT), with a local patch under the same terms.
- [Inter](https://github.com/rsms/inter) (SIL OFL 1.1), bundled for card rendering.
- [DM Serif Display](https://github.com/googlefonts/dm-fonts) (SIL OFL 1.1), bundled for the event card.
- Map tiles come from the provider you configure. HomeStage ships no tile data.
- [Weather data by Open-Meteo.com](https://open-meteo.com/) (rain and the morning briefing), licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Pirate Weather, if you add a key, is
  [pirateweather.net](https://pirateweather.net/).
- Air quality data from the Copernicus Atmosphere Monitoring Service (CAMS) ENSEMBLE data provider,
  through Open-Meteo.

Full notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

Not affiliated with or endorsed by Apple. HomeView and Apple TV are trademarks of Apple Inc.
