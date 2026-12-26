# Third-party notices

## pyatv 0.18.0 (MIT)

HomeStage depends on [pyatv](https://github.com/postlund/pyatv) and applies a local patch
(`patches/pyatv-0.18.0-local.patch`) to the installed package at build time. The patch modifies
these pyatv files:

- `pyatv/protocols/airplay/auth/hap.py`
- `pyatv/protocols/airplay/channels.py`
- `pyatv/protocols/airplay/player.py`
- `pyatv/protocols/raop/protocols/airplayv2.py`
- `pyatv/support/http.py`

and adds `pyatv/protocols/raop/protocols/mr_register.py` and
`pyatv/protocols/raop/protocols/observer.py`. The patch is distributed under the same MIT terms.
The original pyatv notice:

```
The MIT License (MIT)

Copyright (c) 2020 Pierre Ståhl

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and 
associated documentation files (the "Software"), to deal in the Software without restriction, 
including without limitation the rights to use, copy, modify, merge, publish, distribute, 
sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is 
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or 
substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT 
NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND 
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, 
DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT 
OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.```

### Upstream references

The patch backports or works around the following pyatv pull requests and issues, none of which is
merged in pyatv 0.18.0 (state as of 2026-12-08). It is a stopgap until they land upstream.

- [#2894](https://github.com/postlund/pyatv/pull/2894) Fix AirPlay PIN pairing on tvOS 27, with
  issues [#2950](https://github.com/postlund/pyatv/issues/2950) and
  [#2951](https://github.com/postlund/pyatv/issues/2951): the `X-Apple-Client-Name` header the
  HomeView needs before it shows a PIN.
- [#2846](https://github.com/postlund/pyatv/pull/2846) Fix compatibility with latest AirPlay,
  [#2899](https://github.com/postlund/pyatv/pull/2899) Fix Airplay to modern AppleTV tvOS and
  [#2941](https://github.com/postlund/pyatv/pull/2941) airplay: support play_url on receivers with
  video v2 only, with issue [#2906](https://github.com/postlund/pyatv/issues/2906): the AirPlay 2
  play-queue flow for URL playback.
- [#2948](https://github.com/postlund/pyatv/pull/2948) Answer AirPlay unhandledURL (FCUP) requests
  during URL playback.

The MediaRemote registration the HomeView expects before URL playback
(`pyatv/protocols/raop/protocols/mr_register.py`) has no upstream counterpart.

## Inter fonts (SIL Open Font License 1.1)

`director/card/fonts/` bundles Inter Display, copyright
(c) 2016 The Inter Project Authors (https://github.com/rsms/inter). The full license text is in
`director/card/fonts/OFL.txt`.

## DM Serif Display fonts (SIL Open Font License 1.1)

`director/card/event/fonts/` bundles DM Serif Display Regular and Italic, unmodified, from
[google/fonts](https://github.com/google/fonts/tree/main/ofl/dmserifdisplay). Copyright 2014-2018 Adobe
(http://www.adobe.com/), with Reserved Font Name 'Source'. All Rights Reserved. Source is a trademark of
Adobe in the United States and/or other countries. Copyright 2019 Google LLC. The full license text is in
`director/card/event/fonts/OFL.txt`.

## FFmpeg (GPL)

The container image installs Debian's `ffmpeg` package, unmodified, and HomeStage runs it as a separate
program. Debian builds it with `--enable-gpl`, so that build is under the GNU GPL,
version 2 or later, with many components under the LGPL and other licences. The licence texts are in
`/usr/share/doc/ffmpeg/copyright` in the image, and the source is at
<https://sources.debian.org/src/ffmpeg/>. A run from source uses whichever FFmpeg you install.

## Python dependencies

Installed from PyPI at the versions in `uv.lock`. Licences as each package declares them; this is a
summary, and each package's own files govern.

| Licence | Packages |
| --- | --- |
| MIT, MIT-0, MIT-CMU | pyatv, pydantic, pydantic-core, PyYAML, Pillow, ifaddr, miniaudio, attrs, cffi, charset-normalizer, urllib3, tabulate, tinytag, six, annotated-types, typing-inspection |
| BSD-2-Clause | [icalendar](https://github.com/collective/icalendar) |
| Apache-2.0 | astral, tzdata, requests, multidict, yarl, frozenlist, propcache, aiosignal |
| Apache-2.0 and MIT | aiohttp |
| Apache-2.0 or BSD-3-Clause | cryptography, chacha20poly1305-reuseable |
| BSD-3-Clause | srptools, protobuf, pycparser, idna, python-dateutil |
| PSF-2.0 | aiohappyeyeballs, typing-extensions |
| LGPL-2.1-or-later | [zeroconf](https://github.com/python-zeroconf/python-zeroconf) |
| LGPL-3.0-or-later | [recurring-ical-events](https://github.com/niccokunzmann/python-recurring-ical-events), [x-wr-timezone](https://github.com/niccokunzmann/x-wr-timezone) |
| MPL-2.0 | [certifi](https://github.com/certifi/python-certifi) |

recurring-ical-events and x-wr-timezone are used unmodified, as separate packages imported at run time,
under the [GNU LGPL](https://www.gnu.org/licenses/lgpl-3.0.html), version 3 or later, which adds permissions
to the [GNU GPL version 3](https://www.gnu.org/licenses/gpl-3.0.html). Each installed package carries its
licence text in its `.dist-info/licenses/` directory, the source is at the links above and on PyPI, and you
may replace either package with your own build of it.

The image also contains the Python base image and Debian packages, and
[uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), each under its own licence.

## Web UI dependencies

The built web UI bundles [Preact](https://github.com/preactjs/preact) (MIT). Build and test tools are
not shipped.

## ESPN

Sports scores and team logos come from ESPN's unofficial, undocumented API, which can change or stop at
any time. HomeStage is not affiliated with or endorsed by ESPN. Team and league names and logos are
trademarks of their owners.

## Map tiles

The optional map card fetches tiles from a provider you choose in the config. Tiles, attribution
and usage limits are governed by that provider's own terms; HomeStage ships no tile data.
