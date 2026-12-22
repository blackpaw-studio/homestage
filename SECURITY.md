# Security policy

## Supported versions

HomeStage is alpha software. Only the latest 0.x release gets fixes. Upgrade to it before
reporting a problem you found in an older one.

## Reporting a vulnerability

Please report it privately, not in a public issue or pull request.

Use GitHub's [private vulnerability reporting](https://github.com/blackpaw-studio/homestage/security/advisories/new):
open the repository's **Security** tab and choose **Report a vulnerability**. If the button is
missing, open a plain issue that asks for a private channel and leave out the details.

Include what you found, the version (Settings shows it, and so does `/api/status`), how to
reproduce it, and what an attacker gains. This is a personal project, so there is no response-time
guarantee, but reports are read and a fix is made as soon as one can be.

## What counts

HomeStage has no authentication by design. The web UI and API belong on a trusted LAN, and the
config refuses wildcard and public bind addresses (see the [Security page](https://blackpaw-studio.github.io/homestage/concepts/security/)
of the docs). A report that only says "the API has no login" is a known limit, not a vulnerability.
These are in scope:

- **The Home Assistant token.** Anything that leaks it (`HOMEVIEW_HA_TOKEN`, or the variable
  `ha.token_env` names) through an API response, a log line or an error message.
- **AirPlay pairing credentials.** Anything that exposes or lets a third party read the HomeView or
  Apple TV credentials stored in the data volume, or in `HOMEVIEW_CREDS` / `HOMEVIEW_CREDS_FILE`.
- **Uploads.** The app-icon upload (PNG or JPEG, 64 to 2048 px, up to 1 MiB) and any other file or
  request body the API accepts: path traversal, oversized or malformed input that crashes or
  exhausts the process, or content that is served back unsafely.
- **The bind and host guards.** A way around `api.bind_ip` / `hls.bind_ip` validation or the
  `allowed_hosts` check (DNS rebinding).
- **The map key.** Anything that returns the write-only tile key.
- **Calendar links and passwords.** Anything that returns them through the API or puts them in a log
  or error message, sends a password to a host it wasn't saved for, or gets a fetch past the address
  rules below.

## Calendar secrets and outbound requests

Calendar links (which grant read access by themselves) and CalDAV passwords are stored **in plain
text** in the settings file, which HomeStage writes with mode `0600`. Anyone who can read the data
volume, or a backup of it, can read them. Use app passwords you can revoke.

For addresses you type in, HomeStage never connects to loopback, link-local (cloud metadata
included), unspecified, multicast or reserved addresses, checked on what a name resolves to and on
every redirect. Plain `http` is limited to private LAN addresses. Credentials travel only over
`https` and only to the server they were saved for (a `caldav.icloud.com` account may also send them
to other `icloud.com` hosts). Private LAN addresses are reachable on purpose, for self-hosted
calendars.

Out of scope: vulnerabilities in pyatv, Home Assistant, ffmpeg or your map provider (report those
upstream), and anything that needs access to the host or the data volume already.
