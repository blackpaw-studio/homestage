"""The weather settings: the provider choice and the write-only Pirate Weather key."""

import logging

import pytest

from director.settings import SettingsPatch, from_config, parse_patch, to_dict, to_file_dict
from tests.test_settings import check, errors, make_cfg, raw, source, CROP

KEY = "s3cretKEY-0123456789"
SENT = {"provider": "auto", "pirate_weather_key": KEY}


def saved(weather=None, current="default", **extra):
    patch = raw(sources=[source("camera", crop=dict(CROP))], **extra, **({} if weather is None else {"weather": weather}))
    return check(patch, current=from_config(make_cfg()) if current == "default" else current)


def test_the_weather_settings_default_to_auto_with_no_key() -> None:
    weather = from_config(make_cfg()).weather
    assert (weather.provider, weather.pirate_weather_key) == ("auto", None)


def test_a_save_sets_the_provider_and_the_key() -> None:
    weather = saved({"provider": "open-meteo", "pirate_weather_key": KEY}).weather
    assert (weather.provider, weather.pirate_weather_key) == ("open-meteo", KEY)


def test_a_save_without_weather_keeps_what_is_stored() -> None:
    first = saved(SENT)
    assert saved(current=first).weather == first.weather


def test_an_absent_or_null_key_keeps_it_and_an_empty_one_removes_it() -> None:
    first = saved(SENT)
    assert saved({"provider": "open-meteo"}, current=first).weather.pirate_weather_key == KEY
    assert saved({"provider": "auto", "pirate_weather_key": None}, current=first).weather.pirate_weather_key == KEY
    assert saved({"provider": "auto", "pirate_weather_key": ""}, current=first).weather.pirate_weather_key is None


def test_another_sections_save_keeps_the_key() -> None:
    first = saved(SENT)
    again = saved(current=first, retry_count=2)
    assert again.weather.pirate_weather_key == KEY


def test_the_wire_shape_says_a_key_is_set_and_hints_its_last_four_characters_but_never_holds_it() -> None:
    data = to_dict(saved(SENT))
    assert data["weather"] == {"provider": "auto", "key_set": True, "key_hint": KEY[-4:]}
    assert KEY not in repr(data)


def test_the_wire_shape_leaves_weather_out_at_its_default() -> None:
    assert "weather" not in to_dict(from_config(make_cfg()))
    assert "weather" not in to_file_dict(from_config(make_cfg()))


def test_a_provider_with_no_key_is_not_a_default_and_says_no_key() -> None:
    assert to_dict(saved({"provider": "open-meteo"}))["weather"] == {"provider": "open-meteo", "key_set": False,
                                                                     "key_hint": None}


def test_the_file_shape_holds_the_key_and_round_trips() -> None:
    first = saved(SENT)
    file = to_file_dict(first)
    assert file["weather"]["pirate_weather_key"] == KEY
    assert check(file, current=None).weather == first.weather


def test_a_get_body_can_be_sent_straight_back_without_touching_the_key() -> None:
    first = saved(SENT)
    echoed = {**to_dict(first)}
    assert saved(echoed["weather"], current=first).weather.pirate_weather_key == KEY


@pytest.mark.parametrize("bad", ["short", "has space!!", "x" * 129, "ключ-ключ-ключ"])
def test_a_malformed_key_is_a_field_error_that_does_not_echo_it(bad) -> None:
    fields = errors(raw(sources=[source("camera", crop=dict(CROP))], weather={"provider": "auto", "pirate_weather_key": bad}))
    assert set(fields) == {"weather.pirate_weather_key"} and bad not in fields["weather.pirate_weather_key"]


def test_an_unknown_provider_is_a_field_error() -> None:
    fields = errors(raw(sources=[source("camera", crop=dict(CROP))], weather={"provider": "darksky"}))
    assert "weather.provider" in fields


def test_the_key_never_appears_in_a_repr_or_a_validation_error() -> None:
    patch_raw = raw(sources=[source("camera", crop=dict(CROP))], weather=SENT)
    assert KEY not in repr(parse_patch(patch_raw)) and KEY not in repr(saved(SENT))
    bad = raw(sources=[source("camera", crop=dict(CROP))], weather={"provider": "nope", "pirate_weather_key": KEY})
    assert KEY not in repr(errors(bad))


def test_validation_logs_nothing_that_holds_the_key(caplog) -> None:
    with caplog.at_level(logging.DEBUG):
        saved(SENT)
        errors(raw(sources=[source("camera", crop=dict(CROP))], weather={"provider": "nope", "pirate_weather_key": KEY}))
    assert KEY not in caplog.text


# ---- the key check -----------------------------------------------------------------------------------

import asyncio

from director.weather.check import pirate_key_checker
from director.weather.fetch import WeatherFetchFailed, WeatherReply


def check_with(reply) -> str:
    async def fetch(key, lat, lon):
        if isinstance(reply, Exception):
            raise reply
        return reply

    return asyncio.run(pirate_key_checker(fetch)(KEY, 41.0, -122.4))


@pytest.mark.parametrize("reply,outcome", [
    (WeatherReply(200, b"{}"), "ok"), (WeatherReply(401, b""), "rejected"), (WeatherReply(403, b""), "rejected"),
    (WeatherReply(429, b""), "unreachable"), (WeatherReply(500, b""), "unreachable"),
    (WeatherFetchFailed("TimeoutError"), "unreachable"),
])
def test_the_key_check_tells_a_rejected_key_from_an_unreachable_service(reply, outcome) -> None:
    assert check_with(reply) == outcome
