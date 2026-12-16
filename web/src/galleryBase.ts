// The settings and inputs the gallery's tests and its Python fixture build every recipe against. Documentation-only
// values (RFC 5737 addresses), since the fixture is committed to a public repo.
import type { PlayerKey, RulesSettings, Source } from './api';
import type { EntityPick, GalleryInputs } from './gallery';

export const CAMERA: Source = { id: 'camera', name: 'Camera', kind: 'stream', url: 'rtsp://198.51.100.5/stream', crop: null };
export const NOW_PLAYING_SOURCE: Source = { id: 'now-playing', name: 'Now Playing', kind: 'now_playing', now_playing: { device_id: 'bedroom' } };

export const BASE: RulesSettings = {
  enabled: true,
  retry_count: 3,
  sources: [CAMERA],
  rules: [],
  map_tiles: { url_template: 'https://tiles.example.invalid/{z}/{x}/{y}.png', attribution: 'Example' },
  icon_storefront: 'us',
};

export const LIVING_ROOM: PlayerKey = { device_id: 'living-room' };
export const KITCHEN_SPEAKER: PlayerKey = { entity_id: 'media_player.kitchen_speaker' };

export const FRONT_DOOR_CAMERA: EntityPick = { entity_id: 'camera.front_door', name: 'Front door' };
export const FRONT_DOOR_BELL: EntityPick = { entity_id: 'event.front_door_doorbell', name: 'Front door doorbell' };
export const FRONT_DOOR_DETECTION: EntityPick = { entity_id: 'event.front_door_smart_detection', name: 'Front door Smart detection' };

export const INPUTS: GalleryInputs = {
  team: { league: 'nba', id: '18', name: 'New York Knicks' },
  player: LIVING_ROOM,
  source: 'camera',
  start: '07:00',
  end: '09:00',
  entities: { camera: FRONT_DOOR_CAMERA, doorbell: FRONT_DOOR_BELL, detection: FRONT_DOOR_DETECTION },
  states: null,
};

// Generic food-order and 3D-printer entities for the card topics.
export const FOOD_ORDER_STATUS: EntityPick = { entity_id: 'sensor.food_order_status', name: 'Food order status' };
export const DELIVERY_INPUTS: GalleryInputs = {
  ...INPUTS,
  entities: {
    status: FOOD_ORDER_STATUS,
    eta: { entity_id: 'sensor.food_eta', name: 'Food ETA' },
    origin: { entity_id: 'sensor.food_restaurant', name: 'Food restaurant' },
    pin: { entity_id: 'sensor.food_dropoff_pin', name: 'Food dropoff PIN' },
    courier: { entity_id: 'device_tracker.food_courier', name: 'Food courier' },
    photo: { entity_id: 'image.food_courier_photo', name: 'Food courier photo' },
  },
};
/** The status entity says which states it can take: the phases and the rule keep only those. */
export const FOOD_ORDER_WITH_OPTIONS: EntityPick = {
  ...FOOD_ORDER_STATUS, options: ['in_the_works', 'picking_up_order', 'out_for_delivery', 'delivered'],
};
export const PROGRESS_INPUTS: GalleryInputs = {
  ...INPUTS,
  entities: {
    status: { entity_id: 'sensor.printer_print_status', name: 'Printer print status' },
    end: { entity_id: 'sensor.printer_end_time', name: 'Printer end time' },
    start: { entity_id: 'sensor.printer_start_time', name: 'Printer start time' },
    percent: { entity_id: 'sensor.printer_print_progress', name: 'Printer print progress' },
    detail1: { entity_id: 'sensor.printer_task_name', name: 'Printer task name' },
    detail2: { entity_id: 'sensor.printer_current_stage', name: 'Printer current stage' },
    backdrop: { entity_id: 'camera.printer_camera', name: 'Printer camera' },
  },
};

/** Freezes `value` and everything in it, so a recipe that mutates its input throws instead of passing. */
export function deepFreeze<T>(value: T): T {
  if (value !== null && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}
