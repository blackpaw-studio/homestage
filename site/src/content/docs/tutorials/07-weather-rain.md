---
title: Weather alerts and rain
description: Show National Weather Service alerts and an hour-ahead rain forecast on the HomeView, and play a camera when rain is near.
sidebar:
  order: 7
---

HomeStage has two built-in weather sources and neither needs Home Assistant:

- **Weather alerts**: active alerts from the US National Weather Service (NWS), for your home location.
- **Rain**: a forecast of the next hour of rain at your home location, from Open-Meteo or Pirate Weather.

Each one can do two jobs. As an **activity**, it shows beside the clock on the HomeView while it applies. As a
**rule trigger**, it plays a source, such as a camera, while it applies. This tutorial sets up both.

## You'll need

- HomeStage running with your HomeView paired ([Install](/homestage/start-here/install/)).
- A home location. It comes from `location` in the config file, and **Settings** has a **Location** group that
  overrides it. Alerts, rain and the clock all follow it.
- For alerts, a home in the United States: the NWS covers the US only.
- For the rule, a source to play, such as a camera ([Camera pop-up](/homestage/tutorials/03-camera-popup/)).

A fresh install already adds a **Rain** activity. It also adds a **Weather alerts** activity the first time it
starts, when the NWS covers your home. If you deleted either, or your install didn't get one, add it again below.

## 1. Add the activities from the gallery

1. Open **Activities** and select **Add from gallery**. (On **Rules** or the dashboard, the same button opens the gallery too.)
2. Choose **Weather alerts**. The page says "National Weather Service alerts for your home, shown while one is active.
   US only." Select **Add**.

   ![The Weather alerts page of the gallery.](../../../assets/screenshots/t07-gallery-alerts.png)

3. Open the gallery again and choose **Rain**. The page says "The chance of rain over the next hour, shown when it's
   likely." Select **Add**.

   Rain has one extra switch, **Also play the camera when rain is near**. Turn it on to also add a rule that plays a
   source when rain is due within 15 minutes. Then pick the source under **Play**.

   ![The Rain page of the gallery with the camera rule switched on.](../../../assets/screenshots/t07-gallery-rain.png)

Each topic shows a check once it is added and can't be added twice.

On **Activities** you now have two cards:

![The Activities page: Weather alerts at the top, then Rain, with Rain data from set to Built-in weather.](../../../assets/screenshots/t07-activities.png)

- **Weather alerts** has **Show from**, the lowest severity to show: **Extreme only**, **Severe and above**,
  **Moderate and above** (the default), **Minor and above** or **Every alert**.
- **Rain** has **Rain data from**: **Built-in weather**, or **A Home Assistant entity** if you have your own
  forecast. Built-in needs nothing else.
- Both have **Active when**: **Default** (while an alert at or above the minimum is in effect, or while rain is
  forecast in the next hour) or **Custom**, which adds a Home Assistant condition.
- **Enabled** turns an activity off, and **Priority** reorders them. The top active one shows as an island
  beside the clock and the next as a small pill; with three or more, the rest take turns. **Rotate the second
  every** sets how often, from 5 to 60 seconds.

Select **Save changes** if you edit anything. Changes reach the HomeView as soon as they're saved.

## 2. What the HomeView shows

When an alert is active, it shows beside the clock with its event name and end time; with several, they take turns,
most severe first, on the **Rotate the second every** interval. When rain is likely
in the next hour, a rain pill shows with the forecast. With both active you get two together:

![The header with a Wind Advisory island beside the clock and a rain pill.](../../../assets/cards/weather-alert-rain.png)

Priority decides which is the island. Here **Weather alerts** is first. With **Rain** first, the rain forecast is the island, and the alert is the
compact pill beside it:

![The header with the rain forecast as the island and a Storm alert as the pill.](../../../assets/cards/weather-rain-alert.png)

These are rendered from fixture data, so the text is an example. The rain card counts down in minutes ("In 12 min"),
which needs minute-by-minute data, as a Pirate Weather key (below) provides. The default Open-Meteo source forecasts in
15-minute steps and does not provide that.

## 3. Play a camera when the weather turns

An activity only shows a small badge. To change what the HomeView plays, add a rule with a **Weather** trigger.

1. Open **Rules** and select **Add rule**. Name it `Severe weather` and set **Plays** to your source.
2. Under **When**, choose **Weather**.
3. Set **Starts when** to one of:
   - **Weather alert active**, then **Severity**: **Moderate or worse**, **Severe or worse** (the default) or
     **Extreme only**.
   - **Raining now**.
   - **Rain expected within…**, then **Within**, in minutes: 5 to 60, 30 by default. It matches when rain is already
     falling or is forecast inside that time.
4. Set **Keep playing after** (minutes after the alert clears or the rain stops; 5 by default, up to 120) and, if you
   want a ceiling, **Limit each show**. These work like a [sensor rule's](/homestage/tutorials/04-rules/).
5. Select **Save rule**.

![A rule that plays the camera while an NWS alert of Severe or worse is active.](../../../assets/screenshots/t07-rule-alert.png)

![A rule that plays the camera when rain is expected within 20 minutes.](../../../assets/screenshots/t07-rule-rain.png)

Under the trigger the editor reads the rule back, and the side panel shows **Weather data**. Until the first poll
returns, a note says **No alert data yet.** or **No rain data yet.** The rule can still be saved. For an alert rule on a
location the NWS doesn't cover, the note says "The NWS doesn't cover this location, so this rule won't match."

Like any rule, a weather rule can have **Active hours**, and the top matching rule wins. See [Rules](/homestage/tutorials/04-rules/).

## 4. Choose the rain source (optional)

**Settings** has a **Weather** group:

![The Weather group in Settings: Rain source and the Pirate Weather key.](../../../assets/screenshots/t07-settings-weather.png)

- **Rain source**: **Automatic: Pirate Weather with a key, otherwise Open-Meteo**, or **Open-Meteo only**.
- **Pirate Weather key**: optional. A key adds minute-by-minute rain. The key is checked when you save, stored on
  the director, and never shown again; the field then says **Key set ••••** and the last four characters, with
  **Remove key** to clear it. A key is 8 to 128 letters, digits, hyphens or underscores.

Open-Meteo is polled every 10 minutes, Pirate Weather every 5, and NWS alerts every 2. HomeStage polls a source
only while an enabled activity or weather rule reads it. If a Pirate Weather poll fails, that poll falls back to
Open-Meteo. Details are in [Built-in rain](/homestage/reference/built-in-rain/).

Rain data is by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), and Settings and Activities both carry
that credit.

## What you should see

- **Activities** lists **Weather alerts** and **Rain**, both **Enabled**. **Rain data from** says **Built-in weather**.
- When an alert at or above your minimum is active, the HomeView header shows it beside the clock. When rain is
  forecast in the next hour, it shows the rain pill, as in the two renders above.
- Your **Weather** rule's editor shows **Weather data: Available** once a poll has returned, and the rule's row on **Rules**
  reads like `Rain within 30 min`. While the trigger applies, the HomeView plays the rule's source.
- Neither source needs Home Assistant. If you see a notice that Home Assistant isn't configured on a weather rule, you
  chose **Sensor** or **HA event** by mistake.

## Next

- [Built-in rain](/homestage/reference/built-in-rain/): the `weather.rain` entity and the providers.
- [Rules](/homestage/reference/rules/): all the triggers.
- [Sports scores](/homestage/tutorials/06-sports/): the other built-in source.
