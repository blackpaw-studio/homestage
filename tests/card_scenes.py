"""Fixed card scenes for the render baselines: fake HA, procedural tiles, a fixed clock.

Shared by tests/test_card_render.py and scripts/card-baselines.py so the pinned PNGs and
the test always render the same inputs. Positions are synthetic (not anyone's home).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from director.ha import EntityData
from director.map_tiles import MapTiles
from director.agenda.events import Event, to_attr
from director.briefing.model import DayBriefing, Game
from director.rules import (
    BriefingCard, BriefingItem, Card, CardField, CardMap, CropPatch, DeliveryCard, DeliveryRoles, ProgressRoles,
)
from director.weather.forecast import Day, Forecast, Hour, air_data, forecast_data

FIXTURES = Path(__file__).parent / "fixtures" / "cards"
NOW = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)  # 7:30 PM in New York
TZ = ZoneInfo("America/New_York")
HOME = (41.033944, -122.4309)
COURIER = (41.0434, -122.4193)
SIZE = 1088
TILES = MapTiles(url_template="https://tiles.example/{z}/{x}/{y}.png", attribution="© OpenStreetMap contributors © CARTO")


@dataclass(frozen=True)
class FakeHaView:
    connected: bool = True
    home: tuple[float, float] | None = HOME
    entities: dict[str, EntityData] = field(default_factory=dict)

    def entity(self, entity_id: str) -> EntityData | None:
        return self.entities.get(entity_id) if self.connected else None


def ent(state: str, **attributes: Any) -> EntityData:
    return EntityData(state, MappingProxyType(attributes))


def fake_tile(z: int, x: int, y: int) -> Image.Image:
    """A deterministic dark 'street map' tile: ground, a block grid and one diagonal road."""
    tile = Image.new("RGBA", (256, 256), (22, 22, 26, 255))
    draw = ImageDraw.Draw(tile)
    for i in range(0, 256, 64):
        draw.line([(i + (x % 3) * 8, 0), (i + (x % 3) * 8, 255)], fill=(40, 40, 46, 255), width=3)
        draw.line([(0, i + (y % 3) * 8), (255, i + (y % 3) * 8)], fill=(40, 40, 46, 255), width=3)
    if (x + y) % 2:
        draw.line([(0, 255), (255, 0)], fill=(58, 58, 66, 255), width=6)
    return tile


def photo() -> Image.Image:
    return Image.open(FIXTURES / "photo.png").convert("RGBA")


DELIVERY_ENTITIES = {
    "sensor.order_pin": ent("4471"),
    "sensor.order_eta": ent((NOW + timedelta(minutes=12)).isoformat(), device_class="timestamp"),
    "sensor.order_status": ent("Picked up"),
    "sensor.order_note": ent("unavailable"),
    "device_tracker.courier": ent("not_home", latitude=COURIER[0], longitude=COURIER[1]),
    "image.courier": ent("2026-12-06T00:20:00+00:00"),
}
DELIVERY = Card(
    title="Delivery",
    fields=(CardField(label="PIN", entity_id="sensor.order_pin"),
            CardField(label="Arrives", entity_id="sensor.order_eta"),
            CardField(label="Status", entity_id="sensor.order_status"),
            CardField(label="Note", entity_id="sensor.order_note")),
    highlight_field=0,
    image_entity="image.courier",
    map=CardMap(tracker_entity="device_tracker.courier"),
)
MANY_ENTITIES = {
    "sensor.washer_state": ent("Rinse"),
    "sensor.washer_left": ent("18", unit_of_measurement="min"),
    "sensor.washer_done": ent((NOW + timedelta(minutes=18)).isoformat(), device_class="timestamp"),
    "sensor.washer_temp": ent("40", unit_of_measurement="°C"),
    "sensor.washer_spin": ent("1200", unit_of_measurement="rpm"),
    "sensor.washer_program": ent("Cottons Eco"),
    "sensor.washer_energy": ent("0.42", unit_of_measurement="kWh"),
    "sensor.washer_water": ent("38", unit_of_measurement="L"),
}
LAUNDRY = Card(
    title="Laundry",
    fields=tuple(CardField(label=label, entity_id=eid) for label, eid in (
        ("Cycle", "sensor.washer_state"), ("Time left", "sensor.washer_left"), ("Done", "sensor.washer_done"),
        ("Temperature", "sensor.washer_temp"), ("Spin", "sensor.washer_spin"),
        ("Program", "sensor.washer_program"), ("Energy", "sensor.washer_energy"),
        ("Water", "sensor.washer_water"))),
)

# ---- the progress layout (option A) ---------------------------------------------------

PROGRESS_ENTITIES = {
    **MANY_ENTITIES,
    "sensor.washer_start": ent((NOW - timedelta(minutes=32)).isoformat(), device_class="timestamp"),
    "sensor.washer_percent": ent("40", unit_of_measurement="%"),
}
PROGRESS_FIELDS = tuple(CardField(label=label, entity_id=eid) for label, eid in (
    ("Done", "sensor.washer_done"), ("Started", "sensor.washer_start"), ("Progress", "sensor.washer_percent"),
    ("Cycle", "sensor.washer_state"), ("Program", "sensor.washer_program"), ("Temperature", "sensor.washer_temp"),
    ("Time left", "sensor.washer_left")))
_CYCLE, _PROGRAM, _TEMP = 3, 4, 5


def progress_card(title: str = "Laundry", **roles: Any) -> Card:
    return Card(title=title, fields=PROGRESS_FIELDS, layout="progress",
                progress=ProgressRoles(**{"end": 0, "details": (_CYCLE, _PROGRAM, _TEMP), **roles}))


def progress_scene(card: Card, entities: dict[str, EntityData] | None = None, now: datetime | None = None) -> Scene:
    return Scene(card, FakeHaView(entities=entities or PROGRESS_ENTITIES), image=False, now=now)


# A synthetic print job behind a snapshot: the drawn chamber from scripts/chamber-fixture.py.
PRINT_ENTITIES = {
    "sensor.printer_end": ent((NOW + timedelta(minutes=118)).isoformat(), device_class="timestamp"),
    "sensor.printer_start": ent((NOW - timedelta(minutes=72)).isoformat(), device_class="timestamp"),
    "sensor.printer_task": ent("Stackable boxes"),
    "sensor.printer_layer": ent("Layer 61/270"),
}
PRINT_FIELDS = tuple(CardField(label=label, entity_id=eid) for label, eid in (
    ("Done", "sensor.printer_end"), ("Started", "sensor.printer_start"), ("Task", "sensor.printer_task"),
    ("Layer", "sensor.printer_layer")))


def print_scene(image_entity: str, image_at: datetime | None, image_crop: CropPatch | None = None) -> Scene:
    card = Card(title="Printer", fields=PRINT_FIELDS, layout="progress", image_entity=image_entity,
                image_crop=image_crop, progress=ProgressRoles(end=0, start=1, details=(2, 3)))
    return Scene(card, FakeHaView(entities=PRINT_ENTITIES), picture="chamber-normal.png", image_at=image_at)


# Mirrors the live delivery-app card (/api/settings "delivery" source and HA's sensor.delivery_*): no Courier field, and the PIN an ordinary field rather than the highlight tile.
APP_ENTITIES = {
    "sensor.delivery_order_status": ent("heading_to_store"),
    "sensor.delivery_eta": ent((NOW + timedelta(minutes=16)).isoformat(), device_class="timestamp"),
    "sensor.delivery_restaurant": ent("Corner Noodle Bar"),
    "sensor.delivery_dropoff_pin": ent("31"),
    "device_tracker.delivery_courier": ent("not_home", latitude=COURIER[0], longitude=COURIER[1]),
    "image.delivery_courier_photo": ent("2026-12-06T00:20:00+00:00"),
}
APP_CARD = Card(
    title="Your Dashbird order",
    fields=tuple(CardField(label=label, entity_id=f"sensor.delivery_{key}") for label, key in (
        ("Status", "order_status"), ("ETA", "eta"), ("From", "restaurant"), ("PIN", "dropoff_pin"))),
    image_entity="image.delivery_courier_photo",
    map=CardMap(tracker_entity="device_tracker.delivery_courier"),
)
APP_LONG_NAME = {**APP_ENTITIES,
                      "sensor.delivery_restaurant": ent("Corner Noodle Bar (Harbor Heights)")}


# ---- the delivery layout (direction C), on the mockup's synthetic positions ----------

D_HOME = (41.0, -122.4)  # synthetic positions, not anyone's home
D_STORE = (41.050866, -122.3742)
D_COURIER = {"otw": (41.029863, -122.3804), "near": (41.007864, -122.395), "door": (41.001195, -122.4006)}
D_ETA = datetime(2026, 12, 6, 0, 46, tzinfo=timezone.utc)  # 7:46 PM in New York
D_NOW = {"prep": D_ETA - timedelta(minutes=36), "otw": D_ETA - timedelta(minutes=16),
         "near": D_ETA - timedelta(minutes=4), "door": D_ETA}
STATUS_PHASES = {"confirmed": "preparing", "in_the_works": "preparing", "heading_to_store": "preparing",
                 "picking_up_order": "picking_up", "out_for_delivery": "on_the_way", "arriving_soon": "nearby",
                 "dropoff_arrived": "at_door", "delivered": "at_door", "fulfilled": "at_door",
                 "completed": "at_door"}
DELIVERY_APP = Card(
    title="Your Dashbird order",
    fields=APP_CARD.fields,
    map=CardMap(tracker_entity="device_tracker.delivery_courier"),
    layout="delivery",
    delivery=DeliveryCard(roles=DeliveryRoles(status=0, eta=1, origin=2, pin=3), status_phases=STATUS_PHASES),
)
MAPBOX = MapTiles(url_template="https://tiles.example/{z}/{x}/{y}@2x.png", attribution="© Mapbox © OpenStreetMap")


def delivery_entities(status: str, courier: tuple[float, float] | None, *, restaurant: str = "Corner Noodle Bar",
                      eta: datetime | None = D_ETA, pin: str | None = "31") -> dict[str, EntityData]:
    tracker = ent("not_home", latitude=courier[0], longitude=courier[1]) if courier else ent("not_home")
    return {
        "sensor.delivery_order_status": ent(status, device_class="enum"),
        "sensor.delivery_eta": ent(eta.isoformat() if eta else "unknown", device_class="timestamp"),
        "sensor.delivery_restaurant": ent(restaurant, latitude=D_STORE[0], longitude=D_STORE[1]),
        "sensor.delivery_dropoff_pin": ent(pin or "unknown"),
        "device_tracker.delivery_courier": tracker,
    }


def fake_tile_2x(z: int, x: int, y: int) -> Image.Image:
    """`fake_tile` drawn at 512 px, like an @2x provider tile."""
    tile = Image.new("RGBA", (512, 512), (22, 22, 26, 255))
    draw = ImageDraw.Draw(tile)
    for i in range(0, 512, 128):
        draw.line([(i + (x % 3) * 16, 0), (i + (x % 3) * 16, 511)], fill=(40, 40, 46, 255), width=6)
        draw.line([(0, i + (y % 3) * 16), (511, i + (y % 3) * 16)], fill=(40, 40, 46, 255), width=6)
    if (x + y) % 2:
        draw.line([(0, 511), (511, 0)], fill=(58, 58, 66, 255), width=12)
    return tile


@dataclass(frozen=True)
class Scene:
    card: Card
    ha: FakeHaView
    image: bool = True  # whether the image fetch returned the photo
    tiles: bool = True  # whether tiles are available (False = every tile blank)
    replay_at: datetime | None = None  # a replay frame: photo placeholder, replay tag, T as "now"
    now: datetime | None = None  # "now" for a live frame (default NOW)
    map_tiles: MapTiles = TILES
    retina: bool = False  # @2x tiles (512 px)
    fade_from: str | None = None  # a delivery frame halfway through a crossfade from this phase
    picture: str | None = None  # a drawn chamber fixture (tests/fixtures/<name>) instead of the default photo
    image_at: datetime | None = None  # when a camera still was taken (the "Snapshot" chip)


def delivery_scene(key: str, status: str, courier: tuple[float, float] | None, **kw: Any) -> Scene:
    tiles = kw.pop("tiles", True)
    map_tiles = kw.pop("map_tiles", MAPBOX)
    fade_from = kw.pop("fade_from", None)
    ha = FakeHaView(home=kw.pop("home", D_HOME), connected=kw.pop("connected", True),
                    entities=delivery_entities(status, courier, **kw))
    return Scene(DELIVERY_APP, ha, image=False, tiles=tiles, now=D_NOW[key], map_tiles=map_tiles, retina=True,
                 fade_from=fade_from)


# ---- the agenda card (the approved "Up Next" mock): Monday morning, 9:42 in New York ----------------------------

AGENDA_NOW = datetime(2026, 12, 21, 14, 42, tzinfo=timezone.utc)
AGENDA_CARD = Card(title="Agenda", layout="agenda")


def _agenda_event(summary: str, start: float, end: float) -> Event:
    def at(hours: float) -> datetime:
        return datetime(2026, 12, 21, int(hours), round(hours % 1 * 60), tzinfo=TZ)

    return Event(summary, at(start), at(end), False)


def _agenda_all_day(summary: str) -> Event:
    return Event(summary, datetime(2026, 12, 21, tzinfo=TZ), datetime(2026, 12, 22, tzinfo=TZ), True)


def agenda_scene(*events: Event) -> Scene:
    day = EntityData(str(len(events)), MappingProxyType({"events": [to_attr(e) for e in events]}))
    return Scene(AGENDA_CARD, FakeHaView(entities={"agenda.today": day}), image=False, now=AGENDA_NOW)


AGENDA_DAY = (_agenda_all_day("Mom's birthday"), _agenda_event("School drop-off", 8.5, 9),
              _agenda_event("Standup", 9.5, 10), _agenda_event("Lunch with Alex", 12, 13),
              _agenda_event("Dentist", 15.25, 16), _agenda_event("Dinner reservation", 19, 21))
AGENDA_BUSY = (_agenda_all_day("Mom's birthday"), _agenda_all_day("Trash day"), _agenda_event("Gym", 7, 8),
               _agenda_event("School drop-off", 8.5, 9), _agenda_event("Standup", 9.5, 10),
               _agenda_event("Design review", 11, 12), _agenda_event("Lunch with Alex", 12, 13),
               _agenda_event("1:1 with Jordan", 13.5, 14), _agenda_event("Dentist", 15.25, 16),
               _agenda_event("Pick up dry cleaning", 17.5, 18), _agenda_event("Dinner reservation", 19, 21))


# ---- the briefing card (the approved mocks): 7:12 in the morning, all data invented ----------------------------

BRIEFING_ITEMS = (BriefingItem(entity_id="sensor.trash", label="Trash"), BriefingItem(entity_id="sensor.packages"),
                  BriefingItem(entity_id="sensor.air_filter", label="Air filter"))
BRIEFING_CARD = Card(title="Morning briefing", layout="briefing",
                     briefing=BriefingCard(temperature_unit="fahrenheit", items=BRIEFING_ITEMS))


@dataclass(frozen=True)
class BriefingDayPlan:
    """One invented day, in °F and local hours."""

    day: datetime  # local midnight
    temp: float
    code: int
    temps: tuple[float, ...]  # hourly from 6 AM to 10 PM
    chances: tuple[int, ...]  # of rain, for the same hours
    sun: tuple[float, float]  # sunrise and sunset
    days: tuple[tuple[int, float, float], ...]  # (code, high, low) for today and the next three
    events: tuple[tuple[str, float], ...] = ()
    tomorrow: tuple[str, float] | None = None
    games: tuple[tuple[str, float], ...] = ()
    home: tuple[tuple[str, str], ...] = ()
    uv: float = 3.0
    aqi: int = 40
    wet_code: int = 61  # what the likely hours bring


def _celsius(fahrenheit: float) -> float:
    return (fahrenheit - 32) * 5 / 9


def briefing_entities(plan: BriefingDayPlan) -> dict[str, EntityData]:
    def at(hours: float, days: int = 0) -> datetime:
        return plan.day + timedelta(days=days, minutes=round(hours * 60))

    hours = tuple(Hour(at(6 + i), _celsius(temp), chance, plan.wet_code if chance else 3)
                  for i, (temp, chance) in enumerate(zip(plan.temps, plan.chances, strict=True)))
    days = tuple(Day(at(0, i).date(), code, _celsius(high), _celsius(low), plan.uv, *(at(h, i) for h in plan.sun))
                 for i, (code, high, low) in enumerate(plan.days))
    events = tuple(Event(title, at(start), at(start + 1), False) for title, start in plan.events)
    first = None if plan.tomorrow is None else Event(plan.tomorrow[0], at(plan.tomorrow[1], 1),
                                                     at(plan.tomorrow[1] + 1, 1), False)
    games = tuple(Game(title, at(start)) for title, start in plan.games)
    return {"briefing.forecast": forecast_data(Forecast(_celsius(plan.temp), plan.code, True, hours, days)),
            "briefing.air_quality": air_data(plan.aqi),
            "briefing.day": ent(str(len(events)), day=DayBriefing(events, True, first, games)),
            **{entity_id: ent(state) for entity_id, state in plan.home}}


def briefing_scene(plan: BriefingDayPlan) -> Scene:
    return Scene(BRIEFING_CARD, FakeHaView(entities=briefing_entities(plan)), image=False,
                 now=plan.day + timedelta(hours=7, minutes=12))


BRIEFING_TYPICAL = BriefingDayPlan(
    datetime(2027, 3, 10, tzinfo=TZ), 48, 3,
    (47, 48, 49, 51, 53, 55, 56, 57, 57, 55, 52, 50, 48, 47, 46, 44, 43),
    (0, 0, 5, 5, 5, 10, 10, 10, 15, 60, 75, 80, 80, 70, 55, 35, 20), (6.25, 17.95),
    ((61, 57, 41), (61, 52, 43), (2, 55, 39), (0, 61, 42)),
    (("Team check-in", 9.5), ("Haircut", 12.25), ("School concert", 18)), ("Vet appointment", 8.5),
    (("Harbor at Summit", 19 + 5 / 60),), (("sensor.trash", "tonight"),))
BRIEFING_PACKED = BriefingDayPlan(
    datetime(2027, 7, 15, tzinfo=TZ), 81, 0,
    (79, 81, 83, 86, 89, 91, 93, 95, 96, 96, 95, 93, 91, 88, 85, 83, 81), (0,) * 12 + (5, 10, 10, 10, 5),
    (5 + 37 / 60, 20 + 26 / 60), ((0, 96, 77), (95, 91, 74), (2, 86, 70), (0, 84, 68)),
    (("Quarterly planning review with the design team", 8.5), ("Interview panel for the workshop lead", 10),
     ("Lunch and garden tour with the neighbors", 12), ("Car service drop-off and tire rotation", 13.5),
     ("Budget walkthrough", 15), ("Swim lessons", 16.5), ("Parent committee meeting", 18), ("Book club", 20)),
    ("School run", 8), (("Harbor vs Ridge", 19 + 5 / 60), ("Summit at Lakes", 20 + 40 / 60)),
    (("sensor.trash", "tonight"), ("sensor.packages", "2 packages"), ("sensor.air_filter", "due")), uv=9, aqi=162)
BRIEFING_EMPTY = BriefingDayPlan(
    datetime(2027, 10, 17, tzinfo=TZ), 52, 0,
    (50, 52, 54, 57, 60, 62, 64, 66, 66, 66, 64, 61, 58, 56, 54, 52, 50), (0,) * 17, (7 + 8 / 60, 18.2),
    ((0, 66, 47), (0, 67, 48), (2, 63, 50), (61, 58, 49)), tomorrow=("Team check-in", 9.5))

SCENES: dict[str, Scene] = {
    "map-highlight-image": Scene(DELIVERY, FakeHaView(entities=DELIVERY_ENTITIES)),
    "map-no-image": Scene(DELIVERY, FakeHaView(entities=DELIVERY_ENTITIES), image=False),
    "map-blank-tiles": Scene(DELIVERY, FakeHaView(entities=DELIVERY_ENTITIES), tiles=False),
    "nomap-many": Scene(LAUNDRY, FakeHaView(entities=MANY_ENTITIES), image=False),
    "nomap-highlight": Scene(DELIVERY.model_copy(update={"map": None}), FakeHaView(entities=DELIVERY_ENTITIES)),
    "waiting": Scene(DELIVERY, FakeHaView(connected=False)),
    "replay-map-photo": Scene(DELIVERY, FakeHaView(entities=DELIVERY_ENTITIES), replay_at=NOW),
    "app-map": Scene(APP_CARD, FakeHaView(entities=APP_ENTITIES)),
    "app-nomap": Scene(APP_CARD.model_copy(update={"map": None}), FakeHaView(entities=APP_ENTITIES)),
    "app-long-name": Scene(APP_CARD, FakeHaView(entities=APP_LONG_NAME)),
    "app-no-photo": Scene(APP_CARD, FakeHaView(entities=APP_ENTITIES), image=False),
    "delivery-prep": delivery_scene("prep", "picking_up_order", None),
    "delivery-preparing": delivery_scene("prep", "heading_to_store", None),
    "delivery-otw": delivery_scene("otw", "out_for_delivery", D_COURIER["otw"]),
    "delivery-near": delivery_scene("near", "out_for_delivery", D_COURIER["near"]),
    "delivery-door": delivery_scene("door", "dropoff_arrived", D_COURIER["door"]),
    "delivery-otw-near-fade": delivery_scene("near", "out_for_delivery", D_COURIER["near"], fade_from="on_the_way"),
    "delivery-no-map": delivery_scene("otw", "out_for_delivery", D_COURIER["otw"],
                                      map_tiles=MapTiles(url_template="https://t.example/{z}/{x}/{y}?key={key}")),
    "delivery-long-origin": delivery_scene("otw", "out_for_delivery", D_COURIER["otw"],
                                           restaurant="The Extraordinarily Long Named Neighbourhood Diner & Grill"),
    "delivery-no-eta": delivery_scene("otw", "out_for_delivery", D_COURIER["otw"], eta=None),
    "delivery-waiting": delivery_scene("otw", "out_for_delivery", D_COURIER["otw"], connected=False),
    "progress-start-end": progress_scene(progress_card(start=1)),
    "progress-percent": progress_scene(progress_card(percent=2)),
    "progress-minutes": progress_scene(progress_card(end=6)),
    "progress-finished": progress_scene(progress_card(start=1), now=NOW + timedelta(minutes=23)),
    "progress-long-detail": progress_scene(progress_card(start=1), {
        **PROGRESS_ENTITIES, "sensor.washer_program": ent("Delicates, Wool & Hand Wash, Extra Rinse and Gentle Spin")}),
    "progress-plain": progress_scene(progress_card("Dishwasher", percent=2)),
    "agenda-day": agenda_scene(*AGENDA_DAY),
    "agenda-busy": agenda_scene(*AGENDA_BUSY),
    "agenda-single": agenda_scene(_agenda_event("Dentist", 15.25, 16)),
    "briefing-typical": briefing_scene(BRIEFING_TYPICAL),
    "briefing-packed": briefing_scene(BRIEFING_PACKED),
    "briefing-empty": briefing_scene(BRIEFING_EMPTY),
    "progress-image": print_scene("image.printer_snapshot", None),
    "progress-camera": print_scene("camera.printer", NOW - timedelta(minutes=1)),
    # A bottom-anchored 400 px square of the 960x540 chamber, centred on the part: the print shows above the block.
    "progress-camera-crop": print_scene("camera.printer", NOW - timedelta(minutes=1), CropPatch(x=280, y=140, size=400)),
}


# ---- the live-video panel (2B) over the drawn chamber ------------------------------------------

@dataclass(frozen=True)
class PanelScene:
    card: Card
    ha: FakeHaView
    picture: str  # a drawn chamber fixture: the video frame under the panel


@dataclass(frozen=True)
class PanelFrame:
    image: Image.Image


PANEL_CARD = Card(title="Printer", fields=PRINT_FIELDS, layout="progress",
                  progress=ProgressRoles(end=0, start=1, details=(2, 3)))
PANEL_SCENES: dict[str, PanelScene] = {
    "panel-dark": PanelScene(PANEL_CARD, FakeHaView(entities=PRINT_ENTITIES), "chamber-dark.png"),
    "panel-bright": PanelScene(PANEL_CARD, FakeHaView(entities=PRINT_ENTITIES), "chamber-bright.png"),
    "panel-no-end": PanelScene(PANEL_CARD, FakeHaView(entities={**PRINT_ENTITIES, "sensor.printer_end": ent("unavailable")}),
                               "chamber-normal.png"),
}


def simulate_frost(video: Image.Image, overlay: Image.Image) -> Image.Image:
    """What ffmpeg's composite looks like, drawn with Pillow: the video's centred square at the frame size,
    its panel box blurred and clipped by the strip's alpha, then the overlay on top. It stands for the
    design only; ffmpeg's yuv420 output is not pixel-identical."""
    from PIL import ImageFilter

    from director.card.panel_layout import FROST_SIGMA, PH, PW, PX, PY
    from director.card.render import _square

    base = _square(video).convert("RGB").resize((SIZE, SIZE), Image.LANCZOS)
    blurred = base.crop((PX, PY, PX + PW, PY + PH)).filter(ImageFilter.GaussianBlur(FROST_SIGMA))
    base.paste(blurred, (PX, PY), overlay.crop((0, SIZE, PW, SIZE + PH)).getchannel("A"))
    return Image.alpha_composite(base.convert("RGBA"), overlay.crop((0, 0, SIZE, SIZE))).convert("RGB")


def panel_overlay(scene: PanelScene) -> Image.Image:
    """The scene's RGBA overlay frame, before it goes over any video."""
    from director.card.panel_render import PanelRenderer
    from director.card.progress_state import panel_content

    return PanelRenderer().render(panel_content(scene.card, scene.ha, NOW, TZ))


def render_panel_scene(scene: PanelScene) -> PanelFrame:
    overlay = panel_overlay(scene)
    video = Image.open(FIXTURES.parent / scene.picture).convert("RGB")
    return PanelFrame(simulate_frost(video, overlay))


def baseline_path(name: str) -> Path:
    return FIXTURES / f"{name}.png"


def _picture(scene: Scene) -> Image.Image:
    if scene.picture is None:
        return photo()
    return Image.open(FIXTURES.parent / scene.picture).convert("RGBA")


def render_scene(scene: Scene, size: int = SIZE):
    """Render one scene with the real CardRenderer and the fixed inputs above.

    A replay scene takes the replay paint path: the photo placeholder in the image slot,
    the replay tag on the frame, and the replayed instant as "now"."""
    from dataclasses import replace

    from director.card.render import CardRenderer
    from director.card.replay import PLACEHOLDER_PX
    from director.card.replay_paint import photo_placeholder, replay_tag

    draw_tile = fake_tile_2x if scene.retina else fake_tile
    tile = (lambda z, x, y: draw_tile(z, x, y)) if scene.tiles else (lambda z, x, y: None)
    replay = scene.replay_at is not None
    picture = photo_placeholder(PLACEHOLDER_PX) if replay else _picture(scene) if scene.image else None
    now = scene.replay_at or scene.now or NOW
    renderer = CardRenderer(size, TZ)
    motion = None
    if scene.fade_from is not None:  # settle on the new phase, then rewind its fade to the halfway point
        from director.card.delivery_render import CROSSFADE_S, Fade

        settled = renderer.render(scene.card, scene.ha, now, image=picture, tile=tile, map_tiles=scene.map_tiles,
                                  api_key=None).motion
        motion = replace(settled, fade=Fade(scene.fade_from, now - timedelta(seconds=CROSSFADE_S / 2)))
    result = renderer.render(scene.card, scene.ha, now, image=picture, tile=tile, map_tiles=scene.map_tiles,
                             api_key=None, motion=motion, image_at=scene.image_at)
    return replace(result, image=replay_tag(result.image, scene.replay_at, TZ)) if replay else result


# ---- two activities at once in the header (the design mock's cases) ----------------------------------------

@dataclass(frozen=True)
class HeaderPairScene:
    case: str  # a tests/pair_cases.py case
    at: str  # a tests/test_header_island.py TIMES key
    clock: bool


HEADER_PAIR_SCENES: dict[str, HeaderPairScene] = {
    f"header-pair-{case}-{at.replace(':', '')}-{'clock' if clock else 'noclock'}": HeaderPairScene(case, at, clock)
    for case in ("alert+rain", "rain+alert", "score+text", "text+score")
    for at in ("9:14", "10:30") for clock in (True, False)
}


def header_backdrop() -> Image.Image:
    """A soft, uneven synthetic backdrop for the header band, so the islands' edges show against light and dark."""
    import math

    from PIL import ImageDraw, ImageFilter

    from director.card.header.tokens import FRAME, RESERVE

    w, h = FRAME, RESERVE + 10
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            v = 72 + 55 * math.sin(x / 170) * math.cos(y / 90) + 0.05 * x
            px[x, y] = (int(v), int(v * 0.98), int(v * 0.95))
    draw = ImageDraw.Draw(img)
    for cx, cy, r, c in ((260, 40, 120, (205, 205, 200)), (720, 150, 90, (180, 182, 186)),
                         (980, 20, 80, (215, 212, 205))):
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=c)
    return img.filter(ImageFilter.GaussianBlur(22))


def render_header_pair_scene(scene: HeaderPairScene) -> PanelFrame:
    """The header band, with both islands at rest, over the backdrop."""
    from director.card.header.paint import paint_header
    from tests.pair_cases import CASES
    from tests.test_header_island import TIMES, Ha, header

    now = TIMES[scene.at]
    activities, data = CASES[scene.case](now)
    ha = Ha(**{entity.replace(".", "__"): value for entity, value in data.items()})
    pose = header(*activities, ha=ha, clock=scene.clock).pose(now, None)
    return PanelFrame(paint_header(header_backdrop(), pose))
