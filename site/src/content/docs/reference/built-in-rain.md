---
title: Built-in rain
description: Rain nowcasts from Open-Meteo or Pirate Weather, with no Home Assistant entity.
sidebar:
  order: 6
---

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
