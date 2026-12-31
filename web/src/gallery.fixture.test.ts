// The Python side (tests/test_gallery_fixture.py) validates exactly these bytes against the real settings
// validator. Regenerate with `UPDATE_GALLERY_FIXTURE=1 npx vitest run src/gallery.fixture.test.ts`; without it this
// fails when gallery.ts changed and the committed file didn't, so a recipe can't drift from the server's rules.
import fs from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { Activity, Rule, RulesSettings, Source } from './api';
import { MAX_ACTIVITIES, SPORTS_LEAGUES } from './activitiesForm';
import { RECIPES, type GalleryContext, type GalleryInputs } from './gallery';
import { TOPICS, buildTopic } from './galleryTopics';
import { BASE, DELIVERY_INPUTS, FOOD_ORDER_WITH_OPTIONS, INPUTS, KITCHEN_SPEAKER, NOW_PLAYING_SOURCE, PROGRESS_INPUTS } from './galleryBase';
import { MAX_RULES } from './ruleForm';
import { MAX_SOURCES } from './sourceForm';

const FIXTURE = new URL('../../tests/fixtures/gallery/recipes.json', import.meta.url);
const APPLE_TV_IDS = ['living-room', 'bedroom'];
/** The recipes that read the saved calendars need one. */
const CALENDARS: RulesSettings = { ...BASE, calendars: ['calendar.family'] };
/** Turning off the agenda rule needs one to turn off. */
const AGENDA_ON: RulesSettings = {
  ...BASE,
  sources: [...BASE.sources, { id: 'agenda', name: 'Agenda', kind: 'card', card: { title: 'Up Next', fields: [], highlight_field: null, image_entity: null, map: null, layout: 'agenda' } }],
  rules: [{ id: 'agenda', name: 'Agenda', enabled: true, source_id: 'agenda', active_hours: null, mode: 'rotate', trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null } }],
};
const baseFor = (recipe: string): RulesSettings =>
  (recipe === 'agenda-rule-off' ? AGENDA_ON : recipe === 'agenda-today' || recipe === 'next-up' ? CALENDARS : BASE);
const TAKEN: RulesSettings = { ...BASE, sources: [...BASE.sources, NOW_PLAYING_SOURCE] };

const CTX: GalleryContext = { players: [{ device_id: 'living-room' }, { device_id: 'bedroom' }, KITCHEN_SPEAKER], haConnected: true };
const FRONT_STREAM: Source = { id: 'front-door', name: 'Front door', kind: 'stream', camera_entity: 'camera.front_door', crop: null };
const GOLDEN_RULE: Rule = {
  id: 'golden-hour', name: 'Golden hour', enabled: true, source_id: 'camera', active_hours: null,
  trigger: { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 },
};
const BELL_RULE: Rule = {
  id: 'front-door-doorbell', name: 'Front door doorbell', enabled: true, source_id: 'camera', active_hours: null,
  trigger: { type: 'ha_event', entity_id: 'event.front_door_doorbell', event_types: null, show_for_s: 30 },
};
/** The recipe's full inputs, else the shared ones. */
const FULL_INPUTS: Readonly<Record<string, GalleryInputs>> = { 'delivery-card': DELIVERY_INPUTS, 'progress-card': PROGRESS_INPUTS };
const only = (inputs: GalleryInputs, ...keys: string[]): GalleryInputs =>
  ({ ...inputs, entities: Object.fromEntries(keys.map((k) => [k, inputs.entities[k] ?? null])) });
const RAIN_CARD: Activity = { id: 'rain', name: 'Rain', enabled: true, entity: 'weather.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null };

interface Case { readonly name: string; readonly recipe: string; readonly base: RulesSettings; readonly inputs: GalleryInputs }
/** A topic built in one go: the card and, with `camera`, its rule. */
interface TopicCase { readonly name: string; readonly topic: string; readonly camera: boolean; readonly base: RulesSettings; readonly inputs: GalleryInputs }
const topicCases: readonly TopicCase[] = [
  { name: 'topic my-team', topic: 'my-team', camera: false, base: BASE, inputs: INPUTS },
  { name: 'topic my-team, camera on', topic: 'my-team', camera: true, base: BASE, inputs: INPUTS },
  { name: 'topic rain, camera on', topic: 'rain', camera: true, base: BASE, inputs: INPUTS },
  { name: 'topic rain, card already there', topic: 'rain', camera: false, base: { ...BASE, activities: [RAIN_CARD] }, inputs: INPUTS },
  { name: 'topic now-playing, second player', topic: 'now-playing', camera: false, base: TAKEN, inputs: { ...INPUTS, player: { device_id: 'bedroom' } } },
  { name: 'topic now-playing, activity on', topic: 'now-playing', camera: true, base: BASE, inputs: INPUTS },
  { name: 'topic now-playing, Home Assistant player activity', topic: 'now-playing', camera: true, base: BASE, inputs: { ...INPUTS, player: KITCHEN_SPEAKER } },
  { name: 'topic mornings', topic: 'mornings', camera: false, base: BASE, inputs: INPUTS },
  { name: 'topic doorbell', topic: 'doorbell', camera: false, base: BASE, inputs: INPUTS },
  { name: 'topic doorbell, rule goes above existing rules', topic: 'doorbell', camera: false, base: { ...BASE, rules: [GOLDEN_RULE] }, inputs: INPUTS },
  { name: 'topic doorbell, camera stream reused', topic: 'doorbell', camera: false, base: { ...BASE, sources: [...BASE.sources, FRONT_STREAM] }, inputs: INPUTS },
  { name: 'topic doorbell, binary sensor', topic: 'doorbell', camera: false, base: BASE,
    inputs: { ...INPUTS, entities: { ...INPUTS.entities, doorbell: { entity_id: 'binary_sensor.front_door_ring', name: 'Front door ring' } } } },
  { name: 'topic someone-at-camera', topic: 'someone-at-camera', camera: false, base: BASE, inputs: INPUTS },
  { name: 'topic delivery', topic: 'delivery', camera: false, base: BASE, inputs: DELIVERY_INPUTS },
  { name: 'topic progress', topic: 'progress', camera: false, base: BASE, inputs: PROGRESS_INPUTS },
  { name: 'topic morning-briefing', topic: 'morning-briefing', camera: false, base: BASE, inputs: { ...INPUTS, start: '07:00', end: '10:00', entities: {} } },
  { name: 'topic morning-briefing, items and agenda rule off', topic: 'morning-briefing', camera: true, base: AGENDA_ON,
    inputs: { ...INPUTS, unit: 'celsius', entities: { home1: { entity_id: 'sensor.packages', name: 'Packages' }, home2: { entity_id: 'lock.back_door', name: 'lock.back_door' } } } },
  { name: 'topic agenda', topic: 'agenda', camera: false, base: CALENDARS, inputs: { ...INPUTS, start: '06:30', end: '10:00' } },
  { name: 'topic agenda, rule goes after a pop-up', topic: 'agenda', camera: false, base: { ...CALENDARS, rules: [BELL_RULE, GOLDEN_RULE] }, inputs: { ...INPUTS, start: '07:00', end: '10:00' } },
  { name: 'topic next-up', topic: 'next-up', camera: false, base: CALENDARS, inputs: { ...INPUTS, lead_min: 45 } },
];
const cases: readonly Case[] = [
  ...RECIPES.map((r) => ({ name: r.id, recipe: r.id, base: baseFor(r.id), inputs: FULL_INPUTS[r.id] ?? INPUTS })),
  { name: 'delivery-card, minimal', recipe: 'delivery-card', base: BASE, inputs: only(DELIVERY_INPUTS, 'status', 'eta') },
  { name: 'delivery-card, options and chosen states', recipe: 'delivery-card', base: BASE,
    inputs: { ...only(DELIVERY_INPUTS, 'status', 'eta'), entities: { ...only(DELIVERY_INPUTS, 'eta').entities, status: FOOD_ORDER_WITH_OPTIONS },
      states: ['out_for_delivery'] } },
  { name: 'delivery-card, after a pop-up', recipe: 'delivery-card', base: { ...BASE, rules: [BELL_RULE, GOLDEN_RULE] }, inputs: DELIVERY_INPUTS },
  { name: 'progress-card, minimal', recipe: 'progress-card', base: BASE, inputs: only(PROGRESS_INPUTS, 'status', 'end') },
  { name: 'now-playing, slug taken', recipe: 'now-playing', base: TAKEN, inputs: INPUTS },
  { name: 'now-playing, Home Assistant player', recipe: 'now-playing', base: BASE, inputs: { ...INPUTS, player: KITCHEN_SPEAKER } },
  { name: 'now-playing-activity, Home Assistant player', recipe: 'now-playing-activity', base: BASE, inputs: { ...INPUTS, player: KITCHEN_SPEAKER } },
  { name: 'team-live, second team', recipe: 'team-live', base: BASE, inputs: { ...INPUTS, team: { league: 'nhl', id: '3', name: 'New York Rangers' } } },
];

const generated = () => {
  const out = cases.map(({ name, recipe, base, inputs }) => {
    const built = RECIPES.find((r) => r.id === recipe)?.build(base, inputs);
    if (!built || 'blocked' in built) throw new Error(`${name}: ${built && 'blocked' in built ? built.blocked : 'unknown recipe'}`);
    return { name, recipe, base, inputs, settings: built.settings };
  });
  const topics = topicCases.map(({ name, topic, camera, base, inputs }) => {
    const t = TOPICS.find((x) => x.id === topic);
    const built = t && buildTopic(base, t, inputs, camera, CTX);
    if (!built || 'blocked' in built) throw new Error(`${name}: ${built && 'blocked' in built ? built.blocked : 'unknown topic'}`);
    return { name, topic, camera, base, inputs, settings: built.settings };
  });
  return {
    limits: { activities: MAX_ACTIVITIES, rules: MAX_RULES, sources: MAX_SOURCES },
    leagues: SPORTS_LEAGUES.map((l) => l.id),
    apple_tv_ids: APPLE_TV_IDS,
    cases: [...out, ...topics],
  };
};
const text = () => JSON.stringify(generated(), null, 2) + '\n';

describe('gallery fixture', () => {
  it('matches what gallery.ts builds (regenerate with UPDATE_GALLERY_FIXTURE=1)', () => {
    if (process.env.UPDATE_GALLERY_FIXTURE === '1') fs.writeFileSync(FIXTURE, text());
    expect(fs.readFileSync(FIXTURE, 'utf8')).toBe(text());
  });
});
