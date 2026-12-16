---
title: Managing the receiver from the config file
description: Pin and pair the HomeView by hand instead of using the wizard.
sidebar:
  order: 9
---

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
[`docs/homeview-airplay-service.yaml`](/homestage/reference/airplay-service-record/) for the shape.
