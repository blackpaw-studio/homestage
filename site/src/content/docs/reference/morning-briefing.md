---
title: Morning briefing
description: A full-screen card with today's weather, the next three days and today's events.
sidebar:
  order: 5
---

The **Morning briefing** is a full-screen card for the start of the day. It shows the weather for your
location, today's events and a few things you pick. It works without Home Assistant and without
calendars: it then shows what it has.

It is separate from [Today's agenda](/homestage/reference/calendar/#todays-agenda), which is
unchanged.

## Add it

In the [Gallery](/homestage/tutorials/05-gallery-cards/#add-a-morning-briefing), choose
**Morning briefing**:

- **From** and **Until**: when it shows, 07:00 to 10:00 by default.
- **Temperature**: °F or °C, preselected from your browser's region.
- **Home item 1** to **3** (optional): Home Assistant entities. These appear only while Home
  Assistant is connected.
- **Turn off the agenda rule** (off by default): shown when an enabled rule plays an agenda card. It
  disables that rule. The card and the rule are kept, so you can turn the rule on again in **Rules**.

This adds a card source with the **Briefing** layout and a rotating **Schedule** rule for every day.
It shows even on a day with no events. The weather is for the location in **Settings**.

You can change the temperature unit and the items later on the card in **Sources**. Change the times
on the rule.

## What it shows

- **Today**: the date, the temperature now, the conditions, today's high and low, and the highest
  chance of rain in the rest of the day, when it is 30% or more. It reads "% snow" when that is what is
  expected.
- **Air and UV**, only when bad: the US air quality index when it is over 100, and today's peak UV
  index when it is 8 or more. UV goes away after sunset.
- **One line about the day** (see [below](#the-summary-line)).
- **Today's events** that haven't ended: all-day first, then by start time. An event in progress reads
  **Now**.
- **The next three days**: conditions, high and low.
- **A chart** of today from 6 AM to 10 PM: temperature, chance of rain and a dot for the time now.
- **Home items**: up to 3, each as its label and value, or the value alone if you leave the label
  empty. An item whose value is unknown or unavailable is left out. A timestamp shows its time today, its
  weekday and time in the next six days ("Mon 6:30 AM"), and its date otherwise ("Jan 12"). A date
  without a time reads "today", "Mon" or "Jan 12".
- **Games** that start later today, for teams an enabled score activity already follows. There is no
  separate team list. See [Sports scores](/homestage/tutorials/06-sports/). HomeStage asks ESPN for
  today's games by date, about every 15 minutes while you have a briefing card.
- **Tomorrow's first event**: the first timed one, else the first all-day one.
- **Sunrise and sunset**.

The header keeps the clock, weather alerts and rain. It leaves out the **Next up** chip, because the
card already lists your events.

## What gives way

The layout depends on how many events are left today.

| Events left | Weather | Events | Also |
| --- | --- | --- | --- |
| None | A wide chart with sunrise and sunset, and the next three days | Tomorrow's first | Games and home items |
| 1 to 3 | A small chart beside the next three days | All of them; with 1 or 2, tomorrow's first too | Games and home items on one line |
| 4 or more | The next three days on one line, no chart | The first 4 | "N more today" with the games, then home items |

With bad air or strong UV and 1 to 3 events, those readings take the small chart's place.

Long titles are cut at a word. On a line of games and home items, whole items are dropped until it
fits, games first. On a crowded day, several games, or one with a long name, read as a count and
the first start time.

## The summary line

Fixed rules, with no AI. The first that applies is used.

| When | The line, for example |
| --- | --- |
| Air quality index over 150 | Unhealthy air, limit time outside |
| Rain, snow or storms now | Rain until 11 AM; Rain until 8 AM, again from 3 PM; Snow until 9 AM, then rain |
| A 50% chance or more in an hour later today | Rain from 3 PM, bring an umbrella |
| High of 90 °F (32 °C) or more, or low of 20 °F (-7 °C) or less | Hot today, high of 94°; Very cold, low of 12° |
| UV index of 8 or more | Strong sun, wear sunscreen |
| Otherwise | Clear and mild |

A line that is too long for the card uses shorter words, for example "Rain on and off, bring an
umbrella". The heat and sunscreen lines are not used after sunset.

The last one adds "nothing planned" when no events are left and every calendar loaded. A weather alert
stays in the header and is not repeated here.

## Calendars and Home Assistant

The card reads the calendars you set in [Settings › Calendars](/homestage/reference/calendar/), for
today and tomorrow. With none set, or none that can be read, the events are left out. It never says
"nothing planned" unless every calendar loaded.

Home Assistant is only needed for home items and for Home Assistant calendars.

## Refresh and stale data

Nothing below is fetched unless a card with the Briefing layout exists. The card does not need to be
showing, so its preview has data.

| Data | Fetched | If fetching fails |
| --- | --- | --- |
| Forecast | Every 15 minutes, just after local midnight and when the location changes | Kept for 3 hours, then the weather parts are left out |
| Air quality | Every hour and when the location changes | Kept for 3 hours, then left out |
| Calendars | [As for the agenda](/homestage/reference/calendar/#good-to-know), for today and tomorrow | The same rules as the agenda |

A failed weather request is retried after a minute, then less often. The forecast and air quality
fail separately. The card redraws every minute and when its data changes.

Because tomorrow is read separately, each calendar is fetched twice as often while the card exists.

## Privacy

The forecast and air quality come from [Open-Meteo](https://open-meteo.com/), with no account or key.
Of your data, only your location's coordinates are sent, to 4 decimal places.

## Good to know

- `briefing.forecast`, `briefing.air_quality` and `briefing.day` are HomeStage's own entities. A Home
  Assistant entity with one of these ids is ignored.
- The card has no replay.
- Older versions of HomeStage can't read saved settings that contain a briefing card, so back up your
  settings file before saving one if you might roll back.

## Credits

[Weather data by Open-Meteo.com](https://open-meteo.com/), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). HomeStage converts units and rounds the
values. Air quality data comes from the Copernicus Atmosphere Monitoring Service (CAMS) ENSEMBLE data
provider, through Open-Meteo.
