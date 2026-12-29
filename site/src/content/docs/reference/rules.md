---
title: Rules
description: Rule triggers, take-over and rotate modes.
sidebar:
  order: 3
---

A rule plays one source while its trigger matches. There are seven triggers:

| Trigger | Matches |
| --- | --- |
| Sun | Around sunrise, sunset or either golden hour, with start and end offsets. |
| Schedule | Chosen weekdays, between two times. |
| Sensor (Home Assistant state) | While an entity equals a value, is one of up to 16 states (**One of**, `any_of`), or is above or below a number. It keeps playing for a set number of minutes after it stops matching (5 by default), with an optional cap. |
| Now Playing | While an Apple TV or a Home Assistant media player plays, in any app or in the apps you pick. |
| Weather | While an NWS alert at or above a severity (moderate, severe or extreme) is active, while it is raining, or while rain is due within 5 to 60 minutes. See [Weather alerts and rain](/homestage/tutorials/07-weather-rain/). |
| Team game | While a team you pick is playing a live game. See [Sports scores](/homestage/tutorials/06-sports/). |
| HA event (camera pop-up) | When a Home Assistant `event.*` entity fires or a `binary_sensor.*` turns on, for 10 to 600 seconds (30 by default). See [Camera pop-up](/homestage/tutorials/03-camera-popup/). |

### End after a time passes

A **Sensor** rule can also end on a clock. Some things never report that they finished: a restaurant that
uses its own couriers may never mark an order delivered, which leaves the card on screen. Turn on **End
after a time passes**, pick the entity that holds the time (and an attribute, or leave it blank to read
the state), and set the minutes, from 0 to 1440. The rule ends that long after the time passes.

- The time must be a timestamp with an offset, or come from a `device_class: timestamp` entity.
  A missing or unreadable time never ends the rule.
- The time is read again on every check, so a later ETA postpones the end. An ETA that moves earlier
  through an attribute alone is picked up at the next state change.
- An ended show stays dismissed until the rule stops matching.
- If the time is already past when the rule starts matching, the show is held back until the entity has
  a future time, or one that can't be read.
- Card replay ignores it. Live activities don't support it.

The gallery's [Delivery](/homestage/tutorials/05-gallery-cards/) rule sets it to 5 minutes after the
arrival time. In `settings.json` it is the trigger's `expires: {entity, attribute, after_min}`.

## Active hours and priority

Any rule can also be limited to active hours. The top rule that matches plays, and when it ends,
the next rule that still matches takes over. If someone stops the show on the HomeView, or another
AirPlay sender takes over, HomeStage leaves that activation alone until it would have ended. For
a state or Now Playing rule, that is midnight at the latest. A dropped connection is retried,
as `retry` (or Settings) sets. If the HomeView accepts a show but hasn't started playing it 8 seconds
later, HomeStage starts a new session after 3, 3, 10 and then 30 seconds, before the delays in `retry`
apply. These quick retries count towards the number of retries.

**When something else uses the HomeView.** A FaceTime call pauses the show. Once it has been paused for 15
seconds, HomeStage waits: it checks every 5 seconds whether the HomeView is free, and the dashboard shows
**Waiting**. Nothing else starts meanwhile. A rule that starts or ends, a pop-up and the next rotation slot
are all decided when the HomeView is free again, normally within 12 seconds of the call ending, and that
uses up no retries. Play now takes the screen without waiting. Stop, or ending the show on the HomeView,
dismisses every rule that matches at that moment, so nothing comes up over the call. HomeStage starts a new
session anyway, as for a dropped connection, if the HomeView answers nothing for 40 seconds, stays busy for
three hours, or keeps pausing shows within their first minute (after three in a row). It can't tell a call from a show you paused yourself, so a paused show plays again; use Stop to
end it.

**Take over or rotate.** A rule's mode decides what happens when several rules match at once.

- **Take-over** (the default) is the behaviour above: the top matching rule owns the screen. Take-over
  rules always win, wherever they sit in the list.
- **Rotate** rules share the screen. When two or more rotating rules match and no take-over rule does,
  each plays for one slot, in list order, then the next takes its turn, wrapping round. The slot
  length is **Settings → Rotation interval** (15 seconds to 60 minutes, 5 minutes by default). A lone rotating rule
  plays like any other rule.

Rotation details:

- A rule that stops matching, hits its cap or is dismissed hands over at once, and the next rule gets a
  fresh slot. A rule that starts matching mid-slot waits its turn.
- When a take-over rule, Play now or a skip ends, rotation carries on with the rule after the one last
  shown, so rules lower in the list don't starve. A restart of HomeStage begins again from the top.
- If someone stops the show (on the HomeView or with Stop on the dashboard), another AirPlay sender
  takes over, or the receiver is busy, every rotating rule that matches at that moment is dismissed,
  so rotation doesn't take the screen back. A rule whose retries run out is the exception: only that
  rule is dismissed, and rotation moves on.
- Consecutive slots on the same source keep playing; a different source is cut in, inside the same session.
- Rotation never changes a rule's own timing. Its hold and cap keep running from when it matched, even
  while it waits its turn, so a rule can expire off screen.
