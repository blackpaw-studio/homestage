---
title: Map tiles
description: Choose a tile provider for cards with a map.
sidebar:
  order: 5
---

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
