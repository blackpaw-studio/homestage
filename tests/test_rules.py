"""Rule and source model: wire shapes, field limits, slug ids."""

import pytest
from pydantic import TypeAdapter, ValidationError

from director.card.event_spec import event_spec
from director.ha import EntityData
from director.rules import (
    Card,
    HaEventTrigger,
    HaStateTrigger,
    Match,
    RulePatch,
    ScheduleTrigger,
    CardSource,
    CardSourcePatch,
    Source,
    SourcePatch,
    StreamSource,
    StreamSourcePatch,
    SunTrigger,
    WeatherTrigger,
    card_to_dict,
    slugify,
    source_to_dict,
)

SOURCE_PATCH = TypeAdapter(SourcePatch)
SOURCE = TypeAdapter(Source)

SUN = {"type": "sun", "event": "sunset", "start_offset_min": -45, "end_offset_min": 15}
SCHEDULE = {"type": "schedule", "days": ["mon", "fri"], "start": "22:00", "end": "02:00"}
HA = {"type": "ha_state", "entity_id": "binary_sensor.nursery_noise", "match": {"equals": "on"},
      "hold_after_min": 5, "max_min": None}


def rule(trigger: dict, **overrides) -> dict:
    return {"id": None, "name": "R", "enabled": True, "source_id": "camera", "trigger": trigger,
            "active_hours": None, **overrides}


@pytest.mark.parametrize(
    ("trigger", "kind"),
    [
        (SUN, SunTrigger),
        ({**SUN, "event": "golden_hour_morning", "start_offset_min": 0, "end_offset_min": 0}, SunTrigger),
        (SCHEDULE, ScheduleTrigger),
        (HA, HaStateTrigger),
        ({**HA, "match": {"above": 60}}, HaStateTrigger),
        ({**HA, "match": {"below": 12.5}, "max_min": 720}, HaStateTrigger),
    ],
)
def test_each_trigger_shape_parses(trigger, kind):
    parsed = RulePatch.model_validate(rule(trigger))
    assert isinstance(parsed.trigger, kind)


def test_ha_trigger_defaults_hold_after_to_five_minutes():
    trigger = {k: v for k, v in HA.items() if k not in ("hold_after_min", "max_min")}
    parsed = RulePatch.model_validate(rule(trigger)).trigger
    assert parsed.hold_after_min == 5 and parsed.max_min is None


def test_active_hours_parse():
    parsed = RulePatch.model_validate(rule(HA, active_hours={"start": "19:00", "end": "07:00"}))
    assert parsed.active_hours.start == "19:00"


def test_name_is_trimmed():
    assert RulePatch.model_validate(rule(SUN, name="  Golden hour ")).name == "Golden hour"


def bad_rule(**changes) -> dict:
    trigger = changes.pop("trigger", HA)
    return rule({**trigger, **changes.pop("t", {})}, **changes)


@pytest.mark.parametrize(
    "payload",
    [
        bad_rule(t={"match": {"equals": "on", "above": 3}}),  # two keys
        bad_rule(t={"match": {}}),
        bad_rule(t={"match": {"above": True}}),
        bad_rule(t={"match": {"above": "3"}}),
        bad_rule(t={"entity_id": "light"}),
        bad_rule(t={"entity_id": "Light.x"}),
        bad_rule(t={"entity_id": "a.b.c"}),
        bad_rule(trigger=SCHEDULE, t={"start": "24:00"}),
        bad_rule(trigger=SCHEDULE, t={"start": "7:5"}),
        bad_rule(trigger=SCHEDULE, t={"end": "07:60"}),
        bad_rule(trigger=SCHEDULE, t={"start": "02:00"}),  # start == end: empty
        bad_rule(trigger=SCHEDULE, t={"days": []}),
        bad_rule(trigger=SCHEDULE, t={"days": ["mon", "mon"]}),
        bad_rule(trigger=SCHEDULE, t={"days": ["monday"]}),
        bad_rule(trigger=SUN, t={"start_offset_min": -241}),
        bad_rule(trigger=SUN, t={"end_offset_min": 241}),
        bad_rule(trigger=SUN, t={"start_offset_min": 15, "end_offset_min": 15}),  # empty instant window
        bad_rule(trigger=SUN, t={"event": "noon"}),
        bad_rule(t={"hold_after_min": -1}),
        bad_rule(t={"hold_after_min": 121}),
        bad_rule(t={"max_min": 0}),
        bad_rule(t={"max_min": 721}),
        bad_rule(t={"expires": {"entity": "sensor.eta", "attribute": None, "after_min": -1}}),
        bad_rule(t={"expires": {"entity": "sensor.eta", "attribute": None, "after_min": 1441}}),
        bad_rule(t={"expires": {"entity": "sensor.eta", "attribute": None, "after_min": "5"}}),
        bad_rule(t={"expires": {"entity": "sensor.eta", "attribute": None, "after_min": 5.5}}),
        bad_rule(t={"expires": {"entity": "sensor.eta", "attribute": "", "after_min": 5}}),
        bad_rule(t={"expires": {"attribute": None, "after_min": 5}}),  # entity is required
        bad_rule(t={"expires": {"entity": "eta", "attribute": None, "after_min": 5}}),
        bad_rule(trigger={"type": "game", "team": "nyy"}),
        bad_rule(active_hours={"start": "19:00", "end": "19:00"}),
        bad_rule(name="   "),
        bad_rule(name="x" * 61),
        bad_rule(enabled="yes"),
        bad_rule(surprise=1),
    ],
)
def test_invalid_rules_are_rejected(payload):
    with pytest.raises(ValidationError):
        RulePatch.model_validate(payload)


@pytest.mark.parametrize("offset", [-240, 240])
def test_offsets_at_the_limit_are_accepted(offset):
    lo, hi = (offset, 240) if offset < 0 else (-240, offset)
    parsed = RulePatch.model_validate(rule({**SUN, "start_offset_min": lo, "end_offset_min": hi}))
    assert (parsed.trigger.start_offset_min, parsed.trigger.end_offset_min) == (lo, hi)


def test_golden_hour_accepts_an_inverted_offset_pair():
    """Golden hour is already an interval; offsets shift each edge, an empty result just never matches."""
    trigger = {**SUN, "event": "golden_hour_evening", "start_offset_min": 30, "end_offset_min": -30}
    assert RulePatch.model_validate(rule(trigger)).trigger.start_offset_min == 30


def test_source_patch_parses_crop_and_rejects_extra_keys():
    src = SOURCE_PATCH.validate_python({"id": None, "name": "Cam", "url": "rtsp://cam/x",
                                        "crop": {"x": 0, "y": 0, "size": 100}})
    assert src.crop.size == 100
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python({"id": None, "name": "Cam", "url": "rtsp://cam/x", "crop": None, "x": 1})


# ---- card sources -------------------------------------------------------------------------------

FIELD = {"label": "PIN", "entity_id": "sensor.order_pin", "attribute": None}
CARD = {"title": "Delivery", "fields": [FIELD], "highlight_field": 0, "image_entity": "image.courier",
        "map": {"tracker_entity": "device_tracker.courier"}}


def card_source(**card_overrides) -> dict:
    return {"id": None, "name": "Delivery", "kind": "card", "card": {**CARD, **card_overrides}}


def test_a_source_without_kind_parses_as_a_stream():
    src = SOURCE_PATCH.validate_python({"id": None, "name": "Cam", "url": "rtsp://cam/x", "crop": None})
    assert isinstance(src, StreamSourcePatch)
    assert src.kind == "stream"


def test_a_card_source_parses():
    src = SOURCE_PATCH.validate_python(card_source())
    assert isinstance(src, CardSourcePatch)
    assert src.card.fields[0].entity_id == "sensor.order_pin"
    assert src.card.map.tracker_entity == "device_tracker.courier"


def test_card_title_and_labels_are_trimmed():
    src = SOURCE_PATCH.validate_python(card_source(title="  Delivery ", fields=[{**FIELD, "label": " PIN "}]))
    assert (src.card.title, src.card.fields[0].label) == ("Delivery", "PIN")


@pytest.mark.parametrize("layout_extra", [
    {},
    {"layout": "progress", "progress": {"end": 0}},
])
def test_a_camera_entity_is_a_valid_card_image(layout_extra):
    src = SOURCE_PATCH.validate_python(card_source(image_entity="camera.printer", **layout_extra))
    assert src.card.image_entity == "camera.printer"


PROGRESS_CARD = {"layout": "progress", "progress": {"end": 0}, "image_entity": "camera.printer", "map": None,
                 "highlight_field": None}


def test_a_progress_card_takes_an_image_crop_of_the_stream_crop_shape():
    src = SOURCE_PATCH.validate_python(card_source(**PROGRESS_CARD, image_crop={"x": 20, "y": 10, "size": 600}))
    assert (src.card.image_crop.x, src.card.image_crop.y, src.card.image_crop.size) == (20, 10, 600)
    assert SOURCE_PATCH.validate_python(card_source(**PROGRESS_CARD)).card.image_crop is None


@pytest.mark.parametrize("overrides", [
    {**PROGRESS_CARD, "image_entity": None, "image_crop": {"x": 0, "y": 0, "size": 100}},  # nothing to crop
    {"image_crop": {"x": 0, "y": 0, "size": 100}},  # an info card draws its photo in a tile, uncropped
    {**PROGRESS_CARD, "image_crop": {"x": 0, "y": 0}},
    {**PROGRESS_CARD, "image_crop": {"x": 0, "y": 0, "size": 100, "w": 3}},
    {**PROGRESS_CARD, "image_crop": {"x": 0.5, "y": 0, "size": 100}},
])
def test_an_image_crop_needs_a_progress_card_with_an_image_and_the_crop_shape(overrides):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(card_source(**overrides))


def test_card_optional_parts_default_to_none():
    src = SOURCE_PATCH.validate_python({"id": None, "name": "D", "kind": "card", "card": {"title": "D"}})
    assert src.card.fields == () and src.card.highlight_field is None
    assert src.card.image_entity is None and src.card.map is None


@pytest.mark.parametrize(
    "payload",
    [
        {**card_source(), "url": "rtsp://cam/x"},
        {"id": None, "name": "Cam", "kind": "stream", "url": "rtsp://cam/x", "card": CARD},
        {"id": None, "name": "X", "kind": "poster", "url": "rtsp://cam/x"},
        card_source(fields=[FIELD] * 9),
        card_source(title="x" * 61),
        card_source(title="   "),
        card_source(fields=[{**FIELD, "label": "x" * 31}]),
        card_source(fields=[{**FIELD, "label": ""}]),
        card_source(highlight_field=1),
        card_source(highlight_field=-1),
        card_source(fields=[], highlight_field=0),
        card_source(image_entity="sensor.x"),
        card_source(image_entity="camera."),
        card_source(image_entity="Camera.Printer"),
        card_source(fields=[{**FIELD, "entity_id": "not-an-entity"}]),
        card_source(map={"tracker_entity": "Device.Courier"}),
        card_source(fields=[{**FIELD, "attribute": "Bad Name"}]),
        card_source(fields=[{**FIELD, "attribute": "x" * 65}]),
    ],
)
def test_invalid_card_sources_are_rejected(payload):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(payload)


# ---- delivery layout ---------------------------------------------------------------------------

DELIVERY = {"roles": {"status": 0, "eta": 1, "origin": 2, "pin": 3},
            "status_phases": {"in_the_works": "preparing", "out_for_delivery": "on_the_way",
                              "arriving_soon": "nearby", "dropoff_arrived": "at_door"}}
FOUR = [{**FIELD, "label": label} for label in ("Status", "ETA", "From", "PIN")]


def delivery_source(**overrides) -> dict:
    return card_source(**{"fields": FOUR, "highlight_field": None, "layout": "delivery", "delivery": DELIVERY,
                          **overrides})


def test_an_existing_card_loads_as_an_info_card():
    src = SOURCE_PATCH.validate_python(card_source())
    assert src.card.layout == "info" and src.card.delivery is None


def test_a_delivery_card_parses_its_roles_and_phases():
    card = SOURCE_PATCH.validate_python(delivery_source()).card
    assert card.layout == "delivery"
    assert (card.delivery.roles.status, card.delivery.roles.eta, card.delivery.roles.origin,
            card.delivery.roles.pin) == (0, 1, 2, 3)
    assert card.delivery.status_phases["arriving_soon"] == "nearby"


def test_picking_up_is_a_valid_status_phase():
    card = SOURCE_PATCH.validate_python(delivery_source(
        delivery={**DELIVERY, "status_phases": {"picking_up_order": "picking_up"}})).card
    assert card.delivery.status_phases == {"picking_up_order": "picking_up"}


def test_delivery_optional_roles_default_to_none():
    card = SOURCE_PATCH.validate_python(
        delivery_source(delivery={"roles": {"status": 0, "eta": 1}, "status_phases": {}})).card
    assert card.delivery.roles.origin is None and card.delivery.roles.pin is None


def test_a_delivery_card_serializes_its_layout_and_an_info_card_omits_it():
    card = SOURCE.validate_python({**delivery_source(), "id": "delivery"})
    out = source_to_dict(card)["card"]
    assert out["layout"] == "delivery"
    assert out["delivery"] == {**DELIVERY, "roles": DELIVERY["roles"]}
    assert "layout" not in source_to_dict(SOURCE.validate_python({**card_source(), "id": "d"}))["card"]


@pytest.mark.parametrize(
    "payload",
    [
        card_source(layout="delivery"),  # delivery block required
        card_source(delivery=DELIVERY, fields=FOUR),  # forbidden on an info card
        card_source(layout="poster"),
        delivery_source(delivery={**DELIVERY, "roles": {"status": 0, "eta": 4}}),
        delivery_source(delivery={**DELIVERY, "roles": {"status": -1, "eta": 1}}),
        delivery_source(delivery={**DELIVERY, "roles": {"status": 0, "eta": 1, "pin": 9}}),
        delivery_source(delivery={**DELIVERY, "roles": {"eta": 1}}),
        delivery_source(delivery={**DELIVERY, "roles": {"status": 0, "eta": 1, "extra": 2}}),
        delivery_source(delivery={**DELIVERY, "status_phases": {"delivered": "done"}}),
        delivery_source(delivery={**DELIVERY, "status_phases": {"": "nearby"}}),
    ],
)
def test_invalid_delivery_cards_are_rejected(payload):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(payload)


# ---- progress layout ---------------------------------------------------------------------------

PROGRESS = {"end": 0, "start": 1, "percent": 2, "details": [3, 4, 5]}
SIX = [{**FIELD, "label": label} for label in ("Done", "Started", "Progress", "Cycle", "Program", "Temp")]


def progress_source(**overrides) -> dict:
    return card_source(**{"fields": SIX, "highlight_field": None, "layout": "progress", "progress": PROGRESS,
                          **overrides})


def test_a_progress_card_parses_its_roles():
    card = SOURCE_PATCH.validate_python(progress_source()).card
    assert card.layout == "progress" and card.delivery is None
    assert (card.progress.end, card.progress.start, card.progress.percent, card.progress.details) == (0, 1, 2, (3, 4, 5))


def test_progress_optional_roles_default_to_none_and_no_details():
    card = SOURCE_PATCH.validate_python(progress_source(progress={"end": 0})).card
    assert card.progress.start is None and card.progress.percent is None and card.progress.details == ()


def test_an_info_card_loads_without_progress_roles():
    assert SOURCE_PATCH.validate_python(card_source()).card.progress is None


@pytest.mark.parametrize(
    "payload",
    [
        card_source(layout="progress"),  # roles required
        card_source(progress=PROGRESS, fields=SIX),  # forbidden on an info card
        delivery_source(progress=PROGRESS),  # forbidden on a delivery card
        progress_source(delivery=DELIVERY),  # delivery roles forbidden on a progress card
        progress_source(progress={"end": 6}),  # out of range
        progress_source(progress={"end": -1}),
        progress_source(progress={"end": 0, "start": 9}),
        progress_source(progress={"end": 0, "percent": 6}),
        progress_source(progress={"end": 0, "details": [1, 6]}),
        progress_source(progress={"end": 0, "details": [1, 2, 3, 4]}),  # at most 3
        progress_source(progress={"end": 0, "details": [1, 1]}),  # no duplicates
        progress_source(progress={"start": 1}),  # end is required
        progress_source(progress={"end": 0, "extra": 1}),
    ],
)
def test_invalid_progress_cards_are_rejected(payload):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(payload)


def test_a_field_may_hold_the_end_role_and_appear_in_details():
    card = SOURCE_PATCH.validate_python(progress_source(progress={"end": 0, "details": [0, 3]})).card
    assert card.progress.details == (0, 3)


def test_card_serialization_keeps_only_the_active_layouts_block():
    progress = source_to_dict(SOURCE.validate_python({**progress_source(), "id": "washer"}))["card"]
    assert progress["layout"] == "progress" and "delivery" not in progress
    assert progress["progress"] == {"end": 0, "start": 1, "percent": 2, "details": [3, 4, 5]}
    delivery = source_to_dict(SOURCE.validate_python({**delivery_source(), "id": "d"}))["card"]
    assert "progress" not in delivery and delivery["layout"] == "delivery"
    info = source_to_dict(SOURCE.validate_python({**card_source(), "id": "d"}))["card"]
    assert info == CARD


def test_saved_sources_parse_by_kind_and_serialize_with_it():
    stream = SOURCE.validate_python({"id": "cam", "name": "Cam", "url": "rtsp://cam/x", "crop": None})
    card = SOURCE.validate_python({**card_source(), "id": "delivery"})
    assert isinstance(stream, StreamSource) and isinstance(card, CardSource)
    assert source_to_dict(stream) == {"id": "cam", "name": "Cam", "kind": "stream", "url": "rtsp://cam/x",
                                      "crop": None}
    assert source_to_dict(card) == {"id": "delivery", "name": "Delivery", "kind": "card", "card": CARD}


@pytest.mark.parametrize(
    ("name", "taken", "expected"),
    [
        ("Camera", set(), "camera"),
        ("Camera", {"camera"}, "camera-2"),
        ("Camera", {"camera", "camera-2"}, "camera-3"),
        ("  Nursery's Cam!! ", set(), "nursery-s-cam"),
        ("Café → Bridge", set(), "caf-bridge"),
        ("!!!", set(), "item"),
        ("!!!", {"item"}, "item-2"),
    ],
)
def test_slugify_suffixes_collisions(name, taken, expected):
    assert slugify(name, frozenset(taken)) == expected


def test_slugify_caps_the_length():
    assert len(slugify("x" * 200, frozenset())) <= 40


# ---- Now Playing -----------------------------------------------------------------------------

NP = {"type": "now_playing", "device_id": "living-room", "apps": ["com.apple.TVWatchList", "com.netflix.Netflix"],
      "hold_after_min": 5, "max_min": None}
NP_SOURCE = {"id": "tv-now", "name": "TV now", "kind": "now_playing", "now_playing": {"device_id": "living-room"}}


def test_a_now_playing_trigger_parses_and_round_trips():
    from director.rules import NowPlayingTrigger, trigger_to_dict

    parsed = RulePatch.model_validate(rule(NP))
    assert isinstance(parsed.trigger, NowPlayingTrigger)
    assert parsed.trigger.apps == ("com.apple.TVWatchList", "com.netflix.Netflix")
    assert trigger_to_dict(parsed.trigger) == NP


def test_a_now_playing_trigger_defaults_to_any_app_and_five_minutes():
    parsed = RulePatch.model_validate(rule({"type": "now_playing", "device_id": "den"}))
    assert parsed.trigger.apps == () and parsed.trigger.hold_after_min == 5 and parsed.trigger.max_min is None


@pytest.mark.parametrize(
    "trigger",
    [
        {**NP, "apps": [f"com.example.app{i}" for i in range(51)]},
        {**NP, "apps": ["com.netflix.Netflix", "com.netflix.Netflix"]},
        {**NP, "apps": ["com.bad app"]},
        {**NP, "apps": [".leading.dot"]},
        {**NP, "apps": ["x" * 256]},
        {**NP, "hold_after_min": 121},
        {**NP, "hold_after_min": -1},
        {**NP, "max_min": 0},
        {**NP, "device_id": "Living Room"},
        {**NP, "extra": 1},
    ],
)
def test_invalid_now_playing_triggers_are_rejected(trigger):
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule(trigger))


def test_fifty_apps_is_the_limit():
    parsed = RulePatch.model_validate(rule({**NP, "apps": [f"com.example.app{i}" for i in range(50)]}))
    assert len(parsed.trigger.apps) == 50


def test_a_now_playing_source_parses_and_round_trips():
    from director.rules import NowPlayingSource, NowPlayingSourcePatch

    saved = SOURCE.validate_python(NP_SOURCE)
    assert isinstance(saved, NowPlayingSource) and saved.now_playing.device_id == "living-room"
    assert source_to_dict(saved) == NP_SOURCE
    patch = SOURCE_PATCH.validate_python({**NP_SOURCE, "id": None})
    assert isinstance(patch, NowPlayingSourcePatch)


@pytest.mark.parametrize(
    "payload",
    [
        {**NP_SOURCE, "url": "rtsp://cam"},
        {**NP_SOURCE, "crop": {"x": 0, "y": 0, "size": 10}},
        {**NP_SOURCE, "now_playing": {}},
        {**NP_SOURCE, "now_playing": {"device_id": "Den TV"}},
        {k: v for k, v in NP_SOURCE.items() if k != "now_playing"},
    ],
)
def test_invalid_now_playing_sources_are_rejected(payload):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(payload)


# ---- Now Playing from a Home Assistant media player -----------------------------------------

HA_NP = {"type": "now_playing", "entity_id": "media_player.kitchen_speaker", "apps": ["Apple Music"],
         "hold_after_min": 5, "max_min": None}
HA_NP_SOURCE = {"id": "kitchen-now", "name": "Kitchen now", "kind": "now_playing",
                "now_playing": {"entity_id": "media_player.kitchen_speaker"}}


def test_an_apple_tv_trigger_and_source_serialize_byte_identically():
    import json

    from director.rules import trigger_to_dict

    parsed = RulePatch.model_validate(rule(NP))
    assert json.dumps(trigger_to_dict(parsed.trigger)) == json.dumps(NP)
    assert json.dumps(source_to_dict(SOURCE.validate_python(NP_SOURCE))) == json.dumps(NP_SOURCE)


def test_an_ha_trigger_and_source_parse_and_round_trip_with_only_their_key():
    from director.rules import trigger_to_dict

    parsed = RulePatch.model_validate(rule(HA_NP))
    assert parsed.trigger.key == "media_player.kitchen_speaker" and parsed.trigger.device_id is None
    assert trigger_to_dict(parsed.trigger) == HA_NP
    saved = SOURCE.validate_python(HA_NP_SOURCE)
    assert saved.now_playing.key == "media_player.kitchen_speaker"
    assert source_to_dict(saved) == HA_NP_SOURCE
    assert RulePatch.model_validate(rule(NP)).trigger.key == "living-room"


@pytest.mark.parametrize("np", [{"device_id": "den", "entity_id": "media_player.den"}, {}])
def test_a_now_playing_source_needs_exactly_one_of_device_and_entity(np):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python({**HA_NP_SOURCE, "id": None, "now_playing": np})


@pytest.mark.parametrize("keys", [{"device_id": "den", "entity_id": "media_player.den"}, {}])
def test_a_now_playing_trigger_needs_exactly_one_of_device_and_entity(keys):
    trigger = {k: v for k, v in HA_NP.items() if k != "entity_id"}
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule({**trigger, **keys}))


@pytest.mark.parametrize("entity_id", ["light.x", "media_player.X", "media_player.a/../b", "media_player.",
                                       "media_player.a b", "media_player." + "a" * 250, 7])
def test_bad_media_player_ids_are_rejected(entity_id):
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule({**HA_NP, "entity_id": entity_id}))
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python({**HA_NP_SOURCE, "now_playing": {"entity_id": entity_id}})


def test_an_ha_trigger_takes_app_names_but_an_apple_tv_trigger_still_takes_bundle_ids_only():
    assert RulePatch.model_validate(rule(HA_NP)).trigger.apps == ("Apple Music",)
    with pytest.raises(ValidationError) as exc:
        RulePatch.model_validate(rule({**NP, "apps": ["com.netflix.Netflix", "Apple Music"]}))
    [err] = exc.value.errors()
    assert err["loc"][-2:] == ("apps", 1) and err["type"] == "string_pattern_mismatch"


@pytest.mark.parametrize("apps", [["a\nb"], [""], ["x" * 65], ["Spotify", "Spotify"],
                                  [f"App {i}" for i in range(51)]])
def test_ha_trigger_app_names_are_bounded_printable_and_unique(apps):
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule({**HA_NP, "apps": apps}))


# ---- stream sources: a camera entity and an overlay card -------------------------------------

OVERLAY_CARD = {"title": "Print", "fields": [{"label": "Done", "entity_id": "sensor.print_end", "attribute": None}],
                "layout": "progress", "progress": {"end": 0}}


def stream(**fields) -> dict:
    return {"id": None, "name": "Printer", "kind": "stream", "crop": None, **fields}


def test_a_stream_takes_a_camera_entity_instead_of_a_url():
    src = SOURCE_PATCH.validate_python(stream(camera_entity="camera.printer"))
    assert isinstance(src, StreamSourcePatch)
    assert (src.url, src.camera_entity, src.overlay) == (None, "camera.printer", None)


def test_a_stream_takes_a_progress_overlay_card():
    src = SOURCE_PATCH.validate_python(stream(camera_entity="camera.printer", overlay={"card": OVERLAY_CARD}))
    assert src.overlay.card.layout == "progress" and src.overlay.card.title == "Print"


@pytest.mark.parametrize("fields", [
    {"url": "rtsp://cam/x", "camera_entity": "camera.printer"},  # both
    {},  # neither
    {"url": None, "camera_entity": None},
    {"camera_entity": "image.printer"},  # not a camera
    {"camera_entity": "camera.Printer"},
    {"url": "rtsp://cam/x", "overlay": {"card": {**OVERLAY_CARD, "layout": "info", "progress": None}}},
    {"url": "rtsp://cam/x", "overlay": {"card": {"title": "D", "layout": "delivery",
                                                 "fields": OVERLAY_CARD["fields"] * 2,
                                                 "delivery": {"roles": {"status": 0, "eta": 1}}}}},
    {"url": "rtsp://cam/x", "overlay": {}},
    {"url": "rtsp://cam/x", "overlay": {"card": OVERLAY_CARD, "extra": 1}},
])
def test_a_stream_needs_exactly_one_video_and_a_progress_overlay(fields):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(stream(**fields))
    with pytest.raises(ValidationError):
        SOURCE.validate_python({**stream(**fields), "id": "printer"})


def test_a_camera_stream_with_an_overlay_serializes_only_what_is_set():
    saved = SOURCE.validate_python({**stream(camera_entity="camera.printer", overlay={"card": OVERLAY_CARD}),
                                    "id": "printer"})
    data = source_to_dict(saved)
    assert "url" not in data
    assert data["camera_entity"] == "camera.printer"
    assert data["overlay"]["card"]["layout"] == "progress" and data["overlay"]["card"]["title"] == "Print"
    assert SOURCE.validate_python(data) == saved


def test_a_url_stream_without_an_overlay_keeps_its_exact_shape():
    saved = SOURCE.validate_python({"id": "cam", "name": "Cam", "url": "rtsp://cam/x",
                                    "crop": {"x": 0, "y": 0, "w": 720, "h": 720}})
    assert source_to_dict(saved) == {"id": "cam", "name": "Cam", "kind": "stream", "url": "rtsp://cam/x",
                                     "crop": {"x": 0, "y": 0, "size": 720}}


# ---- rule mode ------------------------------------------------------------------------------


def test_a_rule_mode_defaults_to_takeover_and_a_takeover_dict_has_no_mode_key():
    from director.rules import Rule, rule_to_dict

    patch = RulePatch.model_validate(rule(SUN))
    assert patch.mode == "takeover"
    saved = Rule(id="r", **patch.model_dump(exclude={"id"}, round_trip=True))
    assert "mode" not in rule_to_dict(saved)


def test_a_rotate_rule_round_trips_its_mode():
    from director.rules import Rule, rule_to_dict

    patch = RulePatch.model_validate(rule(SUN, mode="rotate"))
    saved = Rule(id="r", **patch.model_dump(exclude={"id"}, round_trip=True))
    assert saved.mode == "rotate" and rule_to_dict(saved)["mode"] == "rotate"


@pytest.mark.parametrize("mode", ["x", "", 1, None])
def test_an_unknown_rule_mode_is_rejected(mode):
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule(SUN, mode=mode))


# ---- the header clock toggle --------------------------------------------------------------------

STREAM_SOURCE = {"id": "cam", "name": "Cam", "url": "rtsp://cam/x", "crop": None}
CARD_SOURCE = {**card_source(), "id": "delivery"}
SOURCES_BY_KIND = {"stream": STREAM_SOURCE, "card": CARD_SOURCE, "now_playing": NP_SOURCE}


@pytest.mark.parametrize("kind", SOURCES_BY_KIND)
def test_an_absent_clock_field_reads_as_true_on_sources_and_patches(kind):
    raw = SOURCES_BY_KIND[kind]
    assert SOURCE.validate_python(raw).clock is True
    assert SOURCE_PATCH.validate_python({k: v for k, v in raw.items() if k != "id"}).clock is True


@pytest.mark.parametrize("kind", SOURCES_BY_KIND)
def test_clock_false_survives_a_patch_a_saved_source_and_a_reload(kind):
    raw = {**SOURCES_BY_KIND[kind], "clock": False}
    patch = SOURCE_PATCH.validate_python(raw)
    assert patch.clock is False
    saved = SOURCE.validate_python({**patch.model_dump(exclude_none=True, round_trip=True), "id": raw["id"]})
    assert saved.clock is False
    assert SOURCE.validate_python(source_to_dict(saved)).clock is False


@pytest.mark.parametrize("kind", SOURCES_BY_KIND)
def test_a_default_clock_is_left_out_of_the_saved_shape(kind):
    assert "clock" not in source_to_dict(SOURCE.validate_python(SOURCES_BY_KIND[kind]))
    assert source_to_dict(SOURCE.validate_python({**SOURCES_BY_KIND[kind], "clock": False}))["clock"] is False


def test_a_clock_that_is_not_a_boolean_is_rejected():
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python({**CARD_SOURCE, "clock": "no"})


# ---- per-source header position -----------------------------------------------------------------

def test_an_absent_header_position_reads_as_top():
    assert SOURCE.validate_python(STREAM_SOURCE).header_position == "top"
    assert SOURCE_PATCH.validate_python({k: v for k, v in STREAM_SOURCE.items() if k != "id"}).header_position == "top"


def test_a_bottom_header_position_survives_a_patch_a_saved_source_and_a_reload():
    raw = {**STREAM_SOURCE, "header_position": "bottom"}
    patch = SOURCE_PATCH.validate_python(raw)
    assert patch.header_position == "bottom"
    saved = SOURCE.validate_python({**patch.model_dump(exclude_none=True, round_trip=True), "id": raw["id"]})
    assert saved.header_position == "bottom"
    assert source_to_dict(saved)["header_position"] == "bottom"
    assert SOURCE.validate_python(source_to_dict(saved)).header_position == "bottom"


def test_a_top_header_position_is_left_out_of_the_saved_shape():
    assert "header_position" not in source_to_dict(SOURCE.validate_python(STREAM_SOURCE))
    assert "header_position" not in source_to_dict(SOURCE.validate_python({**STREAM_SOURCE, "header_position": "top"}))


@pytest.mark.parametrize("value", ["left", "", None, 1])
def test_a_bad_header_position_is_rejected(value):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python({**STREAM_SOURCE, "header_position": value})


@pytest.mark.parametrize("kind", ["card", "now_playing"])
def test_only_stream_sources_take_a_header_position(kind):
    with pytest.raises(ValidationError):
        SOURCE.validate_python({**SOURCES_BY_KIND[kind], "header_position": "bottom"})
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python({k: v for k, v in SOURCES_BY_KIND[kind].items() if k != "id"} | {"header_position": "bottom"})


def test_a_bottom_header_cannot_share_a_stream_with_an_overlay():
    overlay = {"card": {**card_source()["card"], "layout": "progress"}}
    with pytest.raises(ValidationError, match="overlay"):
        SOURCE.validate_python({**STREAM_SOURCE, "header_position": "bottom", "overlay": overlay})


# ---- weather trigger ------------------------------------------------------------------------

ALERT = {"type": "weather", "condition": "alert", "min_severity": "extreme", "hold_after_min": 10, "max_min": 90}
RAIN_WITHIN = {"type": "weather", "condition": "rain_within", "within_min": 45, "hold_after_min": 0, "max_min": None}
RAINING = {"type": "weather", "condition": "raining", "hold_after_min": 5, "max_min": None}


@pytest.mark.parametrize("trigger", [ALERT, RAIN_WITHIN, RAINING])
def test_a_weather_trigger_parses_and_round_trips_with_only_its_own_fields(trigger):
    from director.rules import Rule, rule_to_dict

    patch = RulePatch.model_validate(rule(trigger))
    assert isinstance(patch.trigger, WeatherTrigger)
    saved = Rule(id="r", **patch.model_dump(exclude={"id"}, round_trip=True))
    assert rule_to_dict(saved)["trigger"] == trigger


def test_each_condition_fills_in_only_the_default_it_uses():
    alert = RulePatch.model_validate(rule({"type": "weather", "condition": "alert"})).trigger
    within = RulePatch.model_validate(rule({"type": "weather", "condition": "rain_within"})).trigger
    raining = RulePatch.model_validate(rule({"type": "weather", "condition": "raining"})).trigger
    assert (alert.min_severity, alert.within_min) == ("severe", None)
    assert (within.min_severity, within.within_min) == (None, 30)
    assert (raining.min_severity, raining.within_min) == (None, None)
    assert alert.hold_after_min == 5 and alert.max_min is None


@pytest.mark.parametrize("omitted, explicit", [
    ({"type": "weather", "condition": "alert"},
     {"type": "weather", "condition": "alert", "min_severity": "severe", "hold_after_min": 5, "max_min": None}),
    ({"type": "weather", "condition": "rain_within"},
     {"type": "weather", "condition": "rain_within", "within_min": 30, "hold_after_min": 5}),
])
def test_the_omitted_and_the_explicit_form_are_the_same_trigger_so_they_share_a_history_key(omitted, explicit):
    a = RulePatch.model_validate(rule(omitted)).trigger
    b = RulePatch.model_validate(rule(explicit)).trigger
    assert a == b and hash(a) == hash(b)


@pytest.mark.parametrize(
    ("trigger", "field"),
    [
        ({**ALERT, "within_min": 30}, "within_min"),
        ({**RAINING, "min_severity": "severe"}, "min_severity"),
        ({**RAINING, "within_min": 30}, "within_min"),
        ({**RAIN_WITHIN, "min_severity": "severe"}, "min_severity"),
        ({**RAIN_WITHIN, "within_min": 4}, "within_min"),
        ({**RAIN_WITHIN, "within_min": 61}, "within_min"),
        ({**RAIN_WITHIN, "within_min": 30.0}, "within_min"),
        ({**ALERT, "min_severity": "minor"}, "min_severity"),
        ({**ALERT, "min_severity": "Severe"}, "min_severity"),
        ({**ALERT, "hold_after_min": 121}, "hold_after_min"),
        ({**ALERT, "hold_after_min": -1}, "hold_after_min"),
        ({**ALERT, "max_min": 0}, "max_min"),
        ({**ALERT, "max_min": 721}, "max_min"),
        ({"type": "weather", "condition": "snowing"}, "condition"),
        ({"type": "weather"}, "condition"),
        ({**ALERT, "extra": 1}, "extra"),
    ],
)
def test_invalid_weather_triggers_are_rejected_at_the_offending_field(trigger, field):
    with pytest.raises(ValidationError) as exc:
        RulePatch.model_validate(rule(trigger))
    assert any(err["loc"][-1] == field for err in exc.value.errors()), exc.value.errors()


@pytest.mark.parametrize("within", [5, 60])
def test_the_rain_window_bounds_are_inclusive(within):
    assert RulePatch.model_validate(rule({**RAIN_WITHIN, "within_min": within})).trigger.within_min == within


# ---- sports trigger -----------------------------------------------------------------------------------

SPORTS = {"type": "sports", "team": "sports.nba_18"}


def test_a_sports_trigger_parses_and_round_trips():
    from director.rules import SportsTrigger, trigger_to_dict

    parsed = RulePatch.model_validate(rule(SPORTS)).trigger
    assert isinstance(parsed, SportsTrigger)
    assert trigger_to_dict(parsed) == SPORTS


def test_a_sports_trigger_never_holds_after_the_game():
    """Hold 0 and no cap: the held-trigger path ends the activation the moment the game stops being live."""
    from director.rules import SportsTrigger

    trigger = SportsTrigger(type="sports", team="sports.nba_18")
    assert (trigger.hold_after_min, trigger.max_min) == (0, None)


@pytest.mark.parametrize("team", ["sports.xfl_1", "sports.nba_", "sports.nba_0", "weather.rain", "nba_18", ""])
def test_a_sports_trigger_needs_a_built_in_team_id(team):
    with pytest.raises(ValidationError) as caught:
        RulePatch.model_validate(rule({"type": "sports", "team": team}))
    assert caught.value.errors()[0]["loc"] == ("trigger", "sports", "team")
    assert "sports.<nba|nfl|mlb|nhl|wnba>_<ESPN team id>" in str(caught.value)


def test_a_sports_trigger_rejects_extra_keys():
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule({**SPORTS, "hold_after_min": 5}))


# ---- ha_event trigger ---------------------------------------------------------------------------------

HA_EVENT = {"type": "ha_event", "entity_id": "event.doorbell", "event_types": ["ring"], "show_for_s": 30}


def ha_event(**changes) -> dict:
    return {**HA_EVENT, **changes}


def test_an_ha_event_trigger_parses_and_round_trips():
    from director.rules import trigger_to_dict

    parsed = RulePatch.model_validate(rule(HA_EVENT)).trigger
    assert isinstance(parsed, HaEventTrigger)
    assert trigger_to_dict(parsed) == HA_EVENT


def test_an_ha_event_trigger_defaults_to_every_type_and_thirty_seconds():
    from director.rules import trigger_to_dict

    parsed = RulePatch.model_validate(rule({"type": "ha_event", "entity_id": "binary_sensor.motion"})).trigger
    assert parsed.event_types is None and parsed.show_for_s == 30
    assert trigger_to_dict(parsed)["event_types"] is None


@pytest.mark.parametrize("show_for_s", [10, 600])
def test_show_for_bounds_are_accepted(show_for_s):
    assert RulePatch.model_validate(rule(ha_event(show_for_s=show_for_s))).trigger.show_for_s == show_for_s


@pytest.mark.parametrize("changes", [
    {"show_for_s": 9},
    {"show_for_s": 601},
    {"show_for_s": 30.0},
    {"show_for_s": True},
    {"entity_id": "sensor.x"},
    {"entity_id": "camera.door"},
    {"entity_id": "binary_sensor.motion", "event_types": ["person"]},
    {"event_types": []},
    {"event_types": [str(n) for n in range(17)]},
    {"event_types": ["x" * 41]},
    {"event_types": [""]},
    {"event_types": ["  "]},
], ids=lambda c: str(c)[:40])
def test_invalid_ha_event_triggers_are_rejected(changes):
    with pytest.raises(ValidationError):
        RulePatch.model_validate(rule(ha_event(**changes)))


def test_sixteen_event_types_of_forty_characters_are_accepted():
    types = [f"{n:02}" + "x" * 38 for n in range(16)]
    assert len(RulePatch.model_validate(rule(ha_event(event_types=types))).trigger.event_types) == 16


def entity(state: str, **attrs) -> EntityData:
    return EntityData(state, attrs)


def trigger(**changes) -> HaEventTrigger:
    return RulePatch.model_validate(rule(ha_event(**changes))).trigger


def test_an_event_entity_fires_on_a_new_timestamp():
    t = trigger(event_types=None)
    assert t.fires(entity("2026-12-15T10:00:00", event_type="ring"), entity("2026-12-15T10:05:00", event_type="ring"))


def test_an_event_type_outside_the_filter_does_not_fire():
    t = trigger(event_types=["person"])
    assert not t.fires(entity("2026-12-15T10:00:00"), entity("2026-12-15T10:05:00", event_type="vehicle"))
    assert t.fires(entity("2026-12-15T10:00:00"), entity("2026-12-15T10:05:00", event_type="person"))


@pytest.mark.parametrize(("before", "after"), [
    (None, entity("on")),
    (entity("unavailable"), entity("on")),
    (entity("unknown"), entity("on")),
    (entity("on"), entity("unavailable")),
])
def test_startup_and_unavailable_transitions_do_not_fire(before, after):
    assert not trigger(entity_id="binary_sensor.motion", event_types=None).fires(before, after)


def test_a_binary_sensor_fires_only_on_a_transition_to_on():
    t = trigger(entity_id="binary_sensor.motion", event_types=None)
    assert t.fires(entity("off"), entity("on"))
    assert not t.fires(entity("on"), entity("off"))
    assert not t.fires(entity("on"), entity("on"))


def test_an_event_entity_fires_on_its_first_event_after_unknown():
    assert trigger(event_types=None).fires(entity("unknown"), entity("2026-12-15T10:05:00", event_type="ring"))


def test_a_filtered_event_entity_respects_the_filter_when_leaving_unknown():
    t = trigger(event_types=["person"])
    assert t.fires(entity("unknown"), entity("2026-12-15T10:05:00", event_type="person"))
    assert not t.fires(entity("unknown"), entity("2026-12-15T10:05:00", event_type="vehicle"))


def test_an_event_entity_does_not_fire_leaving_unavailable_or_going_unknown():
    t = trigger(event_types=None)
    assert not t.fires(entity("unavailable"), entity("2026-12-15T10:05:00", event_type="ring"))
    assert not t.fires(entity("2026-12-15T10:00:00"), entity("unknown"))


def test_a_binary_sensor_does_not_fire_from_unknown_to_on():
    assert not trigger(entity_id="binary_sensor.motion", event_types=None).fires(entity("unknown"), entity("on"))


# --- ha_state any_of ---------------------------------------------------------------------------

def test_any_of_accepts_sixteen_values_of_sixty_four_characters():
    values = [f"{i:02d}" + "x" * 62 for i in range(16)]
    assert Match.model_validate({"any_of": values}).any_of == tuple(values)


@pytest.mark.parametrize(
    "match",
    [
        {"any_of": []},
        {"any_of": [f"s{i}" for i in range(17)]},
        {"any_of": [""]},
        {"any_of": ["x" * 65]},
        {"any_of": [3]},
        {"any_of": "out_for_delivery"},
        {"any_of": ["a"], "equals": "a"},
        {"any_of": ["a"], "above": 1},
        {"any_of": ["a"], "below": 1},
    ],
)
def test_invalid_any_of_matches_are_rejected(match):
    with pytest.raises(ValidationError):
        Match.model_validate(match)


def test_any_of_matches_a_listed_state_only():
    match = Match.model_validate({"any_of": ["out_for_delivery", "arriving_soon"]})
    assert match.matches("arriving_soon")
    assert not match.matches("delivered")
    assert not match.matches(None)


def test_an_any_of_trigger_round_trips_as_a_list():
    t = HaStateTrigger.model_validate({**HA, "match": {"any_of": ["a", "b"]}})
    assert t.match.to_dict() == {"any_of": ["a", "b"]}
    assert hash(t)  # frozen and hashable: advance_held keys a dict by the trigger


EXPIRES = {"entity": "sensor.order_eta", "attribute": "eta", "after_min": 5}


def test_an_expires_trigger_round_trips():
    from director.rules import trigger_to_dict

    parsed = RulePatch.model_validate(rule({**HA, "expires": EXPIRES})).trigger
    assert trigger_to_dict(parsed)["expires"] == EXPIRES
    assert hash(parsed)  # keys advance_held's dict


def test_expires_is_left_out_when_unset():
    from director.rules import trigger_to_dict

    parsed = RulePatch.model_validate(rule(HA)).trigger
    assert parsed.expires is None and "expires" not in trigger_to_dict(parsed)


@pytest.mark.parametrize("after_min", [0, 1440])
def test_expires_accepts_its_limits(after_min):
    parsed = RulePatch.model_validate(rule({**HA, "expires": {**EXPIRES, "after_min": after_min}})).trigger
    assert parsed.expires.after_min == after_min


# ---- agenda layout -----------------------------------------------------------------------------


def agenda_source(**overrides) -> dict:
    return card_source(**{"fields": (), "highlight_field": None, "layout": "agenda", **overrides})


def test_an_agenda_card_takes_no_role_blocks_and_serializes_only_its_layout():
    card = SOURCE_PATCH.validate_python(agenda_source()).card
    assert card.layout == "agenda" and card.delivery is None and card.progress is None
    out = source_to_dict(SOURCE.validate_python({**agenda_source(), "id": "agenda"}))["card"]
    assert out["layout"] == "agenda" and "delivery" not in out and "progress" not in out


@pytest.mark.parametrize("extra", [{"progress": {"end": 0}}, {"delivery": DELIVERY},
                                   {"image_entity": "camera.printer", "image_crop": {"x": 0, "y": 0, "size": 100}}])
def test_an_agenda_card_rejects_other_layouts_blocks_and_an_image_crop(extra):
    with pytest.raises(ValidationError):
        SOURCE_PATCH.validate_python(agenda_source(**extra))


def test_an_agenda_card_reads_agenda_today_and_no_fields():
    from director.settings import card_entities

    card = SOURCE_PATCH.validate_python(agenda_source()).card
    assert card_entities(card) == ("agenda.today",)


# ---- event cards --------------------------------------------------------------------------------

EVENT = {"type": "birthday", "name": "Robin", "age": 7, "player": {"entity_id": "media_player.den"}}


def event_source(**event_overrides) -> dict:
    card = {"title": "Robin's birthday", "layout": "event", "event": {**EVENT, **event_overrides}}
    return {"id": None, "name": "Party", "kind": "card", "card": card}


@pytest.mark.parametrize("player", [{"entity_id": "media_player.den"}, {"device_id": "den"}])
def test_an_event_card_round_trips_with_either_kind_of_player(player):
    card = SOURCE_PATCH.validate_python(event_source(player=player)).card
    saved = card_to_dict(card)
    assert saved["event"] == {**EVENT, "player": player}
    assert Card.model_validate(saved) == card


def test_an_event_cards_messages_round_trip_with_their_whitespace_collapsed():
    messages = ["  Cake  is\tserved at three. ", "R" * 100, "“Robin’s” 2nd cake: 4.5 slices"]
    card = SOURCE_PATCH.validate_python(event_source(messages=messages)).card
    saved = card_to_dict(card)
    assert saved["event"] == {**EVENT, "messages": ["Cake is served at three.", *messages[1:]]}
    assert Card.model_validate(saved) == card


@pytest.mark.parametrize("no_messages", [{}, {"messages": []}])
def test_an_event_card_without_messages_keeps_its_saved_shape(no_messages):
    assert card_to_dict(SOURCE_PATCH.validate_python(event_source(**no_messages)).card)["event"] == EVENT


@pytest.mark.parametrize("bad,message", [
    ("  ", "blank"), ("R" * 101, "100 characters"), ("Ca\x00ke", "hidden characters"), (7, "string"),
])
def test_a_bad_message_is_reported_at_its_place_in_the_list(bad, message):
    with pytest.raises(ValidationError) as caught:
        SOURCE_PATCH.validate_python(event_source(messages=["Cake.", bad]))
    error = caught.value.errors()[0]
    assert error["loc"][-2:] == ("messages", 1) and message in error["msg"]


def test_the_renderer_gets_an_event_cards_messages():
    card = SOURCE_PATCH.validate_python(event_source(messages=["Cake.", "Games."])).card
    assert event_spec(card).messages == ("Cake.", "Games.")


def test_an_unset_age_and_player_are_left_out_and_the_name_is_trimmed():
    card = SOURCE_PATCH.validate_python(event_source(name="  Robin ", age=None, player=None)).card
    assert card_to_dict(card)["event"] == {"type": "birthday", "name": "Robin"}


@pytest.mark.parametrize("field,value,message", [
    ("age", 0, "whole number from 1 to 120"),
    ("age", 121, "whole number from 1 to 120"),
    ("age", "2", "whole number from 1 to 120"),
    ("age", True, "whole number from 1 to 120"),
    ("name", "   ", "type a name"),
    ("name", "R" * 25, "24 characters"),
    ("name", "Ro\nbin", "hidden characters"),
    ("type", "wedding", "birthday"),
    ("player", {}, "exactly one"),
    ("messages", "Cake at three.", "tuple"),
    ("messages", ["Cake."] * 41, "at most 40"),
])
def test_bad_event_values_are_rejected_in_plain_words(field, value, message):
    with pytest.raises(ValidationError) as caught:
        SOURCE_PATCH.validate_python(event_source(**{field: value}))
    error = caught.value.errors()[0]
    assert field in error["loc"] and message in error["msg"]


@pytest.mark.parametrize("card", [
    {"title": "Party", "layout": "event"},
    {"title": "Party", "event": EVENT},
    {"title": "Party", "layout": "agenda", "event": EVENT},
])
def test_the_event_block_belongs_to_the_event_layout_only(card):
    with pytest.raises(ValidationError):
        Card.model_validate(card)


def test_an_info_cards_saved_shape_has_no_event_key():
    assert "event" not in card_to_dict(Card.model_validate(CARD))


@pytest.mark.parametrize("name", ["Robin\u00a0Lee", "Robin \U0001f469\u200d\U0001f680"])
def test_an_event_name_may_hold_a_non_breaking_space_or_a_joined_emoji(name):
    assert SOURCE_PATCH.validate_python(event_source(name=name)).card.event.name == name


# ---- the briefing layout ----

BRIEFING = {"temperature_unit": "fahrenheit",
            "items": [{"entity_id": "sensor.parcels", "label": "Parcels"},
                      {"entity_id": "sensor.bins", "label": None}]}


def briefing_source(**card_overrides) -> dict:
    card = {"title": "Morning", "fields": [], "highlight_field": None, "image_entity": None, "map": None,
            "layout": "briefing", "briefing": BRIEFING, **card_overrides}
    return {"id": "morning", "name": "Morning", "kind": "card", "card": card}


def test_a_briefing_card_round_trips():
    saved = source_to_dict(SOURCE.validate_python(briefing_source()))

    assert saved["card"] == briefing_source()["card"]
    assert source_to_dict(SOURCE.validate_python(saved)) == saved


def test_a_briefing_card_needs_no_items():
    src = SOURCE.validate_python(briefing_source(briefing={"temperature_unit": "celsius"}))

    assert src.card.briefing.items == ()


@pytest.mark.parametrize("overrides", [
    {"briefing": None},
    {"layout": "info"},
    {"layout": "agenda"},
    {"briefing": {"items": []}},
    {"briefing": {"temperature_unit": "kelvin"}},
    {"briefing": {**BRIEFING, "items": [{"entity_id": f"sensor.s{i}"} for i in range(4)]}},
    {"briefing": {**BRIEFING, "items": [{"entity_id": "sensor.bins"}, {"entity_id": "sensor.bins", "label": "B"}]}},
    {"briefing": {**BRIEFING, "items": [{"entity_id": "sensor.bins", "label": " "}]}},
])
def test_an_invalid_briefing_card_is_rejected(overrides):
    with pytest.raises(ValidationError):
        SOURCE.validate_python(briefing_source(**overrides))


@pytest.mark.parametrize("card", [
    CARD,
    {**CARD, "layout": "agenda"},
    delivery_source()["card"],
    progress_source()["card"],
    {**CARD, "layout": "event", "event": {"type": "birthday", "name": "Sam"}},
])
def test_other_layouts_serialize_without_a_briefing_key(card):
    assert "briefing" not in card_to_dict(Card.model_validate(card))
