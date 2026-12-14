"""Open-Meteo and Pirate Weather: the request each is sent and the replies reduced to (bucket start, mm/h)."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest

from director.http_get import Reply
from director.app_icons.fetch import FetchFailed
from director.weather.fetch import (
    WeatherFetchFailed, om_url, open_meteo_fetch, pirate_fetch, pw_url, MAX_BODY_BYTES,
)
from director.weather.parse import WeatherParseError, parse_open_meteo, parse_pirate

FIXTURES = Path(__file__).parent / "fixtures" / "weather"
LA = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc
LAT, LON = 41.0, -122.4
KEY = "k3y0123456789abcd"  # not a real key


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# ---- Open-Meteo ----------------------------------------------------------------------------------------

def test_the_open_meteo_request_asks_for_quarter_hour_steps_in_unixtime_with_one_past_and_eight_ahead() -> None:
    url = urlparse(om_url(LAT, LON))
    query = parse_qs(url.query)
    assert (url.scheme, url.netloc, url.path) == ("https", "api.open-meteo.com", "/v1/forecast")
    assert query["minutely_15"] == ["precipitation,precipitation_probability"]
    assert query["past_minutely_15"] == ["1"] and query["forecast_minutely_15"] == ["8"]
    assert query["timeformat"] == ["unixtime"] and query["latitude"] == ["41.0000"]


def test_a_step_is_stamped_at_its_start_because_open_meteo_labels_the_interval_end() -> None:
    parsed = parse_open_meteo(fixture("open_meteo.json"), LA)
    # The first label is 18:15 UTC: the 15 minutes before it, so the bucket starts at 18:00 UTC.
    assert parsed[0][0] == datetime(2026, 12, 14, 18, 0, tzinfo=UTC)
    assert parsed[0][0].utcoffset() == timedelta(hours=-8)  # carried in the home's zone


def test_a_fifteen_minute_total_becomes_an_hourly_rate() -> None:
    parsed = parse_open_meteo(fixture("open_meteo.json"), LA)
    assert [round(mm, 3) for _, mm in parsed] == [0.0, 0.4, 1.2, 4.8, 0.0]  # 0.0, 0.1, 0.3, (null), 1.2, 0.0 mm x4


def test_a_null_step_is_skipped_and_leaves_a_gap() -> None:
    starts = [at.astimezone(UTC).minute for at, _ in parse_open_meteo(fixture("open_meteo.json"), LA)]
    assert len(starts) == 5  # six steps, one null


def test_steps_across_the_fall_back_hour_stay_in_order_with_the_right_offsets() -> None:
    parsed = parse_open_meteo(fixture("open_meteo_dst.json"), LA)
    assert [at.timestamp() for at, _ in parsed] == sorted(at.timestamp() for at, _ in parsed)
    assert [at.isoformat()[-6:] for at, _ in parsed] == ["-07:00"] * 4 + ["-08:00"] * 2
    assert [at.strftime("%H:%M") for at, _ in parsed][3:5] == ["01:45", "01:00"]


@pytest.mark.parametrize("body", [
    b"not json", b"[]", b'{"minutely_15": 3}', b'{"minutely_15": {"time": [1]}}',
    b'{"minutely_15": {"time": [1, 2], "precipitation": [0.0]}}',
    b'{"minutely_15": {"time": ["x"], "precipitation": [0.0]}}',
])
def test_a_malformed_open_meteo_body_is_a_parse_error(body: bytes) -> None:
    with pytest.raises(WeatherParseError):
        parse_open_meteo(body, LA)


def test_a_non_finite_or_negative_amount_is_dropped_not_drawn() -> None:
    body = b'{"minutely_15": {"time": [1797271200, 1797272100, 1797273000], "precipitation": [-1.0, NaN, 1.0]}}'
    assert [mm for _, mm in parse_open_meteo(body, LA)] == [4.0]


@pytest.mark.parametrize("stamp", ["1797271200000", "99999999999999999999999999", "-99999999999999"])
def test_an_out_of_range_open_meteo_time_is_a_parse_error(stamp: str) -> None:
    body = ('{"minutely_15": {"time": [%s], "precipitation": [1.0]}}' % stamp).encode()
    with pytest.raises(WeatherParseError):
        parse_open_meteo(body, LA)


@pytest.mark.parametrize("amount", ["1e308", "Infinity", "1" + "0" * 400])
def test_a_huge_open_meteo_amount_is_dropped_not_an_escaping_error(amount: str) -> None:
    body = ('{"minutely_15": {"time": [1797271200, 1797272100], "precipitation": [%s, 1.0]}}' % amount).encode()
    assert [mm for _, mm in parse_open_meteo(body, LA)] == [4.0]


# ---- Pirate Weather ------------------------------------------------------------------------------------

def test_the_pirate_request_is_metric_and_asks_for_the_minutely_block_only() -> None:
    url = urlparse(pw_url(KEY, LAT, LON))
    query = parse_qs(url.query)
    assert (url.netloc, url.path) == ("api.pirateweather.net", f"/forecast/{KEY}/41.0000,-122.4000")
    assert query["units"] == ["si"] and query["exclude"] == ["currently,hourly,daily,alerts"]


def test_pirate_minutes_are_read_as_given_in_mm_per_hour() -> None:
    parsed = parse_pirate(fixture("pirate.json"), LA)
    assert [mm for _, mm in parsed] == [0.0, 0.2, 1.5, 0.0]  # the null minute is skipped
    assert parsed[0][0] == datetime(2026, 12, 14, 18, 0, tzinfo=UTC) and parsed[0][0].utcoffset() == timedelta(hours=-8)


@pytest.mark.parametrize("body", [b"nope", b"{}", b'{"minutely": {"data": "x"}}', b'{"minutely": {"data": [{"time": "x"}]}}'])
def test_a_malformed_pirate_body_is_a_parse_error(body: bytes) -> None:
    with pytest.raises(WeatherParseError):
        parse_pirate(body, LA)


@pytest.mark.parametrize("stamp", ["1797271200000", "99999999999999999999999999"])
def test_an_out_of_range_pirate_time_is_a_parse_error(stamp: str) -> None:
    body = ('{"minutely": {"data": [{"time": %s, "precipIntensity": 1.0}]}}' % stamp).encode()
    with pytest.raises(WeatherParseError):
        parse_pirate(body, LA)


@pytest.mark.parametrize("amount", ["Infinity", "1" + "0" * 400])
def test_a_huge_pirate_amount_is_dropped_not_an_escaping_error(amount: str) -> None:
    body = ('{"minutely": {"data": [{"time": 1797271200, "precipIntensity": %s}, '
            '{"time": 1797271260, "precipIntensity": 2.0}]}}' % amount).encode()
    assert [mm for _, mm in parse_pirate(body, LA)] == [2.0]


# ---- fetch ---------------------------------------------------------------------------------------------

class Get:
    def __init__(self, reply=Reply(200, b"{}")) -> None:
        self.reply, self.urls = reply, []

    async def __call__(self, url: str) -> Reply:
        self.urls.append(url)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_the_open_meteo_fetch_asks_for_the_point_and_returns_status_and_body() -> None:
    get = Get(Reply(200, b"abc"))
    reply = asyncio.run(open_meteo_fetch(get)(LAT, LON))
    assert (reply.status, reply.body) == (200, b"abc") and get.urls == [om_url(LAT, LON)]


def test_the_pirate_fetch_puts_the_key_in_the_path_it_asks() -> None:
    get = Get()
    asyncio.run(pirate_fetch(get)(KEY, LAT, LON))
    assert get.urls == [pw_url(KEY, LAT, LON)]


@pytest.mark.parametrize("make", [lambda g: open_meteo_fetch(g)(LAT, LON), lambda g: pirate_fetch(g)(KEY, LAT, LON)])
def test_a_failed_request_raises_without_the_url_or_the_key(make) -> None:
    with pytest.raises(WeatherFetchFailed) as exc:
        asyncio.run(make(Get(FetchFailed("ClientConnectorError"))))
    assert str(exc.value) == "ClientConnectorError" and KEY not in repr(exc.value)
    assert exc.value.__cause__ is None and exc.value.__suppress_context__


def test_the_body_cap_is_small_because_a_minutely_block_is() -> None:
    assert MAX_BODY_BYTES <= 256 * 1024
