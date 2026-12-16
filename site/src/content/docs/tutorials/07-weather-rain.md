---
title: Weather alerts and rain
description: Weather alerts and rain nowcasts on the HomeView.
sidebar:
  order: 7
---

Draft: this page is being rewritten as a step-by-step tutorial.

## Draft (from README)

### Weather alerts and rain

Neither needs Home Assistant. A fresh install seeds a **Weather alerts** activity and a **Rain**
activity (see [Built-in rain](/homestage/reference/built-in-rain/)), and a **Weather** rule trigger can play a source when
one applies:

- **Alert.** An active US National Weather Service alert at or above the severity you pick
  (default severe). NWS alerts cover the United States only.
- **Raining** or **Rain within N minutes** (5 to 60, default 30), from the rain nowcast.

Both use your home location (Settings, or `location` in the config). The gallery's *Rain* and
*Weather alerts* topics add the activity and a rule in one step.
