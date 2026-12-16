---
title: Camera pop-up
description: Pop a camera up on the HomeView when the doorbell rings or someone is at the camera, then go back to what was playing.
sidebar:
  order: 3
---

A **pop-up** puts a camera on the HomeView for a short time when something happens, then returns to
whatever was playing. It outranks every other rule and Play now. In this tutorial you add a camera as a
source, crop it to the square the HomeView shows, and make a rule that pops it up when your doorbell rings or a
camera detects a person.

## You'll need

- HomeStage running and your HomeView paired ([Install](/homestage/start-here/install/)).
- Home Assistant linked to HomeStage. Pop-ups watch Home Assistant entities, so the rule does nothing without
  it. See [Home Assistant](/homestage/reference/home-assistant/).
- Something to show, one of:
  - a **camera stream URL**: HLS over `http` or `https`, or `rtsp` / `rtsps`, for example
    `rtsp://192.0.2.40:554/stream1`;
  - a **Home Assistant `camera.*` entity**.
- Something to trigger the pop-up, one of:
  - a `binary_sensor.*` that turns `on` when someone rings, or
  - an `event.*` entity, such as a doorbell or a person-detection event. Pick `event_type` values to react to
    only some of them (`person`, not `motion`).

## Fastest path: the gallery

The gallery adds the camera and the rule in one step.

1. Open **Rules** and select **Add from gallery**.
2. Choose **Doorbell** (the doorbell rings) or **Someone at the camera** (a person is detected).
3. Pick the **Camera**. Then pick the **Doorbell** entity, or for Someone at the camera the **Detection** `event.*`
   entity.
4. Select **Add**.

![The Doorbell page of the gallery, with a camera and a doorbell entity picked.](../../../assets/screenshots/t03-gallery-doorbell.png)

HomeStage adds a stream source named after the camera, or reuses one you already have for that camera, and a rule at the top of
the list. The rule is named after the doorbell or detection entity, and shows the camera for 30 seconds. Someone at
the camera also sets the event type to `person`.

![The Rules list with the two pop-up rules above the other rules.](../../../assets/screenshots/t03-rules-popup.png)

The rest of this page covers cropping the camera and tuning the rule. To build everything by hand instead, start at step 1.

## Step by step

### 1. Add the camera as a source

1. Open **Sources** and select **Add source**. The page is titled **New source**.
2. Type a **Name**, for example `Front door`. Leave **Stream** selected.
3. Under **Stream**, choose how the video arrives:
   - **Stream URL.** Paste the URL. The chip beside the label reads **RTSP · TCP** for `rtsp` and `rtsps`, and **HLS**
     for `http` and `https`. The field accepts only those four schemes, and pulls RTSP over TCP.

     ![A new source with an RTSP stream URL, tagged RTSP · TCP.](../../../assets/screenshots/t03-source-stream-url.png)

   - **Camera entity.** Select **Pick a camera** and search your Home Assistant cameras. HomeStage pulls the
     picture through Home Assistant. A camera that only gives snapshots plays at a few frames a second.

     ![A new source using a Home Assistant camera entity.](../../../assets/screenshots/t03-source-camera-entity.png)

4. Select **Save source**. HomeStage grabs a frame from the camera so you can set the crop.

A source is either a URL or a camera entity, never both.

### 2. Set the crop

The HomeView shows a square. The **Picture** group on the source page shows the frame with a crop square on it. The
preview beside it, **On the HomeView**, is exactly what the HomeView gets.

![The Picture group: the frame with its crop square, the preview, and the X, Y and Size fields.](../../../assets/screenshots/t03-crop.png)

- Drag the square to move it, or drag a corner to resize it. The arrow keys move it, **Shift** with an arrow moves
  further, and **Alt** with an arrow resizes it.
- Or type **X**, **Y** and **Size** in source pixels. The square stays square and inside the frame.
- **Full height** makes the square as tall as the frame. **Reset crop** goes back to the saved crop.
- **Grab new frame** refreshes the picture.

Select **Save source**. Rules that play the source use the new crop from their next start. You can come back to it
from the dashboard: while a stream source is showing, the hero picture carries an **Edit crop** link to this page.

### 3. Add the pop-up rule

1. Open **Rules**, select **Add rule**, and type a **Name**. Set **Plays** to the camera source from step 1.
2. Under **When**, choose **HA event**.
3. Pick the **Event or binary sensor** entity: your doorbell, or a detection entity.
4. For an `event.*` entity, **Event types** appears. Leave it empty for **Any type**, or pick the types to react
   to. Choose from the chips the entity reports, or type one and press Enter. A `binary_sensor.*` has no types: it
   fires when it turns `on`.
5. Set **Show for**, in seconds, from 10 to 600. The default is 30.
6. Select **Save rule**.

![The rule editor for a pop-up: the HA event trigger, a person event type, and the camera preview.](../../../assets/screenshots/t03-rule-event.png)

The line under the trigger reads back what you made, for example "Pops up for **30 s** each time **Front door smart
detection** reports **person**. Another one inside that time starts it over. It outranks Play now and every other rule."

How a pop-up behaves:

- **Each fire counts.** A second fire inside the window starts it over, so the camera stays up while events keep
  coming.
- **Not every change fires.** A move to or from `unavailable`, a move to `unknown`, or the first reading after a
  restart does not. A `binary_sensor` fires only when it turns `on` from a settled state.
- **It outranks everything.** A pop-up beats other rules, Rotate and Play now, wherever it sits in the list. A rule
  also has **Active hours** if you want a pop-up only at night.
- **Open windows live in memory.** Restarting HomeStage ends one.

## What you should see

- **Rules** lists the pop-up with the status **Waiting on event**, and the row reads like
  `Front door ring, 30 s → Front door camera`.
- The rule editor's preview shows the camera at its saved crop.
- When the entity fires, the camera appears on the HomeView for the **Show for** time, then the HomeView goes back
  to what was playing. There is no rendered card for this: the pop-up is the camera picture itself, cropped to the square in the preview.
  (The [overlay card](/homestage/reference/sources/), a progress panel drawn over a camera, is a different feature.)

If it does not appear, check that Home Assistant shows **Connected** in the rule's side panel, that **Entity now** shows a
state for your entity, and that for an event entity the type you chose is one it reports.

## Next

- [Rules](/homestage/reference/rules/): every trigger, active hours, take-over and rotate.
- [Sources](/homestage/reference/sources/): stream, card and Now Playing sources.
- [Home Assistant](/homestage/reference/home-assistant/): linking HomeStage to your instance.
- [Play now](/homestage/tutorials/08-play-now/): start a source by hand or from an automation.
