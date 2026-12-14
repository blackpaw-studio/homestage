"""effective_location and the live location provider."""

from dataclasses import replace

from director.config import LocationConfig
from director.location import effective_location
from director.settings import from_config
from tests.test_settings import make_cfg

CFG = make_cfg()
OVERRIDE = LocationConfig(lat=41.2, lon=-122.6, tz="America/Denver")


def test_the_yaml_location_is_the_default():
    assert effective_location(CFG, from_config(CFG)) == CFG.location


def test_a_settings_override_wins_over_the_yaml():
    assert effective_location(CFG, replace(from_config(CFG), location=OVERRIDE)) == OVERRIDE
