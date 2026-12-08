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

## Map tiles

The optional map card fetches tiles from a provider you choose in the config. Tiles, attribution
and usage limits are governed by that provider's own terms; HomeStage ships no tile data.
