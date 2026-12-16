---
title: Sports scores
description: Follow a team's live score.
sidebar:
  order: 6
---

Draft: this page is being rewritten as a step-by-step tutorial.

## Draft (from README)

### Sports scores

A built-in score activity follows a team with no Home Assistant, using ESPN's public scoreboard.
Teams come from the NBA, NFL, MLB, NHL and WNBA, and are identified as
`sports.<league>_<ESPN team id>`, such as `sports.nba_18`. The card shows the live score beside the
clock while the team plays, then the final. A **Sports** rule trigger plays a source (the camera, say)
only while that team's game is live, and ends the moment it stops. The gallery's *My team* topic sets
up both: pick a team, and optionally the camera while their game is on.
