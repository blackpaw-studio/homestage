"""Settings v2 (sources + rules): YAML defaults via migration, and server-side validation."""

import copy
import hashlib

import pytest

from director.config import Config, CropConfig
from director.map_tiles import DEFAULT_ATTRIBUTION, DEFAULT_URL_TEMPLATE
from director.settings import SettingsInvalid, card_entities
from tests.test_config import VALID

OUT = {"w": 1088, "h": 1088}
FRAME = (2560, 1440)
CROP = {"x": 400, "y": 100, "size": 1000}
CAM_URL = VALID["source_url"]
SKY_URL = "rtsp://cam.lan:554/nursery"
SUN = {"type": "sun", "event": "sunset", "start_offset_min": -45, "end_offset_min": 15}
HA = {"type": "ha_state", "entity_id": "binary_sensor.noise", "match": {"equals": "on"},
      "hold_after_min": 5, "max_min": None}


def make_cfg(crop: bool = True) -> Config:
    data = copy.deepcopy(VALID)
    if crop:
        data["crop"] = {"x": 200, "y": 0, "w": 1440, "h": 1440}
        data["output_size"] = OUT
    return Config.model_validate(data)


def source(id=None, name="Camera", url=CAM_URL, crop=None) -> dict:
    return {"id": id, "name": name, "url": url, "crop": crop}


def rule(id=None, name="Golden hour", source_id="camera", trigger=SUN, **extra) -> dict:
    return {"id": id, "name": name, "enabled": True, "source_id": source_id, "trigger": trigger,
            "active_hours": None, **extra}


def raw(**overrides) -> dict:
    base = {
        "enabled": True,
        "retry_count": 3,
        "sources": [source("camera", crop=dict(CROP))],
        "rules": [rule("golden-hour")],
    }
    return {**base, **overrides}


def check(patch: dict, cfg=None, frames=None, current="default"):
    from director.settings import from_config, parse_patch, validate

    cfg = cfg or make_cfg()
    frames = {CAM_URL: FRAME, SKY_URL: (1920, 1080)} if frames is None else frames
    cur = from_config(cfg) if current == "default" else current
    return validate(parse_patch(patch), cfg, frames, cur)


def errors(patch: dict, **kw) -> dict[str, str]:
    from director.settings import SettingsInvalid

    with pytest.raises(SettingsInvalid) as exc:
        check(patch, **kw)
    return exc.value.fields


# ---- defaults from the YAML (the v1 migration) --------------------------------------------


def test_from_config_migrates_the_yaml_into_one_source_and_one_sun_rule():
    from director.rules import SunTrigger
    from director.settings import from_config

    s = from_config(make_cfg())
    assert s.enabled is True
    assert s.retry.count == 3 and s.retry.delays_s == (15, 60, 180)
    (src,) = s.sources
    assert (src.id, src.name, src.url) == ("camera", "Camera", CAM_URL)
    assert src.crop == CropConfig(x=200, y=0, w=1440, h=1440)
    (r,) = s.rules
    assert (r.id, r.name, r.enabled, r.source_id, r.active_hours) == (
        "golden-hour", "Golden hour", True, "camera", None)
    assert r.trigger == SunTrigger(type="sun", event="sunset", start_offset_min=-45, end_offset_min=15)


def test_from_config_without_a_camera_seeds_no_source_and_no_rule():
    data = {k: v for k, v in copy.deepcopy(VALID).items() if k != "source_url"}
    from director.settings import from_config

    s = from_config(Config.model_validate(data))
    assert s.sources == () and s.rules == ()


@pytest.mark.parametrize(("crop", "expected"), [
    ({"x": 100, "y": 50, "w": 400, "h": 300}, CropConfig(x=150, y=50, w=300, h=300)),  # landscape: shorter side wins
    ({"x": 100, "y": 50, "w": 300, "h": 400}, CropConfig(x=100, y=100, w=300, h=300)),  # portrait
    ({"x": 0, "y": 0, "w": 402, "h": 300}, CropConfig(x=50, y=0, w=300, h=300)),  # an odd centre offset snaps even
    ({"x": 200, "y": 0, "w": 1440, "h": 1440}, CropConfig(x=200, y=0, w=1440, h=1440)),  # already square: unchanged
])
def test_a_migrated_yaml_crop_is_squared_around_its_centre(crop, expected):
    from director.settings import from_config

    data = copy.deepcopy(VALID)
    data["crop"], data["output_size"] = crop, OUT
    (src,) = from_config(Config.model_validate(data)).sources
    assert src.crop == expected
    assert src.crop.w == src.crop.h  # the composite scales to a square, so a non-square crop would stretch


def test_a_squared_migrated_crop_stays_inside_the_yaml_crop():
    from director.settings import from_config

    data = copy.deepcopy(VALID)
    data["crop"], data["output_size"] = {"x": 10, "y": 20, "w": 398, "h": 302}, OUT
    c = from_config(Config.model_validate(data)).sources[0].crop
    assert 10 <= c.x and c.x + c.w <= 10 + 398 and 20 <= c.y and c.y + c.h <= 20 + 302


def test_from_config_clamps_yaml_offsets_to_the_rule_limit():
    from director.settings import from_config

    data = copy.deepcopy(VALID)
    data["window"] = {"before_min": 300, "after_min": 15}
    trigger = from_config(Config.model_validate(data)).rules[0].trigger
    assert trigger.start_offset_min == -240


# ---- valid patches ---------------------------------------------------------------------------


def test_valid_patch_keeps_yaml_delays_and_ids():
    s = check(raw(retry_count=5, enabled=False))
    assert s.enabled is False and s.retry.count == 5 and s.retry.delays_s == (15, 60, 180)
    assert [x.id for x in s.sources] == ["camera"] and [x.id for x in s.rules] == ["golden-hour"]
    assert s.sources[0].crop == CropConfig(x=400, y=100, w=1000, h=1000)


def test_new_items_get_slug_ids_that_avoid_existing_ones():
    s = check(raw(
        sources=[source("camera"), source(None, name="Camera", url=SKY_URL)],
        rules=[rule("golden-hour"), rule(None, name="Golden hour", source_id="camera")],
    ))
    assert [x.id for x in s.sources] == ["camera", "camera-2"]
    assert [x.id for x in s.rules] == ["golden-hour", "golden-hour-2"]


def test_a_new_rule_never_takes_the_manual_id():
    s = check(raw(rules=[rule(None, name="Manual")]))
    assert s.rules[0].id == "manual-2"


def test_new_is_reserved_for_the_web_ui_create_routes():
    s = check(raw(sources=[source("camera"), source(None, name="New", url=SKY_URL)], rules=[rule(None, name="New")]))
    assert s.sources[1].id == "new-2" and s.rules[0].id == "new-2"


def test_rtsp_sources_are_accepted_with_a_null_crop_even_with_output_size():
    s = check(raw(sources=[source("camera"), source(None, name="Nursery", url=SKY_URL)]))
    assert s.sources[1].url == SKY_URL and s.sources[1].crop is None


def test_rtsps_url_is_accepted():
    s = check(raw(sources=[source("camera"), source(None, name="S", url="rtsps://u:p@cam.lan/x")]))
    assert s.sources[1].url.startswith("rtsps://")


def test_ha_rule_with_active_hours_is_accepted():
    s = check(raw(rules=[rule(None, name="Noise", trigger=HA, active_hours={"start": "19:00", "end": "07:00"})]))
    assert s.rules[0].active_hours.end == "07:00"


def test_twenty_sources_and_rules_are_accepted():
    sources = [source(None, name=f"S{i}", url=f"https://c{i}.example/x.m3u8") for i in range(20)]
    sources[0] = source("camera")
    rules = [rule(None, name=f"R{i}") for i in range(20)]
    s = check(raw(sources=sources, rules=rules))
    assert len(s.sources) == 20 and len(s.rules) == 20


# ---- invalid patches -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "field", "fragment"),
    [
        ({"sources": [source("camera", url="ftp://cam/x.m3u8")]}, "sources.0.url", "http"),
        ({"sources": [source("camera", url="https:///nohost")]}, "sources.0.url", "host"),
        ({"sources": [source("camera", url="https://a b/x")]}, "sources.0.url", "single"),
        ({"sources": [source("camera", url="https://x/" + "a" * 2048)]}, "sources.0.url", "single"),
        ({"retry_count": 11}, "retry_count", "10"),
        ({"retry_count": -1}, "retry_count", "10"),
        ({"sources": [source("camera", crop={"x": 401, "y": 100, "size": 1000})]}, "sources.0.crop.x", "even"),
        ({"sources": [source("camera", crop={"x": 400, "y": 100, "size": 999})]}, "sources.0.crop.size", "even"),
        ({"sources": [source("camera", crop={"x": 400, "y": 100, "size": 0})]}, "sources.0.crop.size", "positive"),
        ({"sources": [source("camera", crop={"x": -2, "y": 100, "size": 1000})]}, "sources.0.crop.x", "negative"),
        ({"sources": [source("camera", crop={"x": 1562, "y": 0, "size": 1000})]}, "sources.0.crop", "frame"),
        ({"sources": [source("camera", crop={"x": 0, "y": 442, "size": 1000})]}, "sources.0.crop", "frame"),
        ({"rules": [rule(None, source_id="nope")]}, "rules.0.source_id", "unknown"),
        ({"rules": [rule("not-saved-yet")]}, "rules.0.id", "unknown"),
        ({"sources": [source("camera"), source("ghost", url=SKY_URL)]}, "sources.1.id", "unknown"),
        ({"rules": [rule("golden-hour"), rule("golden-hour")]}, "rules.1.id", "duplicate"),
        ({"sources": [source(None, name=f"S{i}") for i in range(21)], "rules": []}, "sources", "20"),
        ({"rules": [rule(None, name=f"R{i}") for i in range(21)]}, "rules", "20"),
    ],
)
def test_invalid_patch_is_rejected_with_a_field_message(overrides, field, fragment):
    fields = errors(raw(**overrides))
    assert fragment in fields[field], fields


@pytest.mark.parametrize(
    ("trigger_change", "field"),
    [
        ({"entity_id": "Light.x"}, "rules.0.trigger.entity_id"),
        ({"hold_after_min": 121}, "rules.0.trigger.hold_after_min"),
        ({"max_min": 0}, "rules.0.trigger.max_min"),
        ({"expires": {"entity": "sensor.eta", "attribute": None, "after_min": 1441}},
         "rules.0.trigger.expires.after_min"),
        ({"expires": {"attribute": None, "after_min": 5}}, "rules.0.trigger.expires.entity"),
        ({"match": {"equals": "on", "below": 3}}, "rules.0.trigger.match"),
        ({"match": {"above": "x"}}, "rules.0.trigger.match.above"),
    ],
)
def test_parse_errors_use_dotted_paths_without_union_tags(trigger_change, field):
    from director.settings import SettingsInvalid, parse_patch

    with pytest.raises(SettingsInvalid) as exc:
        parse_patch(raw(rules=[rule(None, trigger={**HA, **trigger_change})]))
    assert field in exc.value.fields, exc.value.fields


def test_parse_error_path_for_a_schedule_time():
    from director.settings import SettingsInvalid, parse_patch

    trigger = {"type": "schedule", "days": ["mon"], "start": "24:00", "end": "02:00"}
    with pytest.raises(SettingsInvalid) as exc:
        parse_patch(raw(rules=[rule(None, trigger=trigger)]))
    assert "rules.0.trigger.start" in exc.value.fields


def test_crop_is_rejected_without_output_size():
    fields = errors(raw(), cfg=make_cfg(crop=False))
    assert "output_size" in fields["sources.0.crop"]


def test_null_crop_is_fine_without_output_size():
    s = check(raw(sources=[source("camera")]), cfg=make_cfg(crop=False))
    assert s.sources[0].crop is None


def test_removing_a_source_a_rule_still_uses_raises_source_in_use_naming_the_rules():
    from director.settings import SourceInUse

    cur = check(raw(sources=[source("camera"), source(None, name="Sky", url=SKY_URL)],
                    rules=[rule("golden-hour")]))
    cur = check(raw(sources=[source("camera"), source("sky", name="Sky", url=SKY_URL)],
                    rules=[rule("golden-hour"), rule(None, name="Noise", source_id="sky", trigger=HA),
                           rule(None, name="Late", source_id="sky")]), current=cur)
    with pytest.raises(SourceInUse) as exc:
        check(raw(sources=[source("camera")],
                  rules=[rule("golden-hour"), rule("noise", name="Noise", source_id="sky", trigger=HA),
                         rule("late", name="Late", source_id="sky")]), current=cur)
    assert exc.value.source_id == "sky"
    assert exc.value.rule_names == ("Noise", "Late")


def test_removing_a_source_together_with_its_rules_is_fine():
    cur = check(raw(sources=[source("camera"), source(None, name="Sky", url=SKY_URL)]))
    s = check(raw(sources=[source("camera")]), current=cur)
    assert [x.id for x in s.sources] == ["camera"]


def test_unknown_frame_rejects_a_crop_on_a_changed_source():
    fields = errors(raw(), frames={})
    assert "frame size unknown" in fields["sources.0.crop"]


def test_unknown_frame_is_fine_when_the_source_is_unchanged():
    from director.settings import from_config

    cfg = make_cfg()
    cur = from_config(cfg)
    same = raw(enabled=False, sources=[source("camera", crop={"x": 200, "y": 0, "size": 1440})])
    assert check(same, cfg=cfg, frames={}, current=cur).enabled is False


def test_unknown_frame_rejects_a_changed_url_even_with_the_same_crop():
    fields = errors(raw(sources=[source("camera", url="https://moved.example/x.m3u8",
                                        crop={"x": 200, "y": 0, "size": 1440})]), frames={})
    assert "frame size unknown" in fields["sources.0.crop"]


def test_needs_frame_size_lists_only_changed_cropped_sources():
    from director.settings import from_config, needs_frame_size, parse_patch

    cur = from_config(make_cfg())
    patch = parse_patch(raw(sources=[
        source("camera", crop={"x": 200, "y": 0, "size": 1440}),  # unchanged
        source(None, name="Sky", url=SKY_URL, crop={"x": 0, "y": 0, "size": 1000}),  # new + cropped
        source(None, name="Bare", url="https://bare.example/x"),  # no crop
    ]))
    assert needs_frame_size(patch, cur) == frozenset({SKY_URL})
    assert needs_frame_size(patch, None) == frozenset()


def test_reload_with_no_current_skips_id_and_frame_checks():
    s = check(raw(sources=[source("anything", crop=dict(CROP))], rules=[rule("x", source_id="anything")]),
              frames={}, current=None)
    assert s.rules[0].id == "x"


def test_all_errors_are_reported_together():
    fields = errors(raw(retry_count=99, sources=[source("camera", url="ftp://x")]))
    assert set(fields) == {"retry_count", "sources.0.url"}


@pytest.mark.parametrize(
    "bad",
    [
        {"enabled": "yes"},
        {"retry_count": "3"},
        {"retry_count": 3.5},
        {"sources": [{"id": None, "name": "x", "url": 5, "crop": None}]},
        {"sources": [{"id": None, "name": "x", "url": "http://x", "crop": {"x": 1, "y": 1}}]},
        {"sources": [{"id": None, "name": "x", "url": "http://x", "crop": {"x": True, "y": 0, "size": 100}}]},
        {"rules": "nope"},
        {"surprise": 1},
    ],
)
def test_malformed_patch_is_rejected_by_parse(bad):
    from director.settings import SettingsInvalid, parse_patch

    payload = {**raw(), **bad}
    with pytest.raises(SettingsInvalid) as exc:
        parse_patch(payload)
    assert exc.value.fields


def test_to_dict_is_the_documented_wire_shape():
    from director.settings import to_dict

    s = check(raw(rules=[rule("golden-hour"), rule(None, name="Noise", trigger=HA,
                                                   active_hours={"start": "19:00", "end": "07:00"})]))
    assert to_dict(s) == {
        "enabled": True,
        "retry_count": 3,
        "sources": [{"id": "camera", "name": "Camera", "kind": "stream", "url": CAM_URL, "crop": CROP}],
        "rules": [
            {"id": "golden-hour", "name": "Golden hour", "enabled": True, "source_id": "camera",
             "trigger": SUN, "active_hours": None},
            {"id": "noise", "name": "Noise", "enabled": True, "source_id": "camera",
             "trigger": HA, "active_hours": {"start": "19:00", "end": "07:00"}},
        ],
        "map_tiles": {"url_template": DEFAULT_URL_TEMPLATE, "attribution": DEFAULT_ATTRIBUTION,
                      "api_key_set": False},
        "icon_storefront": "us",
    }


def test_to_dict_round_trips_through_parse_and_validate():
    from director.settings import to_dict

    s = check(raw(rules=[rule("golden-hour"), rule(None, name="Noise", trigger={**HA, "match": {"above": 60}})]))
    assert check(to_dict(s), current=s) == s


# ---- card sources ----------------------------------------------------------------------------

CARD = {"title": "Delivery",
        "fields": [{"label": "PIN", "entity_id": "sensor.order_pin", "attribute": None},
                   {"label": "ETA", "entity_id": "sensor.order", "attribute": "eta"}],
        "highlight_field": 0, "image_entity": "image.courier",
        "map": {"tracker_entity": "device_tracker.courier"}}


def card_source(id=None, name="Delivery", card=None) -> dict:
    return {"id": id, "name": name, "kind": "card", "card": card or CARD}


def test_a_card_source_saves_without_any_frame_and_a_rule_can_use_it():
    s = check(raw(sources=[source("camera", crop=dict(CROP)), card_source()],
                  rules=[rule("golden-hour"), rule(None, name="Food", source_id="delivery", trigger=HA)]),
              frames={CAM_URL: FRAME})
    card = s.source("delivery")
    assert card.kind == "card" and card.card.title == "Delivery"
    assert s.rules[1].source_id == "delivery"


def test_needs_frame_size_ignores_cards():
    from director.settings import from_config, needs_frame_size, parse_patch

    patch = parse_patch(raw(sources=[source("camera", crop={"x": 200, "y": 0, "size": 1440}), card_source()]))
    assert needs_frame_size(patch, from_config(make_cfg())) == frozenset()


# ---- a progress card's image crop (frames are keyed by the picture's entity id) ---------------

PRINT_CARD = {"title": "Print", "fields": [{"label": "Done", "entity_id": "sensor.print_end", "attribute": None}],
              "highlight_field": None, "image_entity": "camera.printer", "map": None,
              "layout": "progress", "progress": {"end": 0, "start": None, "percent": None, "details": []}}
PICTURE = (1280, 720)


def print_patch(crop, **overrides) -> dict:
    card = {**PRINT_CARD, "image_crop": crop, **overrides}
    return raw(sources=[source("camera", crop=dict(CROP)), card_source(None, "Print", card)])


def test_an_image_crop_that_fits_the_picture_is_saved():
    s = check(print_patch({"x": 40, "y": 20, "size": 600}), frames={CAM_URL: FRAME, "camera.printer": PICTURE})
    assert s.source("print").card.image_crop.size == 600


@pytest.mark.parametrize("crop, path, word", [
    ({"x": 41, "y": 20, "size": 600}, "sources.1.card.image_crop.x", "even"),
    ({"x": 40, "y": -2, "size": 600}, "sources.1.card.image_crop.y", "negative"),
    ({"x": 40, "y": 20, "size": 599}, "sources.1.card.image_crop.size", "even"),
    ({"x": 40, "y": 20, "size": 0}, "sources.1.card.image_crop.size", "positive"),
    ({"x": 700, "y": 0, "size": 600}, "sources.1.card.image_crop", "1280x720"),
    ({"x": 0, "y": 122, "size": 600}, "sources.1.card.image_crop", "1280x720"),
])
def test_a_bad_image_crop_names_its_field(crop, path, word):
    fields = errors(print_patch(crop), frames={CAM_URL: FRAME, "camera.printer": PICTURE})
    assert word in fields[path]


def test_an_image_crop_needs_the_pictures_size_when_it_or_the_entity_changed():
    fields = errors(print_patch({"x": 40, "y": 20, "size": 600}), frames={CAM_URL: FRAME})
    assert "frame size unknown" in fields["sources.1.card.image_crop"]


def test_a_saved_image_crop_is_not_checked_again_without_a_picture():
    saved = check(print_patch({"x": 40, "y": 20, "size": 600}), frames={CAM_URL: FRAME, "camera.printer": PICTURE})
    again = print_patch({"x": 40, "y": 20, "size": 600})
    again["sources"][1]["id"] = "print"
    assert check(again, frames={CAM_URL: FRAME}, current=saved).source("print").card.image_crop.size == 600


def test_needs_picture_size_lists_the_entity_of_a_changed_image_crop_only():
    from director.settings import needs_frame_size, needs_picture_size, parse_patch

    saved = check(print_patch({"x": 40, "y": 20, "size": 600}), frames={CAM_URL: FRAME, "camera.printer": PICTURE})
    same = print_patch({"x": 40, "y": 20, "size": 600})
    same["sources"][1]["id"] = "print"
    moved = print_patch({"x": 42, "y": 20, "size": 600})
    moved["sources"][1]["id"] = "print"
    assert needs_picture_size(parse_patch(same), saved) == frozenset()
    assert needs_picture_size(parse_patch(moved), saved) == frozenset({"camera.printer"})
    assert needs_picture_size(parse_patch(print_patch(None)), saved) == frozenset()  # no crop, nothing to measure
    assert needs_picture_size(parse_patch(moved), None) == frozenset()
    assert needs_frame_size(parse_patch(moved), saved) == frozenset()  # a picture is not a stream URL


def test_card_field_errors_carry_the_full_path():
    bad = {**CARD, "fields": [CARD["fields"][0], {**CARD["fields"][1], "entity_id": "nope"}]}
    fields = errors(raw(sources=[source("camera", crop=dict(CROP)), card_source(card=bad)]))
    assert "sources.1.card.fields.1.entity_id" in fields


def test_ha_entities_include_every_card_entity():
    s = check(raw(sources=[source("camera", crop=dict(CROP)), card_source()],
                  rules=[rule("golden-hour"), rule(None, name="Food", source_id="delivery", trigger=HA)]))
    assert s.ha_entities() == frozenset({"binary_sensor.noise", "sensor.order_pin", "sensor.order",
                                         "image.courier", "device_tracker.courier"})


def test_removing_a_card_a_rule_still_uses_raises_source_in_use():
    from director.settings import SourceInUse

    cur = check(raw(sources=[source("camera", crop=dict(CROP)), card_source()],
                    rules=[rule("golden-hour"), rule(None, name="Food", source_id="delivery", trigger=HA)]))
    with pytest.raises(SourceInUse) as exc:
        check(raw(sources=[source("camera", crop=dict(CROP))],
                  rules=[rule("golden-hour"), rule("food", name="Food", source_id="delivery", trigger=HA)]),
              current=cur)
    assert exc.value.source_id == "delivery"


def test_card_sources_count_toward_the_source_limit():
    sources = [source("camera", crop=dict(CROP))] + [card_source(name=f"Card {i}") for i in range(20)]
    assert "sources" in errors(raw(sources=sources))


def test_a_card_round_trips_through_to_dict():
    from director.settings import to_dict

    s = check(raw(sources=[source("camera", crop=dict(CROP)), card_source()]))
    assert to_dict(s)["sources"][1] == {"id": "delivery", "name": "Delivery", "kind": "card", "card": CARD}
    assert check(to_dict(s), current=s) == s


# ---- map tiles -------------------------------------------------------------------------------

CUSTOM = {"url_template": "https://{s}.tiles.example/{z}/{x}/{y}.png", "attribution": "© Example"}
KEYED = {"url_template": "https://tiles.example/{z}/{x}/{y}.png?key={key}", "attribution": "© Example"}


def test_map_tiles_default_to_the_spec_values():
    from director.settings import from_config

    tiles = from_config(make_cfg()).map_tiles
    assert (tiles.url_template, tiles.attribution, tiles.api_key) == (DEFAULT_URL_TEMPLATE, DEFAULT_ATTRIBUTION, None)


def test_the_yaml_map_tiles_are_the_fallback():
    from director.settings import from_config

    data = copy.deepcopy(VALID) | {"map_tiles": {**CUSTOM, "key_env": "HOMEVIEW_TILE_KEY"}}
    cfg = Config.model_validate(data)
    assert from_config(cfg).map_tiles.url_template == CUSTOM["url_template"]
    assert cfg.map_tiles.key_env == "HOMEVIEW_TILE_KEY"
    assert check(raw(sources=[source("camera")]), cfg=cfg, current=None).map_tiles.attribution == "© Example"


@pytest.mark.parametrize("key_env", ["lower", "1ABC", "A B", ""])
def test_the_yaml_key_env_must_be_an_env_var_name(key_env):
    with pytest.raises(ValueError):
        Config.model_validate(copy.deepcopy(VALID) | {"map_tiles": {"key_env": key_env}})


def test_a_save_sets_custom_map_tiles():
    tiles = check(raw(map_tiles=CUSTOM)).map_tiles
    assert (tiles.url_template, tiles.attribution) == (CUSTOM["url_template"], CUSTOM["attribution"])


@pytest.mark.parametrize(
    ("tiles", "path"),
    [
        ({**CUSTOM, "url_template": "https://tiles.example/{x}/{y}.png"}, "map_tiles.url_template"),
        ({**CUSTOM, "url_template": "ftp://tiles.example/{z}/{x}/{y}.png"}, "map_tiles.url_template"),
        ({**CUSTOM, "url_template": "https://t.example/" + "a" * 2048 + "{z}/{x}/{y}"}, "map_tiles.url_template"),
        ({**CUSTOM, "attribution": "x" * 121}, "map_tiles.attribution"),
        ({**CUSTOM, "api_key": "has space"}, "map_tiles.api_key"),
    ],
)
def test_invalid_map_tiles_are_field_errors(tiles, path):
    assert path in errors(raw(map_tiles=tiles))


def test_a_save_without_map_tiles_keeps_the_current_ones():
    cur = check(raw(map_tiles={**KEYED, "api_key": "SECRET"}))
    kept = check(raw(), current=cur).map_tiles
    assert (kept.url_template, kept.api_key) == (KEYED["url_template"], "SECRET")


def test_the_api_key_is_write_only_on_the_wire():
    from director.settings import to_dict

    s = check(raw(map_tiles={**KEYED, "api_key": "SECRET"}))
    wire = to_dict(s)
    assert "SECRET" not in repr(wire)
    assert wire["map_tiles"] == {**KEYED, "api_key_set": True}


def test_the_file_form_keeps_the_key_and_reloads_it():
    from director.settings import to_file_dict

    s = check(raw(map_tiles={**KEYED, "api_key": "SECRET"}))
    stored = to_file_dict(s)
    assert stored["map_tiles"]["api_key"] == "SECRET"
    assert check(stored, current=None).map_tiles.api_key == "SECRET"


def test_a_put_without_the_key_keeps_it_and_an_empty_string_clears_it():
    from director.settings import to_dict

    cur = check(raw(map_tiles={**KEYED, "api_key": "SECRET"}))
    echoed = to_dict(cur)  # what the UI got from GET, sent straight back
    assert check(echoed, current=cur).map_tiles.api_key == "SECRET"
    assert check(raw(map_tiles={**CUSTOM, "api_key": None}), current=cur).map_tiles.api_key == "SECRET"
    assert check(raw(map_tiles={**KEYED, "api_key": ""}), current=cur).map_tiles.api_key is None
    assert check(raw(map_tiles={**KEYED, "api_key": "NEW"}), current=cur).map_tiles.api_key == "NEW"


def test_settings_reprs_never_show_the_key():
    s = check(raw(map_tiles={**KEYED, "api_key": "SECRET"}))
    assert "SECRET" not in repr(s)


def test_a_delivery_card_round_trips_through_to_dict():
    from director.settings import to_dict

    card = {**CARD, "highlight_field": None, "layout": "delivery",
            "delivery": {"roles": {"status": 0, "eta": 1}, "status_phases": {"arriving_soon": "nearby"}}}
    s = check(raw(sources=[source("camera", crop=dict(CROP)), card_source(card=card)]), frames={CAM_URL: FRAME})
    assert s.source("delivery").card.layout == "delivery"
    assert check(to_dict(s), current=s, frames={CAM_URL: FRAME}) == s


def test_a_progress_card_round_trips_through_to_dict_and_the_file_form():
    from director.settings import to_dict, to_file_dict

    card = {**CARD, "highlight_field": None, "image_entity": None, "map": None, "layout": "progress",
            "progress": {"end": 1, "start": None, "percent": 0, "details": [0, 1]}}
    s = check(raw(sources=[source("camera", crop=dict(CROP)), card_source(card=card)]), frames={CAM_URL: FRAME})
    assert s.source("delivery").card.layout == "progress"
    assert to_dict(s)["sources"][1]["card"] == card
    assert check(to_dict(s), current=s, frames={CAM_URL: FRAME}) == s
    assert check(to_file_dict(s), current=None, frames={CAM_URL: FRAME}) == s


def test_progress_role_indices_are_field_errors_with_the_full_path():
    card = {**CARD, "highlight_field": None, "layout": "progress", "progress": {"end": 5}}
    assert "sources.1.card" in " ".join(errors(raw(sources=[source("camera", crop=dict(CROP)),
                                                              card_source(card=card)])))


# ---- Now Playing ------------------------------------------------------------------------------

NP_SOURCE = {"id": None, "name": "TV now", "kind": "now_playing", "now_playing": {"device_id": "living-room"}}
NP_TRIGGER = {"type": "now_playing", "device_id": "living-room", "apps": ["com.netflix.Netflix"],
              "hold_after_min": 5, "max_min": None}


def check_np(patch: dict, apple_tv_ids=frozenset({"living-room"}), frames=None):
    from director.settings import from_config, parse_patch, validate

    cfg = make_cfg()
    return validate(parse_patch(patch), cfg, {CAM_URL: FRAME} if frames is None else frames, from_config(cfg),
                    apple_tv_ids=apple_tv_ids)


def test_a_now_playing_source_and_rule_save_without_any_frame():
    saved = check_np(raw(sources=[source("camera"), NP_SOURCE],
                         rules=[rule(name="TV time", source_id="tv-now", trigger=NP_TRIGGER)]), frames={})
    assert saved.source("tv-now").now_playing.device_id == "living-room"
    assert saved.rules[0].trigger.apps == ("com.netflix.Netflix",)


def test_an_unknown_apple_tv_is_a_field_error_on_the_source_and_the_trigger():
    from director.settings import SettingsInvalid

    with pytest.raises(SettingsInvalid) as exc:
        check_np(raw(sources=[source("camera"), {**NP_SOURCE, "now_playing": {"device_id": "den"}}],
                     rules=[rule(name="TV", trigger={**NP_TRIGGER, "device_id": "bedroom"})]))
    assert set(exc.value.fields) == {"sources.1.now_playing.device_id", "rules.0.trigger.device_id"}
    assert all(msg.startswith("unknown Apple TV") for msg in exc.value.fields.values())


def test_a_now_playing_parse_error_path_drops_the_union_tags():
    assert set(errors(raw(rules=[rule(trigger={**NP_TRIGGER, "hold_after_min": 121})]))) == {
        "rules.0.trigger.hold_after_min"}
    assert set(errors(raw(sources=[{**NP_SOURCE, "now_playing": {"device_id": "Bad Id"}}]))) == {
        "sources.0.now_playing.device_id"}


def test_reloading_persisted_settings_does_not_check_apple_tvs():
    """A missing or corrupt Apple TV library must never throw the saved settings away."""
    from director.settings import parse_patch, validate

    patch = raw(sources=[source("camera"), {**NP_SOURCE, "id": "tv-now"}],
                rules=[rule("tv", name="TV", source_id="tv-now", trigger=NP_TRIGGER)])
    reloaded = validate(parse_patch(patch), make_cfg(), {}, None)
    assert reloaded.source("tv-now") is not None


def test_uses_apple_tv_names_the_sources_and_rules_that_use_it():
    saved = check_np(raw(
        sources=[source("camera"), NP_SOURCE, {**NP_SOURCE, "name": "Den card"}],
        rules=[rule(name="TV time", source_id="camera", trigger=NP_TRIGGER),
               rule(name="Golden hour"), rule(name="Den", source_id="den-card", trigger=SUN)]))
    assert saved.uses_apple_tv("living-room") == (("TV now", "Den card"), ("TV time",))
    assert saved.uses_apple_tv("bedroom") == ((), ())


def test_removing_a_now_playing_source_a_rule_still_uses_raises_source_in_use():
    from director.settings import SourceInUse

    saved = check_np(raw(sources=[source("camera"), NP_SOURCE],
                         rules=[rule(name="TV time", source_id="tv-now", trigger=NP_TRIGGER)]))
    from director.settings import parse_patch, validate

    with pytest.raises(SourceInUse) as exc:
        validate(parse_patch(raw(sources=[source("camera")],
                                 rules=[rule("tv-time", name="TV time", source_id="tv-now", trigger=NP_TRIGGER)])),
                 make_cfg(), {CAM_URL: FRAME}, saved, apple_tv_ids=frozenset({"living-room"}))
    assert exc.value.rule_names == ("TV time",)


# ---- app icon storefront -------------------------------------------------------------------

STOREFRONT_HELP = "must be a two-letter lowercase country code, like us or gb"


def test_the_icon_storefront_defaults_to_us():
    from director.settings import from_config

    assert from_config(make_cfg()).icon_storefront == "us"


def test_a_save_sets_the_icon_storefront_and_the_file_form_reloads_it():
    from director.settings import to_file_dict

    s = check(raw(icon_storefront="gb"))
    assert s.icon_storefront == "gb"
    assert check(to_file_dict(s), current=None).icon_storefront == "gb"


def test_a_save_without_the_storefront_keeps_the_current_one():
    cur = check(raw(icon_storefront="jp"))
    assert check(raw(), current=cur).icon_storefront == "jp"


@pytest.mark.parametrize("storefront", ["US", "usa", "u", "u1", "", "../", "g b"])
def test_an_invalid_storefront_is_a_field_error_with_a_message(storefront):
    assert errors(raw(icon_storefront=storefront))["icon_storefront"] == STOREFRONT_HELP


def test_a_storefront_that_is_not_a_string_is_a_field_error():
    assert "icon_storefront" in errors(raw(icon_storefront=7))


def test_a_null_storefront_keeps_the_current_one():
    cur = check(raw(icon_storefront="jp"))
    assert check(raw(icon_storefront=None), current=cur).icon_storefront == "jp"


# ---- rotation interval ---------------------------------------------------------------------


def test_the_rotation_interval_defaults_to_300_seconds_and_is_left_out_of_the_dicts():
    from director.settings import from_config, to_dict, to_file_dict

    s = from_config(make_cfg())
    assert s.rotate_interval_s == 300
    for data in (to_dict(s), to_file_dict(s)):
        assert not any(k.startswith("rotate_interval") for k in data)


def test_a_custom_interval_is_saved_and_survives_the_file_round_trip():
    from director.settings import to_dict, to_file_dict

    s = check(raw(rotate_interval_s=45))
    assert s.rotate_interval_s == 45 and to_dict(s)["rotate_interval_s"] == 45
    assert check(to_file_dict(s), current=None).rotate_interval_s == 45


def test_a_save_without_the_interval_keeps_the_current_one():
    cur = check(raw(rotate_interval_s=45))
    assert check(raw(), current=cur).rotate_interval_s == 45
    assert check(raw(), current=None).rotate_interval_s == 300


@pytest.mark.parametrize("seconds", [15, 3600])
def test_the_interval_bounds_are_accepted(seconds):
    assert check(raw(rotate_interval_s=seconds)).rotate_interval_s == seconds


@pytest.mark.parametrize("seconds", [0, 14, 3601, -1])
def test_an_interval_out_of_range_is_a_field_error(seconds):
    assert errors(raw(rotate_interval_s=seconds))["rotate_interval_s"] == "must be between 15 and 3600"


@pytest.mark.parametrize("seconds", ["30", 2.5, True])
def test_an_interval_that_is_not_an_integer_is_a_field_error(seconds):
    assert "rotate_interval_s" in errors(raw(rotate_interval_s=seconds))


def test_the_legacy_minutes_key_is_converted_on_save():
    s = check(raw(rotate_interval_min=7))
    assert s.rotate_interval_s == 420


def test_a_stored_legacy_minutes_value_loads_as_seconds_and_the_next_save_writes_only_seconds():
    from director.settings import to_file_dict

    s = check(raw(rotate_interval_min=7), current=None)
    data = to_file_dict(s)
    assert data["rotate_interval_s"] == 420 and "rotate_interval_min" not in data


@pytest.mark.parametrize("minutes", [0, 61])
def test_a_legacy_minutes_value_out_of_range_is_a_field_error(minutes):
    assert errors(raw(rotate_interval_min=minutes))["rotate_interval_min"] == "must be between 1 and 60"


def test_sending_both_interval_keys_is_a_field_error():
    assert "rotate_interval_s" in errors(raw(rotate_interval_s=30, rotate_interval_min=2))


# ---- compact rotation ------------------------------------------------------------------------


def test_the_compact_rotation_defaults_to_10_seconds_and_is_left_out_of_the_dicts():
    from director.settings import from_config, to_dict, to_file_dict

    s = from_config(make_cfg())
    assert s.compact_rotate_s == 10
    for data in (to_dict(s), to_file_dict(s)):
        assert "compact_rotate_s" not in data


def test_a_custom_compact_rotation_is_saved_and_survives_the_file_round_trip():
    from director.settings import to_dict, to_file_dict

    s = check(raw(compact_rotate_s=25))
    assert s.compact_rotate_s == 25 and to_dict(s)["compact_rotate_s"] == 25
    assert check(to_file_dict(s), current=None).compact_rotate_s == 25


def test_a_save_without_the_compact_rotation_keeps_the_current_one():
    cur = check(raw(compact_rotate_s=25))
    assert check(raw(), current=cur).compact_rotate_s == 25
    assert check(raw(), current=None).compact_rotate_s == 10


@pytest.mark.parametrize("seconds", [5, 60])
def test_the_compact_rotation_bounds_are_accepted(seconds):
    assert check(raw(compact_rotate_s=seconds)).compact_rotate_s == seconds


@pytest.mark.parametrize("seconds", [0, 4, 61, -1])
def test_a_compact_rotation_out_of_range_is_a_field_error(seconds):
    assert errors(raw(compact_rotate_s=seconds))["compact_rotate_s"] == "must be between 5 and 60"


@pytest.mark.parametrize("seconds", ["10", 7.5, True])
def test_a_compact_rotation_that_is_not_an_integer_is_a_field_error(seconds):
    assert "compact_rotate_s" in errors(raw(compact_rotate_s=seconds))

def test_a_settings_file_without_rotation_reserializes_byte_identically():
    import json

    from director.settings import parse_patch, to_file_dict, validate

    first = to_file_dict(check(raw(rules=[rule("golden-hour"), rule(None, name="Noise", trigger=HA)])))
    again = to_file_dict(validate(parse_patch(first), make_cfg(), {CAM_URL: FRAME}, None))
    assert json.dumps(first, sort_keys=False) == json.dumps(again, sort_keys=False)
    assert "mode" not in json.dumps(first) and "rotate" not in json.dumps(first)


def test_a_rotate_rule_survives_the_file_round_trip():
    from director.settings import to_file_dict

    s = check(raw(rules=[rule("golden-hour", mode="rotate")]))
    assert s.rules[0].mode == "rotate"
    assert check(to_file_dict(s), current=None).rules[0].mode == "rotate"


# ---- Now Playing from a Home Assistant media player -----------------------------------------

HA_NP_SOURCE = {"id": None, "name": "Kitchen now", "kind": "now_playing",
                "now_playing": {"entity_id": "media_player.kitchen_speaker"}}
HA_NP_TRIGGER = {"type": "now_playing", "entity_id": "media_player.den_tv", "apps": ["Spotify"],
                 "hold_after_min": 5, "max_min": None}


def test_an_apple_tv_settings_file_reserializes_byte_identically():
    import json

    from director.settings import parse_patch, to_file_dict, validate

    patch = raw(sources=[source("camera"), {**NP_SOURCE, "id": "tv-now"}],
                rules=[rule("tv", name="TV", source_id="tv-now", trigger=NP_TRIGGER)])
    saved = to_file_dict(validate(parse_patch(patch), make_cfg(), {}, None))
    assert json.dumps(saved["sources"][1]) == json.dumps({**NP_SOURCE, "id": "tv-now"})
    assert json.dumps(saved["rules"][0]["trigger"]) == json.dumps(NP_TRIGGER)


def test_an_ha_player_saves_without_apple_tvs_or_ha_and_joins_the_tracked_entities():
    saved = check_np(raw(sources=[source("camera"), HA_NP_SOURCE],
                         rules=[rule(name="Den", source_id="kitchen-now", trigger=HA_NP_TRIGGER)]),
                     apple_tv_ids=frozenset())
    assert saved.source("kitchen-now").now_playing.entity_id == "media_player.kitchen_speaker"
    assert {"media_player.kitchen_speaker", "media_player.den_tv"} <= saved.ha_entities()


def test_uses_apple_tv_ignores_ha_players():
    saved = check_np(raw(sources=[source("camera"), HA_NP_SOURCE, NP_SOURCE],
                         rules=[rule(name="Den", source_id="camera", trigger=HA_NP_TRIGGER)]))
    assert saved.uses_apple_tv("living-room") == (("TV now",), ())


def test_a_bad_ha_player_id_is_a_field_error_on_its_path():
    assert set(errors(raw(sources=[{**HA_NP_SOURCE, "now_playing": {"entity_id": "light.x"}}]))) == {
        "sources.0.now_playing.entity_id"}
    assert set(errors(raw(rules=[rule(trigger={**HA_NP_TRIGGER, "entity_id": "media_player.X"})]))) == {
        "rules.0.trigger.entity_id"}


def test_an_apple_tv_trigger_app_error_keeps_its_path():
    assert set(errors(raw(rules=[rule(trigger={**NP_TRIGGER, "apps": ["Apple Music"]})]))) == {
        "rules.0.trigger.apps.0"}


# ---- camera streams and overlays (a camera's frame is keyed by its entity id) -----------------

OVERLAY = {"card": {"title": "Print", "layout": "progress", "progress": {"end": 0},
                    "fields": [{"label": "Done", "entity_id": "sensor.print_end", "attribute": None},
                               {"label": "Layer", "entity_id": "sensor.print_layer", "attribute": "current"}]}}


def camera_source(id=None, crop=None, **extra) -> dict:
    return {"id": id, "name": "Printer", "kind": "stream", "camera_entity": "camera.printer", "crop": crop, **extra}


def test_a_camera_stream_with_an_overlay_is_saved():
    s = check(raw(sources=[source("camera", crop=dict(CROP)), camera_source(overlay=OVERLAY)]))
    printer = s.source("printer")
    assert printer.camera_entity == "camera.printer" and printer.url is None
    assert printer.overlay.card.title == "Print"


def test_a_camera_streams_crop_is_checked_against_the_cameras_picture():
    crop = {"x": 700, "y": 0, "size": 600}
    fields = errors(raw(sources=[source("camera", crop=dict(CROP)), camera_source(crop=crop)]),
                    frames={CAM_URL: FRAME, "camera.printer": PICTURE})
    assert "1280x720" in fields["sources.1.crop"]
    ok = check(raw(sources=[source("camera", crop=dict(CROP)), camera_source(crop={"x": 40, "y": 0, "size": 720})]),
               frames={CAM_URL: FRAME, "camera.printer": PICTURE})
    assert ok.source("printer").crop.w == 720


def test_needs_picture_size_lists_a_camera_stream_whose_crop_changed():
    from director.settings import from_config, needs_frame_size, needs_picture_size, parse_patch

    patch = parse_patch(raw(sources=[source("camera", crop={"x": 200, "y": 0, "size": 1440}),
                                     camera_source(crop={"x": 40, "y": 0, "size": 720})]))
    current = from_config(make_cfg())
    assert needs_picture_size(patch, current) == frozenset({"camera.printer"})
    assert needs_frame_size(patch, current) == frozenset()


def test_ha_entities_include_the_overlay_cards_entities():
    s = check(raw(sources=[source("camera", crop=dict(CROP)), camera_source(overlay=OVERLAY)]))
    assert {"sensor.print_end", "sensor.print_layer"} <= s.ha_entities()


def test_a_clock_off_source_keeps_its_choice_through_validation_and_a_default_stays_on():
    s = check(raw(sources=[{**source("camera"), "clock": False}, source(None, name="Nursery", url=SKY_URL)]))
    assert [x.clock for x in s.sources] == [False, True]


def test_a_bottom_header_source_keeps_its_choice_through_validation_and_a_default_stays_top():
    s = check(raw(sources=[{**source("camera"), "header_position": "bottom"}, source(None, name="Nursery", url=SKY_URL)]))
    assert [x.header_position for x in s.sources] == ["bottom", "top"]


# ---- weather alerts seeding flag ----------------------------------------------------------


def test_the_weather_alerts_flag_defaults_to_false_and_is_left_out_of_the_dicts():
    from director.settings import from_config, to_dict, to_file_dict

    s = from_config(make_cfg())
    assert s.weather_alerts_seeded is False
    for data in (to_dict(s), to_file_dict(s)):
        assert "weather_alerts_seeded" not in data


def test_the_weather_alerts_flag_survives_the_file_round_trip():
    from director.settings import to_dict, to_file_dict

    s = check(raw(weather_alerts_seeded=True))
    assert s.weather_alerts_seeded is True and to_dict(s)["weather_alerts_seeded"] is True
    assert check(to_file_dict(s), current=None).weather_alerts_seeded is True


def test_a_save_without_the_flag_keeps_it_so_a_web_save_never_clears_it():
    cur = check(raw(weather_alerts_seeded=True))
    assert check(raw(), current=cur).weather_alerts_seeded is True
    assert check(raw(), current=None).weather_alerts_seeded is False


@pytest.mark.parametrize("value", ["yes", 1, 0, "true"])
def test_a_non_boolean_weather_alerts_flag_is_rejected(value):
    assert "weather_alerts_seeded" in errors(raw(weather_alerts_seeded=value))


# ---- location override ----------------------------------------------------------------------

LOC = {"lat": 41.2, "lon": -122.6, "tz": "America/Denver"}


def test_a_location_override_round_trips_through_the_wire_and_the_file():
    from director.settings import to_dict, to_file_dict

    s = check(raw(location=LOC))
    assert (s.location.lat, s.location.lon, s.location.tz) == (41.2, -122.6, "America/Denver")
    assert to_dict(s)["location"] == LOC
    assert check(to_file_dict(s), current=None).location == s.location


def test_location_is_left_out_of_the_wire_and_the_file_while_unset():
    from director.settings import from_config, to_dict, to_file_dict

    s = from_config(make_cfg())
    assert s.location is None
    assert "location" not in to_dict(s) and "location" not in to_file_dict(s)


@pytest.mark.parametrize(
    "loc, path",
    [({**LOC, "lat": 91}, "location.lat"), ({**LOC, "lon": -181}, "location.lon"),
     ({**LOC, "tz": "Mars/Base"}, "location.tz"), ({**LOC, "lat": True}, "location.lat"),
     ({**LOC, "lon": float("nan")}, "location.lon")],
)
def test_an_invalid_location_is_a_field_error(loc, path):
    assert path in errors(raw(location=loc))


def test_a_save_without_location_keeps_it_and_null_clears_it():
    cur = check(raw(location=LOC))
    assert check(raw(), current=cur).location == cur.location
    assert check(raw(location=None), current=cur).location is None


def test_ha_entities_leave_out_the_built_in_rain_entity_but_keep_other_weather_entities():
    rain = {"id": None, "name": "Rain", "enabled": True, "entity": "weather.rain", "template": {"type": "rain"},
            "active_when": None}
    other = {**rain, "name": "Home", "entity": "weather.home"}
    s = check(raw(sources=[source("camera", crop=dict(CROP))], activities=[rain, other]))
    assert "weather.rain" not in s.ha_entities()
    assert "weather.home" in s.ha_entities()


# ---- weather rules --------------------------------------------------------------------------


def test_a_weather_rule_saves_round_trips_and_needs_no_home_assistant_entity():
    from director.settings import to_dict, to_file_dict

    trigger = {"type": "weather", "condition": "rain_within", "within_min": 20, "hold_after_min": 5, "max_min": None}
    s = check(raw(rules=[rule(None, name="Rain soon", trigger=trigger)]))
    assert to_dict(s)["rules"][0]["trigger"] == trigger
    assert check(to_file_dict(s), current=None).rules[0].trigger == s.rules[0].trigger
    assert s.ha_entities() == frozenset()


@pytest.mark.parametrize(("trigger", "field"), [
    ({"type": "weather", "condition": "alert", "within_min": 30}, "rules.0.trigger.within_min"),
    ({"type": "weather", "condition": "raining", "min_severity": "severe"}, "rules.0.trigger.min_severity"),
    ({"type": "weather", "condition": "rain_within", "within_min": 61}, "rules.0.trigger.within_min"),
    ({"type": "weather", "condition": "alert", "hold_after_min": 500}, "rules.0.trigger.hold_after_min"),
])
def test_a_bad_weather_trigger_is_a_field_error_without_the_union_tag_in_the_path(trigger, field):
    assert field in errors(raw(rules=[rule(None, trigger=trigger)]))


def test_ha_entities_include_an_ha_event_triggers_entity():
    trigger = {"type": "ha_event", "entity_id": "event.doorbell", "event_types": None, "show_for_s": 30}
    s = check(raw(sources=[source("camera", crop=dict(CROP))], rules=[rule(None, name="Bell", trigger=trigger)]))
    assert "event.doorbell" in s.ha_entities()


def test_an_expiring_rule_round_trips_and_subscribes_to_its_entity():
    from director.settings import to_dict, to_file_dict

    expires = {"entity": "sensor.order_eta", "attribute": "eta", "after_min": 5}
    s = check(raw(rules=[rule(None, trigger={**HA, "expires": expires})]))
    assert to_dict(s)["rules"][0]["trigger"]["expires"] == expires
    assert check(to_file_dict(s), current=None).rules == s.rules
    assert "sensor.order_eta" in s.ha_entities()


# ---- calendars --------------------------------------------------------------------------------


def test_calendars_default_to_none_and_are_left_out_of_the_dicts():
    from director.settings import from_config, to_dict, to_file_dict

    s = from_config(make_cfg())
    assert s.calendars == ()
    for data in (to_dict(s), to_file_dict(s)):
        assert "calendars" not in data


def test_calendars_are_saved_and_survive_the_file_round_trip():
    from director.settings import to_dict, to_file_dict

    s = check(raw(calendars=["calendar.family", "calendar.work"]))
    assert s.calendars == ("calendar.family", "calendar.work")
    assert to_dict(s)["calendars"] == ["calendar.family", "calendar.work"]
    assert check(to_file_dict(s), current=None).calendars == s.calendars


def test_a_save_without_calendars_keeps_the_current_list_and_an_empty_list_clears_it():
    cur = check(raw(calendars=["calendar.family"]))
    assert check(raw(), current=cur).calendars == ("calendar.family",)
    assert check(raw(calendars=[]), current=cur).calendars == ()
    assert check(raw(), current=None).calendars == ()


@pytest.mark.parametrize("entity", ["light.kitchen", "family", "calendar", "calendar."])
def test_a_calendar_outside_the_calendar_domain_is_a_field_error(entity):
    assert "calendars.0" in errors(raw(calendars=[entity]))


def test_a_duplicate_calendar_is_a_field_error():
    assert "calendars.1" in errors(raw(calendars=["calendar.family", "calendar.family"]))


def test_more_than_the_maximum_calendars_is_a_field_error():
    from director.settings import MAX_CALENDARS

    assert check(raw(calendars=[f"calendar.c{i}" for i in range(MAX_CALENDARS)])).calendars
    too_many = [f"calendar.c{i}" for i in range(MAX_CALENDARS + 1)]
    assert errors(raw(calendars=too_many))["calendars"] == f"at most {MAX_CALENDARS} calendars"


def test_ha_entities_track_the_listed_calendars_and_never_the_virtual_agenda():
    trigger = {"type": "ha_state", "entity_id": "agenda.today", "match": {"above": 0}, "hold_after_min": 0,
               "max_min": None}
    s = check(raw(calendars=["calendar.family"], rules=[rule(None, name="Agenda", trigger=trigger)]))
    assert "calendar.family" in s.ha_entities()
    assert "agenda.today" not in s.ha_entities()  # served in-process: HA is never asked for it


# ---- native calendar sources ------------------------------------------------------------------

FEED_URL = "https://calendar.google.com/calendar/ical/me/private-SECRETFEED/basic.ics"
PASSWORD = "SECRET-app-password"
ICLOUD = "https://caldav.icloud.com"
ICLOUD_HOME = "https://p42-caldav.icloud.com/123/calendars/home/"
NEXTCLOUD = "https://cloud.example.com/remote.php/dav"
NEXTCLOUD_CAL = "https://cloud.example.com/remote.php/dav/calendars/me/personal/"


def link(id=None, name="Family", url=FEED_URL, **extra) -> dict:
    body = {"id": id, "kind": "ics", "name": name, **extra}
    return body if url is None else {**body, "url": url}


def picked(url=NEXTCLOUD_CAL, name="Personal", color="#ff0000") -> dict:
    return {"url": url, "name": name, "color": color}


def account(id=None, name="Cloud", server=NEXTCLOUD, username="me", password=PASSWORD, calendars=None,
            **extra) -> dict:
    body = {"id": id, "kind": "caldav", "name": name, "server": server, "username": username,
            "calendars": [picked()] if calendars is None else calendars, **extra}
    return body if password is None else {**body, "password": password}


def saved_sources(*sources):
    return check(raw(calendar_sources=list(sources)))


def test_a_stored_password_never_follows_a_changed_server():
    cur = saved_sources(account())
    moved = account("cloud", server="https://attacker.example.net/dav", password=None,
                    calendars=[picked("https://attacker.example.net/dav/c/")])
    assert "calendar_sources.0.password" in errors(raw(calendar_sources=[moved]), current=cur)


def test_a_stored_password_never_follows_a_changed_username():
    cur = saved_sources(account())
    renamed = account("cloud", username="someone-else", password=None)
    assert "calendar_sources.0.password" in errors(raw(calendar_sources=[renamed]), current=cur)


def test_a_changed_server_with_a_new_password_is_accepted():
    cur = saved_sources(account())
    moved = account("cloud", server="https://other.example.net/dav", password="new-password",
                    calendars=[picked("https://other.example.net/dav/c/")])
    (saved,) = check(raw(calendar_sources=[moved]), current=cur).calendar_sources
    assert (saved.server, saved.password) == ("https://other.example.net/dav", "new-password")


@pytest.mark.parametrize(("server", "calendar_url"), [
    (NEXTCLOUD, "https://attacker.example.net/c/"),
    (NEXTCLOUD, "https://sub.cloud.example.com/c/"),
    (NEXTCLOUD, "https://p42-caldav.icloud.com/c/"),  # the iCloud exception is for the iCloud server only
    (ICLOUD, "https://evilicloud.com/c/"),
    (ICLOUD, "https://p42-caldav.icloud.com.evil.example/c/"),
    (ICLOUD, "http://p42-caldav.icloud.com/c/"),
    (NEXTCLOUD, "http://cloud.example.com/c/"),
    (NEXTCLOUD, "https://me:pw@cloud.example.com/c/"),
    (NEXTCLOUD, "https://attacker.example.net\\@cloud.example.com/c/"),
    (NEXTCLOUD, "https://cloud.example.com:abc/c/"),
])
def test_a_calendar_url_the_credentials_may_not_reach_is_refused(server, calendar_url):
    patch = raw(calendar_sources=[account(server=server, calendars=[picked(calendar_url)])])
    assert "calendar_sources.0.calendars.0.url" in errors(patch)


@pytest.mark.parametrize(("server", "calendar_url"), [
    (ICLOUD, ICLOUD_HOME),
    (ICLOUD, "https://p42-caldav.icloud.com:443/123/calendars/home/"),
    (NEXTCLOUD, "https://CLOUD.example.com/c/"),
    (NEXTCLOUD, "https://cloud.example.com./c/"),  # the same host to the HTTP client
])
def test_a_calendar_url_the_credentials_may_reach_is_saved(server, calendar_url):
    (saved,) = saved_sources(account(server=server, calendars=[picked(calendar_url)])).calendar_sources
    assert saved.calendars[0].url == calendar_url


@pytest.mark.parametrize("server", [
    "http://cloud.example.com/dav", "cloud.example.com", "ftp://cloud.example.com",
    "https://me:pw@cloud.example.com", "https://", "https://cloud.example.com/a b",
])
def test_a_caldav_server_must_be_a_plain_https_url(server):
    assert "calendar_sources.0.server" in errors(raw(calendar_sources=[account(server=server)]))


@pytest.mark.parametrize(("url", "stored"), [
    ("webcal://p42-caldav.icloud.com/published/x", "https://p42-caldav.icloud.com/published/x"),
    ("WEBCAL://example.com/a.ics?key=1", "https://example.com/a.ics?key=1"),
    ("http://nas.lan/a.ics", "http://nas.lan/a.ics"),
])
def test_a_link_is_stored_with_webcal_as_https(url, stored):
    (saved,) = saved_sources(link(url=url)).calendar_sources
    assert saved.url == stored


@pytest.mark.parametrize("url", ["ftp://x/a.ics", "a.ics", "https://", "https://x/a b.ics", "https://[::1/a.ics",
                                 "https://x:abc/a.ics", "https://x/" + "a" * 3000])
def test_an_unusable_link_is_a_field_error(url):
    assert "calendar_sources.0.url" in errors(raw(calendar_sources=[link(url=url)]))


@pytest.mark.parametrize("secret", [None, ""])
def test_a_new_calendar_source_needs_its_secret(secret):
    found = errors(raw(calendar_sources=[link(url=secret), account(password=secret)]))
    assert {"calendar_sources.0.url", "calendar_sources.1.password"} <= found.keys()


def test_an_absent_secret_keeps_the_stored_one_and_a_given_one_replaces_it():
    cur = saved_sources(link(), account())
    kept = check(raw(calendar_sources=[link("family", url=None), account("cloud", password=None)]), current=cur)
    assert (kept.calendar_sources[0].url, kept.calendar_sources[1].password) == (FEED_URL, PASSWORD)
    new = check(raw(calendar_sources=[link("family", url="https://example.com/new.ics"),
                                      account("cloud", password="rotated")]), current=cur)
    assert (new.calendar_sources[0].url, new.calendar_sources[1].password) == (
        "https://example.com/new.ics", "rotated")


def test_an_empty_secret_never_clears_a_stored_one():
    cur = saved_sources(link(), account())
    patch = raw(calendar_sources=[link("family", url=""), account("cloud", password="")])
    assert {"calendar_sources.0.url", "calendar_sources.1.password"} <= errors(patch, current=cur).keys()


def test_a_secret_is_not_carried_to_a_source_of_another_kind():
    cur = saved_sources(link())
    assert "calendar_sources.0.password" in errors(
        raw(calendar_sources=[account("family", password=None)]), current=cur)


def test_calendar_source_ids_come_from_the_name_and_picked_ids_from_the_url():
    s = saved_sources(link(), link(name="Family", url="https://example.com/b.ics"), link(name="", url=FEED_URL),
                      account())
    assert [c.id for c in s.calendar_sources] == ["family", "family-2", "calendar", "cloud"]
    (cal,) = s.calendar_sources[3].calendars
    assert cal.id == hashlib.sha256(NEXTCLOUD_CAL.encode()).hexdigest()[:12]
    assert check(to_file(s), current=None) == s


def to_file(settings) -> dict:
    from director.settings import to_file_dict

    return to_file_dict(settings)


def test_an_unknown_or_duplicate_calendar_source_id_is_a_field_error():
    cur = saved_sources(link())
    patch = raw(calendar_sources=[link("family", url=None), link("family", url=None), link("nope")])
    assert {"calendar_sources.1.id", "calendar_sources.2.id"} <= errors(patch, current=cur).keys()


def test_the_same_calendar_picked_twice_is_a_field_error():
    patch = raw(calendar_sources=[account(calendars=[picked(), picked()])])
    assert "calendar_sources.0.calendars.1.url" in errors(patch)


def test_calendar_sources_never_put_secrets_on_the_wire():
    from director.settings import to_dict

    s = saved_sources(link(url="https://me:SECRETFEED@nas.lan:8443/a.ics?k=SECRETFEED"), account())
    wire = to_dict(s)["calendar_sources"]
    assert wire[0] == {"id": "family", "kind": "ics", "name": "Family", "host": "nas.lan", "url_set": True}
    assert wire[1] == {
        "id": "cloud", "kind": "caldav", "name": "Cloud", "server": NEXTCLOUD, "username": "me",
        "password_set": True,
        "calendars": [{"id": s.calendar_sources[1].calendars[0].id, "url": NEXTCLOUD_CAL, "name": "Personal",
                       "color": "#ff0000"}]}
    assert "SECRET" not in str(to_dict(s))


def test_a_get_body_sent_straight_back_changes_nothing():
    from director.settings import to_dict

    s = saved_sources(link(), account(), account(name="iCloud", server=ICLOUD, calendars=[picked(ICLOUD_HOME)]))
    assert check(to_dict(s), current=s) == s


def test_calendar_secrets_are_absent_from_reprs_and_errors():
    from director.settings import parse_patch

    patch = raw(calendar_sources=[link(), account()])
    s = check(patch)
    assert "SECRET" not in repr(s) and "SECRET" not in repr(parse_patch(patch))
    bad = [
        raw(calendar_sources=[link(url=FEED_URL + " x"), account(password=PASSWORD, server="http://x")]),
        raw(calendar_sources=[link(url="https://x:SECRET/a.ics"), account(password=[PASSWORD])]),
        raw(calendar_sources=[link(url=[FEED_URL]), account(calendars="nope")]),
        raw(calendar_sources=[link(), account()], retry_count=99),
    ]
    for body in bad:
        with pytest.raises(SettingsInvalid) as exc:
            check(body)
        assert "SECRET" not in str(exc.value) + repr(exc.value) + str(exc.value.fields)
        assert exc.value.__suppress_context__ or exc.value.__context__ is None


def test_calendar_source_field_errors_drop_the_kind_from_the_path():
    found = errors(raw(calendar_sources=[{**account(), "username": 5}]))
    assert "calendar_sources.0.username" in found


@pytest.mark.parametrize(("color", "stored"), [
    ("#FF2968FF", "#FF2968FF"), ("#abc", "#abc"), (None, None), ("red; x", None),
])
def test_an_unrecognised_calendar_colour_is_dropped(color, stored):
    (saved,) = saved_sources(account(calendars=[picked(color=color)])).calendar_sources
    assert saved.calendars[0].color == stored


def test_a_save_without_calendar_sources_keeps_them_and_an_empty_list_clears_them():
    cur = saved_sources(link())
    assert check(raw(), current=cur).calendar_sources == cur.calendar_sources
    assert check(raw(calendar_sources=None), current=cur).calendar_sources == cur.calendar_sources
    assert check(raw(calendar_sources=[]), current=cur).calendar_sources == ()


def test_calendar_sources_are_left_out_of_the_dicts_while_empty():
    from director.settings import from_config, to_dict, to_file_dict

    s = from_config(make_cfg())
    for data in (to_dict(s), to_file_dict(s)):
        assert "calendar_sources" not in data


def picks(n: int) -> list[dict]:
    return [picked(f"{NEXTCLOUD_CAL}{i}/") for i in range(n)]


def test_the_calendar_limit_counts_every_kind_together():
    ha = [f"calendar.c{i}" for i in range(4)]
    at_limit = raw(calendars=ha, calendar_sources=[link(), account(calendars=picks(5))])
    assert check(at_limit).calendar_sources
    over = raw(calendars=ha, calendar_sources=[link(), account(calendars=picks(6))])
    assert errors(over)["calendar_sources"] == "at most 10 calendars"


def test_the_calendar_limit_counts_the_kept_list_when_only_one_side_is_sent():
    cur = saved_sources(account(calendars=picks(9)))
    two = ["calendar.a", "calendar.b"]
    assert errors(raw(calendars=two), current=cur)["calendars"] == "at most 10 calendars"
    ha = check(raw(calendars=two))
    assert errors(raw(calendar_sources=[account(calendars=picks(9))]), current=ha)["calendar_sources"]


def test_more_than_the_maximum_calendar_sources_is_a_field_error():
    accounts = [account(name=f"a{i}", calendars=[]) for i in range(11)]
    assert errors(raw(calendar_sources=accounts))["calendar_sources"] == "at most 10 calendars"


# A native id shaped like an HA entity would be hidden with HA's errors while HA is down.
@pytest.mark.parametrize("name", ["calendar.family", "Calendar.Family", "calendar.", "calendar"])
def test_a_native_source_id_never_looks_like_an_ha_calendar(name):
    s = saved_sources(link(name=name), account(name=name))
    assert not any(c.id.startswith("calendar.") for c in s.calendar_sources)


@pytest.mark.parametrize("current", [None, "saved"])
def test_a_client_id_that_looks_like_an_ha_calendar_is_refused(current):
    cur = None if current is None else saved_sources(link())
    assert "calendar_sources.0.id" in errors(raw(calendar_sources=[link("calendar.family")]), current=cur)


def test_id_assignment_refuses_an_ha_shaped_id_whatever_the_patch_allows():
    from types import SimpleNamespace

    from director.settings import _assign_ids

    found: dict[str, str] = {}
    _assign_ids((SimpleNamespace(id="calendar.family", name="x"),), None, frozenset(), "calendar_sources", found)
    assert "calendar_sources.0.id" in found


def test_an_oversized_pick_list_is_refused_without_examining_the_picks():
    patch = raw(calendar_sources=[account(calendars=[picked("not a url")] * 11)])
    assert errors(patch) == {"calendar_sources.0.calendars": "at most 10 calendars"}


# ---- event cards: the card's player is tracked like any other -------------------------------------


def event_card(**player) -> dict:
    return {"title": "Robin's birthday", "layout": "event",
            "event": {"type": "birthday", "name": "Robin", "player": player}}


def test_an_ha_player_named_only_by_an_event_card_is_tracked():
    s = check(raw(sources=[source("camera"), card_source(name="Party", card=event_card(entity_id="media_player.den"))]))
    assert s.ha_players() == {"media_player.den"}
    assert "media_player.den" in s.ha_entities()


def test_an_event_card_reads_no_entities_of_its_own():
    card = {**event_card(), "image_entity": "camera.porch"}
    del card["event"]["player"]
    s = check(raw(sources=[source("camera"), card_source(card=card)]))
    assert "camera.porch" not in s.ha_entities()


def test_an_event_cards_apple_tv_counts_as_in_use():
    s = check(raw(sources=[source("camera"), card_source(name="Party", card=event_card(device_id="den"))]))
    assert s.uses_apple_tv("den") == (("Party",), ())
    assert s.ha_players() == frozenset()


def test_an_event_card_cannot_name_an_unknown_apple_tv():
    from director.settings import parse_patch, validate

    patch = parse_patch(raw(sources=[source("camera"), card_source(card=event_card(device_id="attic"))]))
    with pytest.raises(SettingsInvalid) as caught:
        validate(patch, make_cfg(), {}, None, apple_tv_ids=frozenset({"den"}))
    assert "sources.1.card.event.player.device_id" in caught.value.fields


def test_ha_entities_include_a_briefing_cards_home_items_and_none_of_its_virtual_ids():
    briefing = {"title": "Morning", "layout": "briefing",
                "briefing": {"temperature_unit": "celsius", "items": [{"entity_id": "sensor.parcels"}]}}

    s = check(raw(sources=[source("camera", crop=dict(CROP)), card_source(card=briefing)]))

    assert s.ha_entities() == frozenset({"sensor.parcels"})
    assert card_entities(s.source("delivery").card) == (
        "briefing.forecast", "briefing.air_quality", "briefing.day", "sensor.parcels")
