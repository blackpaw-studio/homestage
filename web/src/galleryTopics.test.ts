import { describe, expect, it } from 'vitest';
import type { Activity, Rule, RulesSettings } from './api';
import { MAX_ACTIVITIES } from './activitiesForm';
import type { GalleryContext, GalleryInputs } from './gallery';
import { BASE, CAMERA, DELIVERY_INPUTS, INPUTS, KITCHEN_SPEAKER, LIVING_ROOM, deepFreeze } from './galleryBase';
import { TOPICS, buildTopic, orderEntityInputs, topicInputs, planTopic, topicApply, topicBlocked, topicLede, type Topic } from './galleryTopics';

const CTX: GalleryContext = { players: [LIVING_ROOM], haConnected: false };
const frozen = <T>(v: T): T => deepFreeze(structuredClone(v));
const topic = (id: string): Topic => {
  const t = TOPICS.find((x) => x.id === id);
  if (!t) throw new Error(`no topic ${id}`);
  return t;
};
const built = (id: string, s: RulesSettings = BASE, on = false, inputs: GalleryInputs = INPUTS, ctx = CTX): RulesSettings => {
  const out = buildTopic(frozen(s), topic(id), frozen(inputs), on, ctx);
  if ('blocked' in out) throw new Error(out.blocked);
  return out.settings;
};
const rainCard: Activity = { id: 'rain', name: 'Rain', enabled: true, entity: 'weather.rain', template: { type: 'rain', attribute: 'forecast' }, active_when: null };
const rainRule: Rule = {
  id: 'rain-is-near', name: 'Rain is near', enabled: true, source_id: 'camera', active_hours: null,
  trigger: { type: 'weather', condition: 'rain_within', within_min: 15, hold_after_min: 5, max_min: null },
};
const npRule = (device_id: string): Rule => ({
  id: `np-${device_id}`, name: 'Now Playing', enabled: true, source_id: 'camera', active_hours: null,
  trigger: { type: 'now_playing', device_id, apps: [], hold_after_min: 5, max_min: null },
});

describe('the thirteen topics', () => {
  it('are My team, Rain, Weather alerts, Now Playing, Golden hour, Mornings, Doorbell, Someone at the camera, Delivery, Progress, Morning briefing, Today’s agenda and Next up, in that order', () => {
    expect(TOPICS.map((t) => t.title)).toEqual(['My team', 'Rain', 'Weather alerts', 'Now Playing', 'Golden hour', 'Mornings', 'Doorbell',
      'Someone at the camera', 'Delivery', 'Progress', 'Morning briefing', 'Today’s agenda', 'Next up']);
  });
});

describe('card topics', () => {
  const HA: GalleryContext = { players: [], haConnected: true };

  it.each([
    ['delivery', ['status', 'eta', 'origin', 'pin', 'courier']],
    ['progress', ['status', 'end', 'start', 'percent', 'detail1', 'detail2', 'detail3', 'backdrop']],
  ])('%s is repeatable and asks for its entities, required first', (id, keys) => {
    expect(topic(id).repeatable).toBe(true);
    const plan = planTopic(BASE, topic(id), INPUTS, false, HA);
    expect(plan.inputs).toEqual(['entity']);
    expect(plan.entityInputs.map((e) => e.key)).toEqual(keys);
    expect(plan.entityInputs.filter((e) => !e.optional).map((e) => e.key)).toEqual(keys.slice(0, 2));
    expect(plan.added).toBe(false);
  });

  it.each([['delivery'], ['progress']])('%s is blocked until Home Assistant is connected', (id) => {
    const plan = planTopic(BASE, topic(id), INPUTS, false, CTX);
    expect(topicBlocked(BASE, plan, CTX)).toBe('Home Assistant isn’t connected.');
    expect(topicBlocked(BASE, plan, HA)).toBeNull();
  });

  it('builds the card and its rule in one result', () => {
    const out = built('delivery', BASE, false, DELIVERY_INPUTS, HA);
    expect(out.sources.map((x) => x.kind)).toEqual(['stream', 'card']);
    expect(out.rules[0]?.trigger).toMatchObject({ type: 'ha_state', match: { any_of: expect.any(Array) } });
  });
});

describe('buildTopic', () => {
  it('My team adds only the score card with the camera toggle off', () => {
    const out = built('my-team');
    expect(out.activities?.map((a) => a.entity)).toEqual(['sports.nba_18']);
    expect(out.rules).toEqual([]);
  });

  it('My team with the camera on adds the card and the game rule in one result', () => {
    const out = built('my-team', BASE, true);
    expect(out.activities?.map((a) => a.entity)).toEqual(['sports.nba_18']);
    expect(out.rules.map((r) => [r.name, r.source_id, r.trigger])).toEqual([['New York Knicks game', 'camera', { type: 'sports', team: 'sports.nba_18' }]]);
  });

  it('Rain with the camera on adds the card and the rain rule', () => {
    const out = built('rain', BASE, true);
    expect(out.activities?.map((a) => a.entity)).toEqual(['weather.rain']);
    expect(out.rules.map((r) => r.name)).toEqual(['Rain is near']);
  });

  it('Rain with its card already there offers only the camera rule, whatever the toggle says', () => {
    const s = { ...BASE, activities: [rainCard] };
    const out = built('rain', s, false);
    expect(out.activities).toEqual([rainCard]);
    expect(out.rules.map((r) => r.name)).toEqual(['Rain is near']);
  });

  it.each([['alerts'], ['golden-hour'], ['mornings'], ['now-playing']])('%s builds its recipe', (id) => {
    expect('settings' in buildTopic(BASE, topic(id), INPUTS, false, CTX)).toBe(true);
  });

  it('never changes the settings it is given', () => {
    for (const t of TOPICS) expect(() => buildTopic(frozen(BASE), t, frozen(INPUTS), true, CTX)).not.toThrow();
  });

  it('is blocked as a whole when either part is, and says why', () => {
    const full: RulesSettings = { ...BASE, activities: Array.from({ length: MAX_ACTIVITIES }, (_, i) => ({ ...rainCard, id: `a${i}`, entity: `weather.x${i}` })) };
    expect(buildTopic(full, topic('my-team'), INPUTS, true, CTX)).toEqual({ blocked: 'Activities are full (10). Remove one to add this.' });
    const noSource = { ...BASE, sources: [] };
    expect(buildTopic(noSource, topic('my-team'), INPUTS, true, CTX)).toEqual({ blocked: 'Add a source first: a rule needs something to play.' });
    expect('settings' in buildTopic(noSource, topic('my-team'), INPUTS, false, CTX)).toBe(true);
  });

  it('refuses a one-off that is already added, as a conflict rebase would send it', () => {
    const s = { ...BASE, activities: [rainCard], rules: [rainRule] };
    expect(buildTopic(s, topic('rain'), INPUTS, true, CTX)).toEqual({ blocked: 'Rain is already added.' });
    const alerts = { ...BASE, activities: [{ ...rainCard, entity: 'nws.alerts', template: { type: 'alert', min_severity: 'Moderate' } } as Activity] };
    expect(buildTopic(alerts, topic('alerts'), INPUTS, false, CTX)).toEqual({ blocked: 'Weather alerts is already added.' });
  });

  it('lets a repeatable topic be added again', () => {
    const once = built('my-team');
    const saved = { ...once, activities: once.activities?.map((a) => ({ ...a, id: 'knicks' })) };
    expect('settings' in buildTopic(saved, topic('my-team'), { ...INPUTS, team: { league: 'nhl', id: '3', name: 'New York Rangers' } }, false, CTX)).toBe(true);
  });
});

describe('camera pop-up topics', () => {
  const HA: GalleryContext = { players: [], haConnected: true };

  it.each([['doorbell'], ['someone-at-camera']])('%s is repeatable and asks for its entities', (id) => {
    expect(topic(id).repeatable).toBe(true);
    const plan = planTopic(BASE, topic(id), INPUTS, false, HA);
    expect(plan.inputs).toEqual(['entity']);
    expect(plan.entityInputs.map((e) => e.key)).toEqual(['camera', id === 'doorbell' ? 'doorbell' : 'detection']);
    expect(plan.added).toBe(false);
  });

  it.each([['doorbell'], ['someone-at-camera']])('%s is blocked until Home Assistant is connected', (id) => {
    const plan = planTopic(BASE, topic(id), INPUTS, false, CTX);
    expect(topicBlocked(BASE, plan, CTX)).toBe('Home Assistant isn’t connected.');
    expect(topicBlocked(BASE, plan, HA)).toBeNull();
  });

  it('builds the source and the rule in one result, and can be added again for another camera', () => {
    const once = built('doorbell', BASE, false, INPUTS, HA);
    expect(once.sources).toHaveLength(2);
    expect(once.rules[0]?.trigger).toMatchObject({ type: 'ha_event', entity_id: 'event.front_door_doorbell' });
    const saved = { ...once, sources: once.sources.map((x, i) => ({ ...x, id: x.id ?? `s${i}` })), rules: once.rules.map((r) => ({ ...r, id: 'bell' })) };
    expect(planTopic(saved, topic('doorbell'), INPUTS, false, HA).added).toBe(false);
  });
});

describe('orderEntityInputs', () => {
  it('lists the required pickers first, then the optional ones, each in declared order', () => {
    const input = (key: string, optional: boolean) => ({ key, label: key, noun: key, domains: ['sensor'], ...(optional ? { optional: true as const } : {}) });
    const ordered = orderEntityInputs(deepFreeze([input('a', true), input('b', false), input('c', true), input('d', false)]));
    expect(ordered.map((e) => e.key)).toEqual(['b', 'd', 'a', 'c']);
  });
});

describe('planTopic', () => {
  it('shows the camera toggle off by default on My team, and asks for the source only when it is on', () => {
    const off = planTopic(BASE, topic('my-team'), INPUTS, false, CTX);
    expect(off.toggle).toMatchObject({ on: false, locked: false });
    expect(off.inputs).toEqual(['team']);
    expect(planTopic(BASE, topic('my-team'), INPUTS, true, CTX).inputs).toEqual(['team', 'source']);
  });

  it('locks the toggle on when the rule is all that is left', () => {
    const plan = planTopic({ ...BASE, activities: [rainCard] }, topic('rain'), INPUTS, false, CTX);
    expect(plan.toggle).toMatchObject({ on: true, locked: true });
    expect(plan.inputs).toEqual(['source']);
    expect(plan.added).toBe(false);
  });

  it('counts a topic as added once everything it can create exists', () => {
    expect(planTopic({ ...BASE, activities: [rainCard], rules: [rainRule] }, topic('rain'), INPUTS, false, CTX).added).toBe(true);
    expect(planTopic({ ...BASE, activities: [rainCard] }, topic('rain'), INPUTS, false, CTX).added).toBe(false);
    expect(planTopic(BASE, topic('my-team'), INPUTS, false, CTX).added).toBe(false);
    expect(planTopic(built('my-team'), topic('my-team'), INPUTS, false, CTX).added).toBe(false);
  });

  it('counts Now Playing as added only when every player has a rule and its activity', () => {
    const ctx: GalleryContext = { players: [LIVING_ROOM, { device_id: 'bedroom' }, KITCHEN_SPEAKER], haConnected: true };
    expect(planTopic({ ...BASE, rules: [npRule('living-room')] }, topic('now-playing'), INPUTS, false, ctx).added).toBe(false);
    const all = { ...BASE, rules: [npRule('living-room'), npRule('bedroom'), { ...npRule('x'), trigger: { type: 'now_playing', entity_id: 'media_player.kitchen_speaker', apps: [], hold_after_min: 5, max_min: null } } as Rule] };
    expect(planTopic(all, topic('now-playing'), INPUTS, false, ctx).added).toBe(false); // the live activity is still to come
    const pills = ['now_playing.atv_living_room', 'now_playing.atv_bedroom', 'now_playing.ha_kitchen_speaker'].map((entity): Activity =>
      ({ id: null, name: 'Now playing', enabled: true, entity, template: { type: 'now_playing' }, active_when: null }));
    expect(planTopic({ ...all, activities: pills }, topic('now-playing'), INPUTS, false, ctx).added).toBe(true);
    expect(planTopic(BASE, topic('now-playing'), INPUTS, false, { players: [], haConnected: false }).added).toBe(false);
  });
});

describe('topicBlocked', () => {
  it('says why before any input is chosen', () => {
    expect(topicBlocked(BASE, planTopic(BASE, topic('now-playing'), INPUTS, false, { players: [], haConnected: false }), { players: [], haConnected: false }))
      .toBe('Pair an Apple TV in Settings or connect Home Assistant to use this.');
    const none = { ...BASE, sources: [CAMERA].slice(1) };
    expect(topicBlocked(none, planTopic(none, topic('golden-hour'), INPUTS, false, CTX), CTX)).toBe('Add a source first: a rule needs something to play.');
    expect(topicBlocked(BASE, planTopic(BASE, topic('rain'), INPUTS, true, CTX), CTX)).toBeNull();
  });
});

describe('topicApply (what a save runs against the latest settings)', () => {
  it('adds exactly the planned parts', () => {
    expect(topicApply(topic('alerts'), ['alerts'], INPUTS, CTX)(BASE).activities?.map((a) => a.entity)).toEqual(['nws.alerts']);
    const out = topicApply(topic('my-team'), ['team-games', 'team-live'], INPUTS, CTX)(BASE);
    expect([out.activities?.length, out.rules.length]).toEqual([1, 1]);
  });

  it('throws the reason, never returns the settings unchanged, when a conflict rebase finds the topic blocked', () => {
    const latest = { ...BASE, activities: [rainCard], rules: [rainRule] };
    expect(() => topicApply(topic('rain'), ['rain', 'rain-near'], INPUTS, CTX)(latest)).toThrow('Rain is already added.');
    const full = { ...BASE, rules: Array.from({ length: 20 }, (_, i) => ({ ...rainRule, id: `r${i}` })) };
    expect(() => topicApply(topic('golden-hour'), ['golden-hour'], INPUTS, CTX)(full)).toThrow('Rules are full (20). Remove one to add this.');
  });

  it('never adds a camera rule the user did not choose: the card appeared elsewhere while the camera was off', () => {
    const latest = { ...BASE, activities: [rainCard] };
    expect(() => topicApply(topic('rain'), ['rain'], INPUTS, CTX)(latest)).toThrow('Rain is already added.');
  });
});

describe('the Now Playing topic offers the live activity behind a switch', () => {
  it('is off by default, so the rule and its source are all Add creates', () => {
    const plan = planTopic(BASE, topic('now-playing'), INPUTS, false, CTX);
    expect(plan.toggle).toMatchObject({ on: false, locked: false });
    expect(plan.parts.map((r) => r.id)).toEqual(['now-playing']);
  });

  it('adds the activity too when switched on, in one result', () => {
    const out = built('now-playing', BASE, true);
    expect(out.sources.at(-1)).toMatchObject({ kind: 'now_playing' });
    expect(out.rules.at(-1)).toMatchObject({ name: 'Now Playing' });
    expect(out.activities).toEqual([{ id: null, name: 'Now playing', enabled: true, entity: 'now_playing.atv_living_room', template: { type: 'now_playing' }, active_when: null }]);
  });

  it('with every player already on a rule, the activity is what is left, so it is on and locked', () => {
    const plan = planTopic({ ...BASE, rules: [npRule('living-room')] }, topic('now-playing'), INPUTS, false, CTX);
    expect(plan.toggle).toMatchObject({ on: true, locked: true });
    expect(plan.parts.map((r) => r.id)).toEqual(['now-playing-activity']);
    expect(plan.added).toBe(false);
  });
});

describe('the Now Playing topic when only some players are set up', () => {
  const pill = (entity: string): Activity => ({ id: null, name: 'Now playing', enabled: true, entity, template: { type: 'now_playing' }, active_when: null });
  const TWO: GalleryContext = { players: [LIVING_ROOM, { device_id: 'bedroom' }], haConnected: false };

  it('plans only the activity for a player that already has its rule, though another player has none', () => {
    const s = { ...BASE, rules: [npRule('living-room')] };
    const plan = planTopic(s, topic('now-playing'), INPUTS, false, TWO);
    expect(plan.parts.map((r) => r.id)).toEqual(['now-playing-activity']);
    expect(plan.toggle).toMatchObject({ on: true, locked: true });
    const out = built('now-playing', s, false, INPUTS, TWO);
    expect(out.rules).toEqual(s.rules);
    expect(out.sources).toEqual(s.sources);
    expect(out.activities?.map((a) => a.entity)).toEqual(['now_playing.atv_living_room']);
  });

  it('says so, instead of saving nothing, when the picked player has both', () => {
    const s = { ...BASE, rules: [npRule('living-room')], activities: [pill('now_playing.atv_living_room')] };
    expect(buildTopic(s, topic('now-playing'), INPUTS, false, TWO)).toEqual({ blocked: 'This player is already set up. Pick another.' });
    expect('settings' in buildTopic(s, topic('now-playing'), { ...INPUTS, player: { device_id: 'bedroom' } }, false, TWO)).toBe(true);
  });
});

describe('the lede', () => {
  it('reads as the blurb until only a part behind the switch is left', () => {
    expect(topicLede(topic('now-playing'), planTopic(BASE, topic('now-playing'), INPUTS, false, CTX))).toBe(topic('now-playing').blurb);
  });

  it('says the rule exists and offers the pill when the Now Playing activity is all that is left', () => {
    const plan = planTopic({ ...BASE, rules: [npRule('living-room')] }, topic('now-playing'), INPUTS, false, CTX);
    expect(topicLede(topic('now-playing'), plan)).toBe('You already have a Now Playing rule. Add a pill that shows what’s playing over other scenes.');
  });

  it('keeps the camera wording for the other topics whose rule is left', () => {
    const plan = planTopic({ ...BASE, activities: [rainCard] }, topic('rain'), INPUTS, false, CTX);
    expect(topicLede(topic('rain'), plan)).toBe('Rain is already on the header. Add a rule to play the camera when it’s needed.');
  });
});

describe('calendar topics', () => {
  const WITH_CALENDAR: RulesSettings = { ...BASE, calendars: ['calendar.family'] };

  it.each([
    ['agenda', ['calendar', 'window']],
    ['next-up', ['calendar', 'lead']],
  ])('%s asks for what it needs: the calendar check, then its own picker', (id, kinds) => {
    expect(planTopic(WITH_CALENDAR, topic(id), INPUTS, false, CTX).inputs).toEqual(kinds);
  });

  it.each([['agenda'], ['next-up']])('%s is blocked until a calendar is added, with or without Home Assistant', (id) => {
    for (const ctx of [CTX, { ...CTX, haConnected: true }]) {
      expect(topicBlocked(BASE, planTopic(BASE, topic(id), INPUTS, false, ctx), ctx)).toBe('Add a calendar first: the agenda reads your calendars (Settings).');
      expect(topicBlocked(WITH_CALENDAR, planTopic(WITH_CALENDAR, topic(id), INPUTS, false, ctx), ctx)).toBeNull();
    }
  });

  it('agenda builds its card and rule in one result', () => {
    const out = built('agenda', WITH_CALENDAR);
    expect(out.sources.map((x) => x.kind)).toEqual(['stream', 'card']);
    expect(out.rules.map((r) => r.trigger.type)).toEqual(['ha_state']);
  });

  it('next-up builds its activity', () => {
    expect(built('next-up', WITH_CALENDAR).activities?.map((a) => a.template.type)).toEqual(['calendar']);
  });

  it('are each added once', () => {
    expect(planTopic(built('agenda', WITH_CALENDAR), topic('agenda'), INPUTS, false, CTX).added).toBe(true);
    expect(planTopic(built('next-up', WITH_CALENDAR), topic('next-up'), INPUTS, false, CTX).added).toBe(true);
  });
});

describe('topicInputs', () => {
  it('starts the agenda on its own 07:00 to 10:00 window', () => {
    expect(topicInputs(topic('agenda'), INPUTS)).toEqual({ ...INPUTS, start: '07:00', end: '10:00' });
  });

  it('leaves every other topic on the shared inputs, Mornings at 07:00 to 09:00', () => {
    for (const t of TOPICS.filter((x) => x.id !== 'agenda' && x.id !== 'morning-briefing')) expect(topicInputs(t, INPUTS)).toBe(INPUTS);
    expect(INPUTS).toMatchObject({ start: '07:00', end: '09:00' });
  });
});

describe('the morning briefing topic', () => {
  const HA: GalleryContext = { players: [], haConnected: true };
  const built7 = built('agenda', { ...BASE, calendars: ['calendar.family'] });
  const saved: RulesSettings = {
    ...built7,
    sources: built7.sources.map((s) => (s.id === null ? { ...s, id: 'today-s-agenda' } : s)),
    rules: built7.rules.map((r) => ({ ...r, id: 'today-s-agenda' })),
  };
  const inputs: GalleryInputs = { ...INPUTS, entities: {} };
  const plan = (s: RulesSettings, on = false, ctx = CTX) => planTopic(s, topic('morning-briefing'), inputs, on, ctx);

  it('starts on a 07:00 to 10:00 window', () => {
    expect(topicInputs(topic('morning-briefing'), INPUTS)).toMatchObject({ start: '07:00', end: '10:00' });
  });

  it('asks for a time and unit, and for items only while Home Assistant is connected', () => {
    expect(plan(BASE).inputs).toEqual(['window', 'unit']);
    expect(plan(BASE).entityInputs).toEqual([]);
    expect(topicBlocked(BASE, plan(BASE), CTX)).toBeNull();
    expect(plan(BASE, false, HA).entityInputs.map((e) => [e.key, e.optional])).toEqual([['home1', true], ['home2', true], ['home3', true]]);
  });

  it('offers to turn off an enabled agenda rule, off by default', () => {
    expect(plan(saved).toggle).toEqual({ label: 'Turn off the agenda rule', on: false, locked: false });
    expect(built('morning-briefing', saved, false, inputs).rules.find((r) => r.id === 'today-s-agenda')?.enabled).toBe(true);
    const out = built('morning-briefing', saved, true, inputs);
    expect(out.rules.find((r) => r.id === 'today-s-agenda')?.enabled).toBe(false);
    expect(out.sources.map((s) => s.kind)).toEqual(['stream', 'card', 'card']);
    expect(out.rules).toHaveLength(2);
  });

  it('has no switch without an enabled agenda rule', () => {
    expect(plan(BASE).toggle).toBeNull();
  });

  it('counts as added even with the agenda rule left on', () => {
    expect(plan(built('morning-briefing', saved, false, inputs)).added).toBe(true);
  });

  it('saves the planned parts when the agenda rule was turned off meanwhile', () => {
    const off = { ...saved, rules: saved.rules.map((r) => ({ ...r, enabled: false })) };
    const out = topicApply(topic('morning-briefing'), ['morning-briefing', 'agenda-rule-off'], inputs, CTX)(off);
    expect(out.rules.map((r) => r.enabled).sort()).toEqual([false, true]);
  });
});
