---
title: Sports scores
description: Show a team's live score beside the clock, and play the camera while their game is on.
sidebar:
  order: 6
---

HomeStage can follow a team with no Home Assistant at all. It reads ESPN's public scoreboard, draws
the live score as a scorebug beside the HomeView's clock while the team plays, and shows the final
for a while after. A **Team game is live** rule can also play a source, such as the camera, only
while that team's game is on. The gallery's **My team** topic sets up both.

## You'll need

- HomeStage running and reaching the internet. The team list and the scores come from ESPN, with no key and no account.
- A team in the NBA, NFL, MLB, NHL or WNBA.
- For the optional camera: a source to play. The gallery offers any source you already have (see [Camera pop-up](/homestage/tutorials/03-camera-popup/) to add one).
- Home Assistant is not needed. See [below](#using-a-team-tracker-sensor-instead) if you already have a Team Tracker sensor.

## Add your team

1. Open the gallery from the **Dashboard**, **Rules** or **Activities** page with **Add from gallery**, or go to `#/gallery`. Tap **My team**.
2. Under **League**, pick the league (**NBA**, **NFL**, **MLB**, **NHL** or **WNBA**).
3. Under **Team**, pick the team. The list loads from ESPN ("Loading teams…"); if it can't, the page says "Couldn’t load the team list." and offers **Retry**.
4. To play a source while the game is on, switch on **Also play the camera while the game is on** and choose it under **Play**. Leave the switch off for the score alone.

   ![The My team topic with NBA, New York Knicks and the camera switch on](../../../assets/screenshots/sports-gallery-topic.png)

5. Tap **Add**. The sheet goes back to the grid with "Added My team."

**My team** can be added again for another team, so the tile never shows as done.

What it created:

- a **Live score** activity named after the team, reading from **Built-in (ESPN)**; and
- with the switch on, a rule named after the team and ending in "game", with the **Team game** trigger and the source you chose under **Plays**.

The team is stored as `sports.<league>_<ESPN team id>`, such as `sports.nba_18`. ESPN's team id is
stable where abbreviations change.

## Check the activity

The score is an **activity**: a live value beside the clock, not a source.

1. Go to **Activities**. The team has its own group, numbered by its priority.

   ![The team's group on the Activities page: Live score, Built-in (ESPN), League and Team](../../../assets/screenshots/sports-activity.png)

2. **Shows** is **Live score**, **Score data from** is **Built-in (ESPN)**, and **League** and **Team** hold your choice.
3. **Active when** stays on **Default**: "Active while the game is in progress. A built-in game also shows its final score for 30 minutes." Nothing is drawn for a team with no game on the board.
4. **Priority** (the up and down arrows) orders the activities. The top active one shows as the island beside the clock, and the next one beside it as a small pill. With three or more active, the extras take turns: **Rotate the second every** under **Two at once** sets how fast.

Changes apply to the HomeView when you save.

## Check the game rule

If you switched on the camera, the gallery added a rule.

1. Go to **Rules** and open it. **Plays** names your source.
2. Under **When**, the **Team game** trigger is selected, with the **League** and **Team** you picked. The line below reads "Starts when **New York Knicks’ game** goes live. Ends as soon as it is over, so the final score doesn’t keep it playing."

   ![The rule's When group with the Team game trigger, NBA and New York Knicks](../../../assets/screenshots/sports-rule-trigger.png)

3. The trigger has no hold and no limit. The rule matches only while the game is live: the moment ESPN reports it over, the rule ends. The score activity, by contrast, stays up for the 30-minute final.

To add a game rule without the gallery, go to **Rules**, tap **Add rule**, give it a **Name**, choose the **Team game** trigger (its full name is **Team game is live**), pick the **League** and **Team**, and tap **Save rule**. The **Team** picker is marked invalid until you choose one.

A built-in team can only be used with this trigger. A **Sensor** rule on `sports.*` is rejected: "a built-in team can't be an HA state: use the Team game is live trigger".

## What you should see

While your team's game is live, the score shows beside the clock: each team's crest and its score, with a live dot between them. The away team is on the left and the home team on the right. When the team has no game, the header is just the clock.

![The clock, then the scorebug with two crests, the scores 3 and 2 and a live dot, then a small pill with a garage-door icon reading Open](../../../assets/cards/scorebug.png)

This render uses invented crests and scores. The pill on the right, a garage-door icon and **Open**, is a second activity (a text activity), which shows beside the score as the next one in priority. With the clock hidden, the island has room for the team abbreviations as well. Crest images
load from `a.espncdn.com`, the one host a score activity may fetch logos from by default (see `logo_hosts` in
the [Configuration](/homestage/reference/configuration/) reference).

If you added the rule, the HomeView switches to your source when the game starts and returns to
what was playing when it ends.

## Using a Team Tracker sensor instead

A score activity can also read a Home Assistant sensor, if you already run
[Team Tracker](https://github.com/vasqued2/ha-teamtracker).

1. On **Activities**, add an activity (or change an existing one) and set **Shows** to **Live score**.
2. Set **Score data from** to **Home Assistant entity**, and pick the sensor under **Home Assistant entity**.
3. The sensor needs the attributes `team_abbr`, `opponent_abbr`, `team_score` and `opponent_score`. Without them the activity is reported invalid, with the name of the missing attribute. It is active while its state is `IN`. Unlike the built-in source, a Home Assistant sensor's final score is not shown by default.
4. **Note attribute** is an optional attribute (for example `power_play`) shown under the status.

This path needs [Home Assistant connected](/homestage/reference/home-assistant/). To play a source for such a game, use a **Sensor** rule on the sensor.

## Next

- [Rules](/homestage/reference/rules/): all triggers, hold, rotate and priority.
- [Camera pop-up](/homestage/tutorials/03-camera-popup/): the source your game rule can play.
- [Weather alerts and rain](/homestage/tutorials/07-weather-rain/): two more activities that share the header with the score.
