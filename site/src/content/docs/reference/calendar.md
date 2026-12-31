---
title: Calendar
description: Today's agenda card and the Next up countdown, from calendar links, CalDAV accounts and Home Assistant.
sidebar:
  order: 5
---

HomeStage can show today's events in three ways: a full-screen **agenda card**, the
[**Morning briefing**](/homestage/reference/morning-briefing/) card and a **Next up** chip beside the
clock. It only reads your calendars. They can come from:

- a **link** (ICS or webcal), such as Google's secret iCal address,
- a **CalDAV account**, such as iCloud or Fastmail,
- [Home Assistant](/homestage/reference/home-assistant/) calendar entities.

Links and CalDAV accounts work without Home Assistant.

## Add calendars

Open **Settings › Calendars**, choose **Add a calendar**, pick a kind, then save. You can have up to 10
calendars across all kinds; each calendar you tick in a CalDAV account counts as one. All of them are
merged into one list, and an event with the same title and start on two calendars shows once. The
gallery's calendar topics stay blocked until at least one calendar is set.

## Add a link

Choose **Link**, paste the address (`https://`, `webcal://` or, on your LAN, `http://`), add a name if
you like, and save. The link isn't tried until after you save, and then even if nothing is showing your
calendars yet; if it can't be read, the reason appears under its row. `webcal://` is fetched over `https`.

Anyone who has one of these addresses can read the calendar, so treat it like a password.

Where to find the address (menu names are the provider's and can change):

- **Google Calendar** (on a computer): **Settings** (gear) › **Settings**, click the calendar under
  **Settings for my calendars**, then **Integrate calendar**, and copy **Secret address in iCal
  format**. If it leaks, **Reset** replaces it. A work or school admin can hide it.
- **iCloud**: at [icloud.com/calendar](https://www.icloud.com/calendar), open the calendar's info
  panel, turn on **Public Calendar** and copy the link. This makes the calendar public to anyone with
  the link; use a [CalDAV account](#add-a-caldav-account) if you don't want that.
- **Outlook on the web**: in Calendar, **Settings** › **Shared calendars** › **Publish a calendar**.
  Pick the calendar and a detail level that includes titles, publish, and copy the **ICS** link. An
  organisation can turn publishing off.
- **Fastmail**: **Settings › Calendars**, edit the calendar, turn on **Full event details** under
  **Publish**, save, and copy the address.

## Add a CalDAV account

Choose **CalDAV account**, pick the **Service**, enter the username and an app password, then select
**Check and list calendars**. Tick the calendars to include and save. Only calendars that hold events
are listed.

| Service | Server | Username |
| --- | --- | --- |
| iCloud | `https://caldav.icloud.com` | your Apple Account email |
| Fastmail | `https://caldav.fastmail.com` | your full Fastmail address |
| Other | your server's `https://` address | your username there |

**iCloud app password.** Your Apple Account needs two-factor authentication. Sign in at
[account.apple.com](https://account.apple.com), open **Sign-In and Security** ›
**App-Specific Passwords**, and generate one for HomeStage. Changing your Apple Account password
revokes it.

**Fastmail app password.** In the Fastmail web app, open **Settings › Privacy & Security**, then under
**Connected apps & API tokens** choose **Manage app passwords and access** › **New app password**, with
access that includes calendars (**Mail, Contacts & Calendars**). Fastmail's Basic plan has no CalDAV
access.

Other servers work if they speak standard CalDAV with a username and password. Google accounts are not
supported this way; use Google's secret address as a link.

## After saving

Links and passwords are write-only: the page never shows them again.

- A link shows its host and name, and **Link set**. **Replace link** takes a new one.
- An account shows its username, **password set** and its calendars. **Edit** lets you pick again or
  **Replace** the password. Changing the server or username means typing the password again, and
  choosing the calendars again.

## Address rules

- A CalDAV server must use `https://`. So must a link that carries a username and password.
- Plain `http://` is allowed only for links without credentials, to private LAN addresses
  (`10/8`, `172.16/12`, `192.168/16`, `fc00::/7`).
- Loopback (`localhost`), link-local (including cloud metadata addresses), multicast and reserved
  addresses are never fetched.
- Self-signed certificates are not supported.
- A password is only sent to the server you entered. The one exception: an account on
  `caldav.icloud.com` may also send it to other `icloud.com` hosts, where iCloud keeps the calendars.
- A proxy set in the environment is not used.

## Errors

A calendar that can't be loaded says why under its row. The others keep working.

| Message | Meaning |
| --- | --- |
| Sign-in failed: check the password | The server refused the username or app password. |
| The link was refused: paste a fresh one | A link answered "unauthorised" or "forbidden", for example after a reset. |
| Calendar not found / The link wasn't found | The address no longer exists. |
| Couldn't reach the server | Network, DNS or certificate failure, or a server error. |
| The server took too long to answer | No answer in time. |
| The calendar is too large | Over 5 MB, more than 1,000 events in one day, or too slow to process. |
| That link isn't a calendar / That address isn't a calendar | What came back isn't calendar data or a CalDAV server, often a sign-in page. |
| That address isn't allowed | It breaks the [address rules](#address-rules). |
| Redirected to another server | The server tried to move your password to a different host. |

Home Assistant calendar errors are worded separately, and are hidden while Home Assistant itself is
disconnected.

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

- While a rule, a briefing card or **Next up** reads your calendars, links are refreshed every 15 minutes and CalDAV
  calendars every 5. Home Assistant calendars are refreshed every 5 minutes and when their entity
  changes. All are fetched again after you save, at midnight and as events end. Until then, a new or
  changed link or CalDAV calendar is only tried once.
- A briefing card also reads tomorrow, separately, so each calendar is then fetched twice as often.
- "Today" and the times shown use your configured location's time zone.
- An event with no title reads **Busy**. Cancelled events are left out, as are events that repeat
  every second or minute.
- If a fetch fails, the last list is kept for 45 minutes for a link and 15 for a CalDAV or Home
  Assistant calendar, then that calendar contributes nothing. Home Assistant calendars that are
  missing or unavailable are dropped at once.
- A card replay of the agenda is empty, because Home Assistant history has no `agenda.today`.
