# Install HomeStage: runbook for coding agents

You are installing HomeStage for a person who may not be technical. HomeStage plays cameras and info
cards on their Apple HomeView over AirPlay. Follow the steps in order. Done means `setup doctor` passes
and the person says they see the picture.

## Rules

1. **Never read the secrets file.** Do not open, print, `cat`, `grep`, copy or edit `.env`. Do not run
   anything that prints it or the container's environment: `docker compose config`, `docker inspect`,
   `env`, `printenv`. The person edits `.env` themselves. `setup ha check` tells you whether it worked.
2. **Never ask for the access token in the chat.** If they paste it anyway, tell them to delete that
   token in Home Assistant, create a new one, and put the new one in `.env`.
3. **Ask one question at a time** and wait for the answer. Detect what you can instead of asking.
4. **Relay `fix` verbatim** when a step fails. Then do what it says, or ask the person to.
5. **Ask before** installing software, using `sudo`, replacing an existing config (`--force`) or
   touching anything that was already there.
6. Do not invent flags or edit files the steps don't tell you to.

## 1. Choose the target

Ask: "Which computer should run HomeStage? It must stay on, on the same network as your HomeView."
(This computer, or another one you can reach over SSH.) Then check that computer:

```sh
uname -s -m
docker info --format '{{.OperatingSystem}} | {{.SecurityOptions}}'
docker compose version
grep -i microsoft /proc/version
ls /etc/synoinfo.conf /etc/config/qpkg.conf /etc/unraid-version
```

Decide, top to bottom. Missing files and a missing `/proc/version` are normal, and so is a failing
`docker info` on the macOS path.

| What you find | Do |
|---|---|
| Windows, or `microsoft` in `/proc/version` (WSL) | Stop |
| A NAS (one of the `ls` files exists, or TrueNAS) | Stop |
| `Darwin`, and they want to run it from source | **macOS path** |
| `Darwin` or Windows, and they insist on Docker (Docker Desktop) | Stop |
| `Linux`, and `docker info` says `Docker Desktop` | Stop |
| `Linux`, and `SecurityOptions` lists `rootless` | Stop |
| `Linux`, and `docker` is Podman | Stop |
| `Linux` on `x86_64` or `aarch64`, Docker Engine, Compose 2.24 or newer | **Linux path** |
| `Linux` without Docker or an older Compose | Ask to install or update Docker Engine, then check again |
| `docker info` says permission denied | Ask them to add their user to the `docker` group and log in again |
| Anything else | Stop |

Also stop if the computer can't reach the HomeView (a cloud server, a VPN-only link, a guest network).
A different subnet can work when the two are routed to each other: step 3 shows this.

**To stop:** say which of these applies, that this guide can't install there, and link the manual
docs: <https://blackpaw-studio.github.io/homestage/start-here/install/>. Change nothing.

Check for an earlier install (`~/homestage/config/director.yaml`). If there is one, tell the person
and ask before changing anything.

### Running commands

- **Linux, on this computer:** run each command from `~/homestage`.
- **Linux, over SSH:** prefix commands with `ssh <user@host>`, and quote the whole remote command in
  single quotes so `$PWD` and `$(id -u)` expand there:

  ```sh
  ssh user@host 'cd ~/homestage && docker compose ps'
  ```

- **macOS:** run each command from `~/homestage`. Over SSH, use `ssh user@host 'zsh -lc "cd ~/homestage && …"'`
  so Homebrew is on `PATH`; the person must also be logged in on that Mac's desktop.

### Reading a result

Every `setup` command with `--json` prints one JSON object on stdout:

```json
{"schema": 1, "step": "ha.check", "ok": false, "data": {},
 "error": {"code": "ha_auth_invalid", "message": "…", "fix": "…"}}
```

| Exit | Meaning | Do |
|---|---|---|
| 0 | OK (`data.changed: false` means it was already so) | Continue |
| 2 | The person or the config has to change something | Relay `error.fix`, resolve it, rerun the step |
| 3 | Something is unreachable (director, Home Assistant, receiver) | Relay `error.fix`, resolve it, rerun |
| 1 | A bug in HomeStage | Show `error.message` and stop |

A `fix` may name a command in short form, starting at `setup`. Run it in the full form for this
target. No JSON at all means Docker, SSH or the shell failed: read its error.

## 2. Get the files

**Linux** (only the compose file; do not clone the repository into this folder):

```sh
mkdir -p ~/homestage/config
cd ~/homestage
curl -fsSL https://raw.githubusercontent.com/blackpaw-studio/homestage/main/docker-compose.yml -o docker-compose.yml
```

**macOS** needs `git`, `uv`, `ffmpeg` and Node 22. Check what is there, then ask before installing the
rest (`brew install uv ffmpeg node@22`; `node@22` needs `$(brew --prefix node@22)/bin` on `PATH`). If
Homebrew itself is missing, the person installs it from <https://brew.sh>. Keep the checkout in
`~/homestage`: macOS blocks background programs from Desktop, Documents and Downloads.

Check that `node -v` runs and prints `v22`: an installed Homebrew `node@22` can be broken. If the web
build fails, stop and show the error; step 8 needs it.

```sh
git clone https://github.com/blackpaw-studio/homestage ~/homestage
cd ~/homestage
./setup.sh
(cd web && npm ci && npm run build)
```

## 3. Find this computer's address and the HomeView

First ask: "Is your HomeView switched on and on the same network as that computer?" In the Home app,
AirPlay access for speakers and TVs should allow everyone on the same network.

**Linux** (the first run downloads the image):

```sh
docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work ghcr.io/blackpaw-studio/homestage:0.3 setup interfaces --json
docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work ghcr.io/blackpaw-studio/homestage:0.3 setup receivers scan --json
```

Over SSH, for example:

```sh
ssh user@host 'cd ~/homestage && docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work ghcr.io/blackpaw-studio/homestage:0.3 setup interfaces --json'
```

**macOS:**

```sh
.venv/bin/python -m director setup interfaces --json
.venv/bin/python -m director setup receivers scan --json
```

`data.receivers` lists `id`, `name`, `model`, `ip` and `homeview`, HomeViews first. If there is more
than one HomeView, ask which by name. Note its `id` and `ip`. If none has `homeview: true` (even if
other receivers were found), ask for the HomeView's IP address (the Home app or their router shows it)
and run `setup receivers scan --ip <homeview-ip> --json` in the same full form. `multicast_blocked`
means this computer could not send the discovery request: relay its `fix`.

`data.interfaces` lists `ip`, `prefix` and `interface`. Choose `<bind-ip>`: **the address whose subnet
contains the HomeView's IP** (with prefix 24, the first three numbers match). Ignore Docker's own
addresses (`docker0`, `br-…`, `veth…`, usually `172.…`), other virtual bridges (such as `bridge100`
or `nomad`) and VPNs. If two qualify, prefer the wired one (on macOS,
`networksetup -listallhardwareports` shows which `en…` is Ethernet and which is Wi-Fi).

If none does, the computer is on a different subnet. If `setup receivers scan --ip <homeview-ip>` found the
HomeView, continue with this computer's main LAN address, and pass `--ip` when pairing. The test
picture in step 9 is the real check. If that scan found nothing, stop.

Suggest they reserve the chosen address in their router so it never changes.

## 4. Ask for the settings

One question at a time:

1. "Do you use Home Assistant? HomeStage can show its cameras, sensors and calendars. It's optional."
2. If yes: "What is its address?" Use the IP form, `<ha-url>` like `http://192.168.1.20:8123`
   (`homeassistant.local` often does not resolve inside Docker).
3. "Where are you? A city is enough." Turn it into `<lat>` and `<lon>` and have them confirm.
4. Confirm the time zone, `<tz>`, such as `Europe/London` (detect it: `timedatectl show -p Timezone --value`
   on Linux, `readlink /etc/localtime` on macOS).

## 5. Write the config

Without Home Assistant, leave out `--ha-url`.

**Linux:**

```sh
docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work ghcr.io/blackpaw-studio/homestage:0.3 setup init --target docker --bind-ip <bind-ip> --lat <lat> --lon <lon> --tz <tz> --ha-url <ha-url> --json
```

**macOS:**

```sh
.venv/bin/python -m director setup init --target macos --bind-ip <bind-ip> --lat <lat> --lon <lon> --tz <tz> --ha-url <ha-url> --json
```

This writes `config/director.yaml` and creates `.env`. Keep every secret in `.env`, never in
`director.yaml`. `config_exists` means a different config is already there: ask before adding
`--force` (it keeps a backup, and drops any hand edits from the new file).

## 6. The person adds the Home Assistant token

Skip this and step 7 without Home Assistant. Say, in your own words:

> In Home Assistant, click your name (bottom left), open **Security**, and under **Long-lived access
> tokens** choose **Create token**. Then, in your own terminal, open the file and paste the token
> right after `HOMEVIEW_HA_TOKEN=`, with no spaces or quotes. Save it. Don't send me the token.

Give them the command for their setup, to run **themselves**:

- this computer: `nano ~/homestage/.env`
- over SSH: `ssh -t user@host nano homestage/.env`

In `nano`, Ctrl-O then Enter saves and Ctrl-X exits. Wait until they say it is done.

## 7. Check Home Assistant

**Linux:**

```sh
docker run --rm --network host --user "$(id -u):$(id -g)" -v "$PWD:/work" -w /work ghcr.io/blackpaw-studio/homestage:0.3 setup ha check --json
```

**macOS:**

```sh
.venv/bin/python -m director setup ha check --json
```

Success gives `data.version` and `data.calendar_count`.

## 8. Start HomeStage

**Linux:**

```sh
docker compose up -d
docker compose ps
curl -fsS --retry 10 --retry-connrefused --retry-delay 1 http://<bind-ip>:8780/healthz
```

**macOS.** First tell the person: "macOS may ask to let Python find devices on your local network.
Click **Allow**, or HomeStage can't reach the HomeView." Then:

```sh
.venv/bin/python -m director setup service install --json
curl -fsS --retry 10 --retry-connrefused --retry-delay 1 http://<bind-ip>:8780/healthz
```

If there is no answer, read `docker compose logs --tail 50 director` (Linux) or
`~/Library/Logs/HomeStage/director.log` (macOS). That file does not exist if `service install` itself
failed: follow its `fix` instead. `no_gui_session` means the person must log in on the Mac's desktop.

HomeStage runs only while that Mac is awake and logged in. Ask them to turn on **System Settings >
Energy** (or **Battery > Options**) **> Prevent automatic sleeping**, and to stay logged in.

**After any later change to `director.yaml` or `.env`**, restart: `docker compose up -d --force-recreate`
(Linux), or `.venv/bin/python -m director setup service install --json` again (macOS).

## 9. Pair the HomeView

The PIN is good for **120 seconds**. Before you start, tell the person: "Go to your HomeView. It will
show a 4-digit number; type it to me straight away. Stop anything playing on it first." Wait until
they say they are ready, and ask them not to open the HomeStage web page yet.

Run `pair start`, ask for the number on the screen, then run `pair finish` at once. `finish` shows a
test card for about 15 seconds before it returns, so allow it a minute. Add `--ip <homeview-ip>` to
`pair start` if the scan in step 3 needed it.

**Linux:**

```sh
docker compose exec -T director /app/.venv/bin/python -m director setup pair start --receiver <receiver-id> --config /config/director.yaml --json
docker compose exec -T director /app/.venv/bin/python -m director setup pair finish --pin <pin> --config /config/director.yaml --json
```

Over SSH, for example:

```sh
ssh user@host 'cd ~/homestage && docker compose exec -T director /app/.venv/bin/python -m director setup pair start --receiver <receiver-id> --config /config/director.yaml --json'
```

**macOS:**

```sh
.venv/bin/python -m director setup pair start --receiver <receiver-id> --json
.venv/bin/python -m director setup pair finish --pin <pin> --json
```

After success, ask: "Did a test picture appear on the HomeView?" If not, check the firewall (see
Troubleshooting), then run `pair start` again. A wrong or late PIN also means `pair start` again.

## 10. Choose calendars

Skip without Home Assistant, or if `calendar_count` was 0.

**Linux:**

```sh
docker compose exec -T director /app/.venv/bin/python -m director setup calendars list --config /config/director.yaml --json
docker compose exec -T director /app/.venv/bin/python -m director setup calendars set <entity> <entity> --config /config/director.yaml --json
```

**macOS:**

```sh
.venv/bin/python -m director setup calendars list --json
.venv/bin/python -m director setup calendars set <entity> <entity> --json
```

Show the names from `data.calendars` and ask which to show. Pass their `entity_id`s, one or more;
`set` replaces the whole selection. If they want none, skip `set`.

## 11. The person adds a first card

A new install has nothing to play. Ask them to open `http://<bind-ip>:8780/#/gallery` (give the real
address) and add **one** of these, whichever suits them:

- **Today's agenda** (needs Home Assistant calendars)
- **Now Playing** (needs a Home Assistant media player, or an Apple TV paired in the web page)
- **Delivery** or **Progress** (needs Home Assistant sensors)
- **Doorbell** (needs a Home Assistant camera)

Or, with a camera stream address (HLS or RTSP), add it on the **Sources** page. **Rain**, **Weather
alerts**, **My team** and **Next up** are worth adding too, but give nothing to play on their own.

If they have none of the above, skip `--play` below. The test picture in step 9 showed the HomeView works.

## 12. Verify

Tell them to watch the HomeView: this plays for one minute. Allow the command two minutes.

**Linux:**

```sh
docker compose exec -T director /app/.venv/bin/python -m director setup doctor --play --config /config/director.yaml --json
```

**macOS:**

```sh
.venv/bin/python -m director setup doctor --play --json
```

`data.checks` lists `id`, `status` (`pass`, `fail`, `skip`), `message` and `fix`. Every check runs.
For each `fail`, relay its `fix` verbatim, resolve it, and run `doctor` again. `ha` is skipped without
Home Assistant. `stream` failing with `there is nothing to play yet` means step 11 is not done.

Then ask: "Do you see it on the HomeView?" You are done only when they say yes (or, with nothing to
play, when `doctor` exits 0). Tell them the web page is `http://<bind-ip>:8780/`. It has no password,
so it should not be exposed to the internet.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Director exits or restarts, log says the address is in use | Port 8780 or 8765 is taken. Find by what: `ss -ltnp` (Linux), `lsof -nP -iTCP -sTCP:LISTEN` (macOS). Ask whether to stop it, or change `api.port` / `hls.port` in `config/director.yaml` and restart. |
| Pairing works, no picture; `test_failed` | A firewall blocks the HomeView. Ask the person to allow incoming connections from the HomeView's IP (it fetches video on TCP 8765 and sends timing packets back over UDP). With ufw: `sudo ufw allow from <homeview-ip>`. |
| The web page doesn't open from another device | The firewall blocks TCP 8780 from their network. |
| `no_receivers`, `unreachable`, `not_found` | HomeView off, or on another subnet or a guest Wi-Fi. Discovery usually does not cross subnets: try `--ip`, or put both on the same network. Also check the firewall allows mDNS (UDP 5353). |
| macOS: `receiver_reachable` fails but the scan worked | **System Settings > Privacy & Security > Local Network**: turn on the Python entry, then run `setup service install` again. |
| `refused` | In the Home app, allow AirPlay for everyone on the same network. |
| `busy` | A pairing is open in the web page. Finish or cancel it there, or wait 10 minutes. |
| `forbidden_host` | Follow the `fix`: add the named host to `allowed_hosts` in `config/director.yaml`, then restart. |
| `ha_unreachable` | Check the address from step 4; use the IP, not a `.local` name. |
| `ha_token_missing`, `ha_auth_invalid` | The person redoes step 6, then restart if HomeStage is running. |
| `director_unreachable` | It isn't running: see step 8 and its log. |

More: <https://blackpaw-studio.github.io/homestage/>.
