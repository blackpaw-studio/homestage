---
title: Calendar
description: Today's agenda card and the Next up countdown, from Home Assistant calendars.
sidebar:
  order: 5
---

HomeStage can show today's events from Home Assistant calendars in two ways: a full-screen **agenda card**
and a **Next up** chip beside the clock. It only reads them.

## Choose calendars

1. [Connect Home Assistant](/homestage/reference/home-assistant/).
2. Open **Settings › Calendars** and add up to 10 `calendar.*` entities. Any calendar Home Assistant has
   will do. Their events are merged into one list, and an event with the same title and start on two
   calendars shows once.
3. Save. The gallery's calendar topics stay blocked until at least one calendar is set.

## Today's agenda

In the [Gallery](/homestage/tutorials/05-gallery-cards/), choose **Today's agenda** and set the two
times (07:00 to 10:00 by default). This adds a card source with the **Agenda** layout and a rotating
Sensor rule on `agenda.today` above 0, limited to those hours. `agenda.today` is HomeStage's own entity:
the number of today's events that haven't ended. So the card rotates in only while something is left.

The card, headed **Up Next**, shows the date, the current or next event large, up to 3 more timed events
and a count of the rest. All-day events are listed too.

## Next up

Choose **Next up** in the gallery and set **Show it … min before it starts**: 5 to 180, 30 by default.
You can change it later on the **Activities** page.

The chip shows the title, the countdown and the start time. It turns gold at 5 minutes or less, reads
**Now** for the first 5 minutes of the event (or until it ends, if sooner), then hides. All-day events
never show. Only today's events are read, so an event just after midnight doesn't appear before
midnight, even within the lead time.

## Good to know

- Events are refreshed every 5 minutes, at midnight, as events end and when a calendar entity changes.
- "Today" and the times shown use your configured location's time zone.
- An event with no title reads **Busy**.
- If only the calendar fetch fails, the last list is kept for 15 minutes, then the day reads as empty.
  If the connection to Home Assistant drops, the agenda card leaves at once; the Next up chip keeps the
  last list for those 15 minutes.
- A card replay of the agenda is empty, because Home Assistant history has no `agenda.today`.
