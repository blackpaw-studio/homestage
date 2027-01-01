# Changelog

All notable changes to HomeStage are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). While it is 0.x, anything can change between releases.

## [Unreleased]

### Added

- A **Morning briefing** card: today's weather, the next three days, today's events, and when they matter air
  quality, UV, tonight's games and up to 3 Home Assistant items. Add it from the gallery. Weather and air quality
  come from Open-Meteo, which is sent your location's coordinates. The ids `briefing.forecast`,
  `briefing.air_quality` and `briefing.day` are now reserved. Older versions can't read saved settings that contain
  a briefing card, so back up the settings file before saving one if you might roll back.
- An **Event** card layout, starting with birthdays: an animated full-screen greeting with a name, an optional age
  and the song playing on an Apple TV or Home Assistant media player. Only weather alerts show in its header.
  Older versions can't read saved settings that contain an event card, so back up the settings file before
  saving one if you might roll back.
- A **New Year** event card: a countdown to local midnight, the last ten seconds one number at a time, then
  fireworks and the new year's number. It can follow a Home Assistant entity (on celebrates, off calms) and takes a
  playback delay, so the picture reaches midnight when the clock does. Older versions can't read saved settings that
  contain a New Year card, so back up the settings file before saving one if you might roll back.
- An event card can show **Fine print**: up to 40 short messages that take turns in small text at the bottom of
  the card. Older versions can't read saved settings that contain messages either.

### Changed

- Cards are closer to live: normally a few seconds behind, and a network hiccup can no longer leave one far behind
  for the rest of a show. Song changes and alerts show sooner. Cameras and streams are as before.
- A card with the agenda layout no longer shows the calendar activity in its header, which repeated what the
  card says. Other activities still show there.
- With several weather alerts active, the alert island takes turns through them, most severe first, sliding
  from one to the next every **Rotate the second every** seconds. The title shows the alert's place, such as
  "2/3", instead of " +N".

### Fixed

- Now Playing rules match when an Apple TV app starts playing but leaves an earlier pause in place.
- Sports scores and tonight's games now put the away team first and the home team last. They put the followed
  team first, which was the wrong order for a home game.
- The morning briefing now lists today's games in the morning. It read ESPN's undated scoreboard, which stays on
  last night's games until later in the day; it now asks for today by date.
- HomeStage no longer accepts a connection to an Apple TV that can never report anything, which showed it as
  connected and idle for hours while something was playing. That happened when a network scan returned only some of
  the Apple TV's services. The scan now collects them all, and a connection without what's needed is retried.
- A failed attempt to connect to an Apple TV no longer leaves connections to it open, adding more with each retry.
- An unexpected error in an Apple TV's connection now reconnects it instead of leaving it stuck as "connected".
- HomeStage now hears an Apple TV's updates and dropped connections as they happen. It was discarding both, so a
  dropped connection left Now Playing stuck on the last show, or stopped it from coming on for a new one.
- An Apple TV that was turned off no longer stays "playing" for hours, holding its rule on. After five minutes
  without an update from a playing Apple TV, HomeStage opens a second connection to check, and switches to it
  without interrupting a show that is still playing.
- A HomeView that pauses in the middle of a show no longer leaves the picture frozen. After 30 seconds paused,
  HomeStage sends play again, and if that doesn't work it starts a new session for the same show. This also
  resumes a show you paused yourself; use Stop to end it.
- Shows start more reliably. HomeStage now waits half a second between registering with the HomeView and setting
  up playback; without the wait, the HomeView often accepted the show and stayed paused. `AIRPLAY_MR_SETTLE_S`
  changes the wait. If you installed from source, run `./setup.sh` again to apply the updated pyatv patch.
- When the HomeView accepts a show but doesn't play it, HomeStage recovers in seconds. It sends play again after
  4 seconds (was 10), gives up on that session after 8 (was 20) and starts new ones after 3, 3, 10 and 30 seconds
  before following `retry.delays_s`. The quick retries count towards the number of retries, so with the default
  of 3 a show that never starts is given up after about a minute instead of several.

## [0.3.0] - 2026-12-22

### Added

- Agent-guided install: paste one prompt into a coding agent and it follows
  [`INSTALL_AGENT.md`](https://blackpaw-studio.github.io/homestage/INSTALL_AGENT.md).
- `director setup`, the steps it runs: `init`, `interfaces`, `ha check`, `receivers scan`, `pair`,
  `calendars`, `doctor` and, on macOS, `service` to run HomeStage as a LaunchAgent.
- `--env-file` reads secrets from a `KEY=value` file, for runs from source.
- Calendars without Home Assistant, in Settings › Calendars: ICS/webcal links (including Google's
  secret iCal address) and CalDAV accounts (iCloud, Fastmail and other servers, with an app
  password). Links and passwords are write-only in the web UI and API, and are stored in plain text
  in the `0600` settings file.

### Changed

- The agenda card and `agenda.today` rules no longer need Home Assistant to be configured or
  connected. The limit of 10 calendars now covers all kinds together.

### Upgrade notes

- Once a link or CalDAV account is saved, 0.2 can't read the settings file: it runs on the config
  file's values and refuses to save. Before downgrading, remove those calendars and save.

### Not yet tested on real accounts or hardware

- CalDAV calendars have been tested against simulated servers only, not live iCloud or Fastmail
  accounts. Please report any problems.
- Pairing with `director setup` has been tried on a real HomeView from Linux with Docker, but not from
  macOS.

## [0.2.0] - 2026-12-21

### Fixed

- A background task that fails (Home Assistant, Now Playing, weather, sports, agenda and the rest) is
  logged and restarted with backoff, where it used to stay stopped until the director restarted.
- The Home Assistant link keeps reconnecting after an unexpected error. The reconnect backoff now
  starts over only after a connection has stayed up for a minute.
- An HLS directory that can't be written when a session starts is a start failure that is retried.
- When the dashboard stops getting status, it says that what is on screen may be out of date and since
  when. Web errors are worded more plainly.
- A calendar that can't be loaded is named in Settings › Calendars (and in `calendar_errors` on
  `GET /api/status`) without hiding the others, and is fetched again after Home Assistant reconnects.
- A run from source starts without exporting any environment variable for MediaRemote
  registration: the director turns it on itself.
- `source_url` is optional. Without it, first start seeds no Camera source and no Golden hour rule
  (the Gallery offers them), and the example config no longer ships a placeholder URL.
- `--check-config` also fails, with the key, the path and the fix, when `state_path`'s directory or
  `hls.out_dir` can't be written, or when a `bind_ip` isn't an address of this host. Startup creates
  the state and HLS directories.
- The dashboard camera tile says why it is black: the "Couldn't grab a frame" message with a link to
  the source, or "No camera: add one" when there is none. A disabled Play now says "Set up your
  HomeView first".

### Changed

- `GET /api/settings` masks credentials in stream URLs (user info and secret query values) as `***`.
  Saving a masked URL unchanged keeps the stored one; an edited URL needs the password or token typed
  again. Credentials in URL path segments are not masked.
- Per-request HLS log lines are at DEBUG.
- Images are published from version tags: `X.Y.Z`, `vX.Y.Z` and `X.Y`, with `latest` on the newest
  stable release. Builds of `main` are tagged `main` and no longer move `latest`.
- `docker-compose.yml` pins the `0.1` release line, caps container logs at three 10 MB files and passes
  an optional `.env` file to the container.
- The web UI shows a release version as `vX.Y.Z`.
- Header islands move with a damped spring (a slight overshoot, and motion that carries through when a
  change interrupts it) in place of the fixed ease-out.
- Seamless switching is always on. `hls.seamless_switch` is deprecated and ignored: a config that
  still sets it loads (`true` logs a deprecation note, `false` logs a warning that it is ignored).
  The restart-per-switch path is removed, so the 60 s floor on the rotation interval is gone too:
  `info.rotate_interval_effective_s` now always equals the stored value, and
  `info.rotate_interval_clamped` is removed from `GET /api/settings`.
- `rotate_interval_min` is replaced by `rotate_interval_s`. Existing values are converted (minutes ×
  60) on load and the next save writes only seconds; PUT still accepts the old key alone, and
  rejects both keys together.

### Added

- Releases: pushing a `vX.Y.Z` tag publishes the images and a GitHub Release with that version's notes
  from this file (`docs/RELEASING.md`).
- Today's agenda from Home Assistant calendars: an **Up Next** card (a new **Agenda** card layout) that
  rotates in during a morning window while today still has events, set up from the gallery. Pick up to
  10 calendars in Settings › Calendars.
- **Next up** live activity: a chip beside the clock that counts down to the next timed event, from 5 to
  180 minutes ahead (30 by default).
- Sensor rules can **End after a time passes**: the rule ends a set number of minutes (0 to 1440) after
  the time in an entity or attribute, such as a delivery ETA. The gallery's Delivery rule sets it to 5
  minutes after arrival. Existing rules are unchanged.
- **Now Playing** live activity: artwork, title, artist or episode and a progress bar beside the clock
  while a player plays or is paused, with its accent taken from the cover art. Turn it on in the
  gallery's Now Playing topic.
- Stream sources can put the header (clock and live activities) at the top or the bottom of the video
  (`header_position`).
- A **Picking up** delivery phase between Preparing and On the way. `picking_up_order` maps to it by
  default. Saved cards keep their own `status_phases`, so an existing Delivery card stays on Preparing
  until you edit it.
- Camera pop-up: a rule trigger, `ha_event`, shows a source for 10 to 600 seconds (30 by default) when a
  Home Assistant `event.*` entity fires or a `binary_sensor.*` turns on, then returns to what was
  playing. The setup gallery adds *Doorbell* and *Someone at the camera* topics that use it.
- Setup gallery (`#/gallery`): ready-made cards and rules in a few taps, from the Dashboard, Activities
  or Rules page. Topics: My team, Rain, Weather alerts, Now Playing, Golden hour, Mornings.
- Built-in ESPN sports scores for the NBA, NFL, MLB, NHL and WNBA, with a "team game is live" rule
  trigger (`sports`) that plays a source only while the game is live.
- Weather rule trigger (`weather`): an NWS alert at or above a severity, rain now, or rain within 5 to
  60 minutes, with no Home Assistant needed.
- Built-in rain nowcast from Open-Meteo, or Pirate Weather with a key, as the virtual `weather.rain`
  entity. The home location is editable live in Settings.
- Compact activities: two live activities can show at once.
- Built-in NWS weather alerts live activity.
- `duration_min` on `POST /play-now`, so a Home Assistant push sets how long a source stays up.

- Rotation intervals down to 15 seconds. Settings → Rotation interval is now a preset picker (15 s
  to 60 min); the setting is stored as `rotate_interval_s`. The dashboard counts down in seconds under two
  minutes. `/api/settings` `info` gains `rotate_interval_effective_s`.
- Seamless switching: a change of source no longer ends the AirPlay session. The new source starts while
  the old one keeps playing and is spliced into the same live playlist with a hard cut, so the
  HomeView never shows its clock face between sources. A source that fails is covered by a dark
  "Reconnecting…" card while it is retried. When nothing should play, the session still ends.
- Rule rotation. A rule can be set to **Rotate with others**: when several rotating rules match at
  once, they take turns on the screen, one slot each (Settings → Rotation interval, 5 minutes by
  default; see Changed). Take-over rules, the default, still win wherever they sit in the list. Consecutive
  slots on the same source keep playing without a restart. The dashboard shows "Rotating · 2 of 3 ·
  next: …", and the Rules page marks rotating rules. A Stop, cast-over or receiver stop while rotating
  dismisses every rotating rule that matches. Existing rules and settings files are unchanged.
- A card's picture can be a Home Assistant `camera.*` entity as well as an `image.*` one. A camera's
  snapshot is refreshed every 5 seconds; it is kept for up to a minute if fetching fails, then
  dropped.
- A progress card with a picture or camera shows it full-bleed behind the card, under a scrim, with a
  "Snapshot" chip giving the time of the last camera snapshot. Without a picture the card is
  unchanged.
- A progress card's picture can be cropped to a square you choose, with the same crop editor a stream
  uses, over a snapshot of the card's image or camera entity. The bottom scrim is darker and starts
  lower, so the grey text stays readable over a bright picture.
- A stream source can play a Home Assistant `camera.*` entity instead of a URL. HomeStage pulls the
  camera's MJPEG stream from Home Assistant (the token never reaches ffmpeg) and re-encodes it at 5
  frames a second. A camera that can only be snapshotted delivers fewer frames.
- A stream can carry an overlay card: a progress card drawn as a frosted panel over the live video,
  with the clock, kept current from Home Assistant. The source editor has a URL / Camera entity
  choice and an "Overlay card" section.

### Fixed

- A team whose colours are all too dark gets the neutral colour, and the score card uses a
  sport-aware period label and a bare game clock.
- Settings saves are blocked while the settings file is unreadable, so a bad read can't overwrite it.
- RTSP camera judder (camera timestamps are kept) and an RTSP read timeout.
- The header island always paints its rest frame after a transition.
- Cards render off the event loop, so a slow card no longer stalls the stream.

## [0.1.0] - 2026-12-09

First public alpha.

### Added

- Plays HLS or RTSP camera streams on an Apple HomeView over AirPlay 2, copied as-is or re-encoded
  to a square crop for the 1088 × 1088 screen. The crop is set by dragging on a live snapshot.
- Info cards drawn from Home Assistant: up to 8 fields (entity states or attributes), an optional
  `image.*` picture and an optional map of anything with a location.
- A delivery card layout that follows an order through its phases (preparing, on the way, nearby,
  at the door), with the courier on a live map, an ETA countdown and the door PIN shown large.
- A progress card layout for a washer, an oven or a print job, with its end time, a bar and the
  time left.
- Now Playing cards from a paired Apple TV or from any Home Assistant `media_player`: artwork,
  title, series and episode, app icon and progress, with Live and Paused states.
- App icons looked up by bundle id in the iTunes Search API and cached on disk, with an App Store
  country setting and PNG or JPEG uploads to replace an icon. An app without one shows its name
  alone.
- Rules with four triggers: sun (sunrise, sunset, golden hour, with offsets), weekly schedule, Home
  Assistant state, and Now Playing (any app, or chosen apps). Rules run in priority order and can be
  limited to active hours. When none matches, HomeStage stops and the HomeView's own face returns.
- A web UI with a setup wizard that finds and pairs the HomeView, a dashboard with Play now and Skip
  today, editors for rules and sources, and a card preview that can replay a past activation from
  Home Assistant history.
- Map tiles from a provider you configure, with a write-only key.
- A Docker image for `linux/amd64` and `linux/arm64` and a compose file with host networking.
- `--check-config` to validate a config file and exit.
- A patched pyatv 0.18.0 (see `patches/`), because stock pyatv can't drive a HomeView.

### Known limitations

- The web UI and API have no authentication. Keep them on a trusted LAN.
- The pyatv patch is applied to the installed package, so installs from source go through
  `./setup.sh`.

[Unreleased]: https://github.com/blackpaw-studio/homestage/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/blackpaw-studio/homestage/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/blackpaw-studio/homestage/compare/v0.1.0-alpha...v0.2.0
[0.1.0]: https://github.com/blackpaw-studio/homestage/releases/tag/v0.1.0-alpha
