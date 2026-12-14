"""The four two-at-once cases of the design mock, as real activities over fake Home Assistant data.

Each case is (activities in list order, the entities they read). The first is the primary, the second the compact.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import MappingProxyType

from director.activities.model import Activity
from director.ha import EntityData
from tests.test_header_alert import activity as alert_activity
from tests.test_header_alert import wire
from tests.test_header_island import cover, garage
from tests.test_header_rain import entity as rain_entity
from tests.test_header_rain import rain_activity, storm
from tests.test_header_score import game, score_activity

CaseData = tuple[tuple[Activity, ...], dict[str, EntityData]]


def _alerts(now: datetime, event: str, severity: str) -> EntityData:
    # Ends later today in New York at both 9:14 and 10:30 PM, so the subtitle reads "until 11:45 PM".
    alert = wire(event=event, severity=severity, onset=now - timedelta(hours=2),
                 ends=now.replace(hour=4, minute=45))
    return EntityData("1", MappingProxyType({"alerts": [alert]}))


def alert_rain(now: datetime) -> CaseData:
    return ((alert_activity(), rain_activity()),
            {"nws.alerts": _alerts(now, "Wind Advisory", "Moderate"), "sensor.rain": rain_entity(now, storm())})


def rain_alert(now: datetime) -> CaseData:
    return ((rain_activity(), alert_activity()),
            {"sensor.rain": rain_entity(now, storm()), "nws.alerts": _alerts(now, "Winter Storm Warning", "Severe")})


def score_text(now: datetime) -> CaseData:
    return ((score_activity(), garage(symbol="bell")),
            {"sensor.game": game(), "cover.garage": cover(changed=now - timedelta(minutes=14))})


def text_score(now: datetime) -> CaseData:
    return ((garage(), score_activity()),
            {"cover.garage": cover(changed=now - timedelta(minutes=14)), "sensor.game": game()})


CASES = {"alert+rain": alert_rain, "rain+alert": rain_alert, "score+text": score_text, "text+score": text_score}
