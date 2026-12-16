---
title: Rules
description: Play a source at sunset, on a schedule, or while a Home Assistant sensor matches.
sidebar:
  order: 4
---

A rule plays one source while its trigger matches. In this tutorial you make three rules: one around sunset, one on
a weekly schedule, and one that follows a Home Assistant sensor. Then you see how they share the HomeView.

## You'll need

- HomeStage running with a source to play. The sources you have are on **Sources**. If you have none, add a camera
  ([Camera pop-up](/homestage/tutorials/03-camera-popup/)) or a card.
- Your home location, for the sunset rule. HomeStage reads `location` from the config file, and **Settings** has a
  **Location** group that overrides it. Sunrise, sunset, weather alerts and every clock follow it.
- Home Assistant linked ([Home Assistant](/homestage/reference/home-assistant/)), for the sensor rule. Sun and
  Schedule rules don't need it.

You can make up to 20 rules.

## The rules list

Open **Rules**. Rules run top to bottom, and the top one that matches plays. When it ends, the next one that still
matches takes over. Drag the grip, or use the arrows on a row, to reorder. Order saves right away.

![The Rules list: a sun rule, a sensor rule limited to evening hours, and a weekday schedule.](../../../assets/screenshots/t04-rules-list.png)

Each row shows the trigger, the source it plays, and a status line: the next start (**Next tomorrow at 7:00 AM**),
or **Waiting on sensor**.

To make a rule, select **Add rule**. Every rule has the same **Rule** group at the top:

| Control | What it does |
| --- | --- |
| **Name** | Up to 40 characters. |
| **Plays** | The source to show. |
| **On** | Turns the rule off without deleting it. |
| **Rotate with others** | Shares the screen with other rotating rules instead of taking it over. See [Rules](/homestage/reference/rules/). |

The **When** group beside it picks the trigger. The seven tiles are **Sun**, **Schedule**, **Sensor**,
**Now Playing**, **Weather**, **Team game** and **HA event**. This tutorial uses the first three.

The preview on the right reads the rule back in a sentence as you edit it. Use it as the check at each step.

## 1. A sun rule: from before sunset until after

1. Select **Add rule** and name it `Sunset view`.
2. Set **Plays** to your source.
3. Under **When**, choose **Sun**.
4. Set **Sun event** to **Sunset**. The choices are **Sunrise**, **Sunset**, **Morning golden hour** and **Evening
   golden hour**.
5. Set **Start** to `30` min **before sunset**, and **End** to `90` min **after sunset**.
6. Select **Save rule**.

![A sun rule that starts 30 minutes before sunset and ends 90 minutes after it, with today's window.](../../../assets/screenshots/t04-rule-sun.png)

The line under the trigger gives today's actual window and the sunset time. Each offset can be up to 240 minutes. For
sunrise and sunset, the start has to come before the end. A new rule starts as a sun rule from 45 minutes before sunset to 15
after, which is what the gallery's **Golden hour** adds.

For the two golden-hour events the offsets are measured from the window's own edges. **Start** reads **before it starts**
or **after it starts**, and **End** reads **before it ends** or **after it ends**.

## 2. A schedule rule: weekdays between two times

1. Select **Add rule** and name it `Late weekends`.
2. Choose **Schedule**.
3. Under **Days**, tap the day buttons, or a preset: **Every day**, **Weekdays** or **Weekends**.
4. Set **Start** and **End**. Here, `10:00 PM` and `1:00 AM`.
5. Select **Save rule**.

![A schedule rule on weekends from 10 PM to 1 AM, tagged Next day.](../../../assets/screenshots/t04-rule-schedule.png)

When the end is before the start, the window runs into the next morning and **Next day** appears beside **End**. A
window that starts on Saturday night ends early on Sunday. Start and end must differ.

## 3. A sensor rule: follow a Home Assistant entity

The **Sensor** trigger plays a source while a Home Assistant entity matches a condition.

1. Select **Add rule**, name it `Nursery loud`, and set **Plays** to the source.
2. Choose **Sensor**.
3. Under **Home Assistant entity**, select **Pick an entity** and search by name or id.
4. Under **Matches when it's**, choose a condition:
   - **Equals** a state, such as `on`.
   - **One of** several states.
   - **Above** or **Below** a number.
5. Choose how long it keeps playing:
   - **Keep playing after**, in minutes: 0 to 120, 5 by default. It plays this long after the sensor stops
     matching, so a brief dip doesn't cut the show.
   - **Limit each show**: off by default. Switch it on to stop after 1 to 720 minutes even if the sensor still
     matches. After a cutoff the rule waits for the sensor to stop matching before it can start again.
6. Select **Save rule**.

![A sensor rule: Nursery room sound level above 55 dB, limited to 7 PM to 7 AM.](../../../assets/screenshots/t04-rule-sensor.png)

A few details:

- **Above** and **Below** are strict. A state that isn't a number never matches. The unit (such as `dB`) comes
  from the entity's current state.
- **Equals** compares the state text exactly.
- If Home Assistant isn't linked, the editor says so and the rule can be saved, but it won't match until it is.

### Several states: One of

Choose **One of** when the entity has more than one state you care about, such as a delivery status. Type a state,
then press Enter. Each becomes a chip, and you can remove one with its **×**. A rule holds up to 16 states.

![A sensor rule with One of selected and three states as chips.](../../../assets/screenshots/t04-rule-any-of.png)

For the state names an entity can take, look at its page in Home Assistant, under Developer tools, States.

## 4. Limit a rule to certain hours

Any rule can have **Active hours**.

1. Open the rule and find the **Active hours** group.
2. Switch on **Only between**. It starts at 7:00 PM to 7:00 AM.
3. Set **From** and **To**. When **To** is earlier than **From**, the window crosses midnight.

Outside those hours the rule never matches. The group reads back "Outside 7:00 PM – 7:00 AM this rule never matches."
Off means the rule can match at any hour.

## What you should see

- **Rules** lists your three rules with their trigger summary, for example `45 min before to 15 min after sunset →
  Camera` and `Weekdays · 7:00 AM – 8:30 AM → Camera`, and each one's status line.
- Each rule's preview sentence matches what you meant: for example "Plays Camera from 30 min before sunset to 90 min
  after."
- At sunset, the HomeView shows the sun rule's source. If you also have a schedule or sensor rule that matches
  at the same moment, the one higher in the list wins.

When a rule ends, the next rule that still matches takes over. If someone stops the show on the HomeView,
HomeStage leaves that activation alone until it would have ended.

## Next

- [Rules](/homestage/reference/rules/): all seven triggers, take-over and rotate, and how rotation shares the screen.
- [Camera pop-up](/homestage/tutorials/03-camera-popup/), [Weather alerts and rain](/homestage/tutorials/07-weather-rain/)
  and [Sports scores](/homestage/tutorials/06-sports/): the triggers this page skipped.
- [Home Assistant](/homestage/reference/home-assistant/).
