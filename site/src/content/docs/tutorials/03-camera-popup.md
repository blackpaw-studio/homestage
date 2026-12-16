---
title: Camera pop-up
description: Pop a camera up when the doorbell rings or someone is at the camera.
sidebar:
  order: 3
---

Draft: this page is being rewritten as a step-by-step tutorial.

## Draft (from README)

### Camera pop-up

An **event** trigger shows a source for a short time when something happens, then goes back to
whatever was playing. It watches a Home Assistant `event.*` entity (optionally only for chosen
`event_type` values, such as `person`) or a `binary_sensor.*` turning on. It needs Home Assistant.
The gallery has two ready-made versions, which add a camera source and the rule:

- **Doorbell.** Pick the camera and the doorbell entity.
- **Someone at the camera.** Pick the camera and its person-detection `event.*` entity.
