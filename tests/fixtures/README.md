# Test fixtures

- `event_*.bplist`: AirPlay event-channel request bodies (bplist, `params.data` is a
  nested bplist) from a real session, reduced to bodies only: no headers, no pairing
  traffic. Identifiers and addresses are synthetic (RFC 5737 / 3849 ranges).
- `mr_dryrun_signals.json`: the MediaRemote data-channel messages (type, client
  bundle id, playback state) from a registration dry run. Nothing played.
- `np/`: placeholder artwork and a placeholder app icon (generated gradients and shapes,
  no real art or brand icon; `art-still.png` and `icon-example.png` come from
  `docs/design/np-v3/mock.py`).
- `cards/`: pinned render baselines (regenerate with `scripts/card-baselines.py`).
- `header/single-pin.json`: crc32 digests of every frame a lone island paints (regenerate with
  `scripts/header-pin.py`, only with sign-off): the header with one activity must never change.
  Their map tiles are drawn procedurally by `tests/card_scenes.py`; no provider imagery.
- `chamber-{normal,dark,bright}.png`: a drawn 3D-printer chamber, the stand-in camera frame for the
  snapshot-card baselines (`progress-image`, `progress-camera`). Regenerate with
  `scripts/chamber-fixture.py`; its noise is seeded, so the output is reproducible. No photographs.
- `nws/`: hand-written api.weather.gov alert replies (synthetic alerts for a fake point near 41.0,-122.4, not real NWS
  data).
- `frame_320x180.jpg`: a generated test pattern.

There is no real dismissal or takeover capture; tests that need those shapes build
synthetic bodies and say so.
