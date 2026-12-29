import { describe, expect, it } from 'vitest';
import type { AppleTv, CurrentShow, Rule, RulesSettings, Status } from './api';
import { deriveDashboard, pausedLines, type DashContext } from './dashboardModel';

const TZ = 'America/New_York';
// Sat Dec 5 2026 (EST = UTC-5). Sunset 4:28 PM; Golden hour 3:43–4:43 PM.
const at = (hhmm: string, day = '05') => `2026-12-${day}T${hhmm}:00Z`;

const GOLDEN: Rule = {
  id: 'golden-hour', name: 'Golden hour', enabled: true, source_id: 'camera', active_hours: null,
  trigger: { type: 'sun', event: 'sunset', start_offset_min: -45, end_offset_min: 15 },
};
const NOISE: Rule = {
  id: 'nursery-noise', name: 'Nursery noise', enabled: true, source_id: 'nursery-cam',
  active_hours: { start: '19:00', end: '07:00' },
  trigger: { type: 'ha_state', entity_id: 'binary_sensor.nursery_room_noise', match: { equals: 'on' }, hold_after_min: 5, max_min: 30 },
};
const WEEKEND: Rule = {
  id: 'weekend-nights', name: 'Weekend nights', enabled: false, source_id: 'camera', active_hours: null,
  trigger: { type: 'schedule', days: ['fri', 'sat'], start: '22:00', end: '01:00' },
};
const SETTINGS: RulesSettings = {
  enabled: true, retry_count: 3,
  map_tiles: { url_template: 'https://t.example/{z}/{x}/{y}.png', attribution: '© Example', api_key_set: false }, icon_storefront: 'us',
  sources: [
    { id: 'camera', name: 'Camera', kind: 'stream', url: 'https://cam.example/x.m3u8', crop: null },
    { id: 'nursery-cam', name: 'Nursery cam', kind: 'stream', url: 'rtsps://192.168.1.40:7441/x', crop: null },
    { id: 'bridge-cam', name: 'Bridge cam', kind: 'stream', url: 'https://bridge/x.m3u8', crop: null },
  ],
  rules: [GOLDEN, NOISE, WEEKEND],
};
const sunDay = (d: string) => ({
  sunrise: at('12:10', d), sunset: at('21:28', d),
  golden_hour_morning: null, golden_hour_evening: null,
});
const BASE: Status = {
  state: 'idle', current_window: null, next_window: null, last_end_reason: null, retry_attempt: 0,
  backoff_until: null, error: null, sunset_today: at('21:28'), sunset_tomorrow: at('21:29', '06'),
  retry_at: null, session_started_at: null, last_show: null, backoff_cause: null, error_at: null,
  enabled: true, settings_version: 1, version: 'dev', current: null,
  next: { rule_id: 'golden-hour', rule_name: 'Golden hour', at: at('20:43') },
  ha: 'connected', weather: { alerts: 'ok', rain: 'ok' }, receiver: 'ready', skip_until: null, paused: { skip_until: null, suppressed: [] },
  rules: [{ rule_id: 'golden-hour', at: at('20:43') }, { rule_id: 'nursery-noise', at: null }],
  sun: { today: sunDay('05'), tomorrow: sunDay('06') },
};
const GOLDEN_NOW: CurrentShow = {
  rule_id: 'golden-hour', rule_name: 'Golden hour', source_id: 'camera', source_name: 'Camera',
  start: at('20:43'), until: at('21:43'), until_kind: 'window', max_until: null,
};
const ctx = (now: string, over: Partial<DashContext> = {}): DashContext => ({
  tz: TZ, now: new Date(now), deviceName: 'Living Room', settings: SETTINGS,
  entityNames: { 'binary_sensor.nursery_room_noise': 'Nursery room noise' }, ...over,
});
const derive = (s: Partial<Status>, now = at('19:40'), c: Partial<DashContext> = {}) =>
  deriveDashboard({ ...BASE, ...s }, ctx(now, c));
const routeText = (r: { lead: string; source: string } | null) => (r ? `${r.lead} → ${r.source}` : null);

describe('idle', () => {
  it('waits on an any_of sensor rule by naming its states', () => {
    const ORDER: Rule = { ...NOISE, trigger: { ...NOISE.trigger, match: { any_of: ['a', 'b', 'c'] } } as Rule['trigger'] };
    const v = derive({ rules: [{ rule_id: 'golden-hour', at: at('20:43', '06') }, { rule_id: 'nursery-noise', at: null }],
      next: { rule_id: 'golden-hour', rule_name: 'Golden hour', at: at('20:43', '06') } }, at('02:30', '06'),
    { settings: { ...SETTINGS, rules: [GOLDEN, ORDER, WEEKEND] } });
    expect(v.meta).toBe('Plays when it’s a, b or c, until 7:00 AM. After that, Golden hour tomorrow at 3:43 PM.');
  });


  it('names the next show with its route; Play now and Skip today', () => {
    const v = derive({});
    expect(v.pill).toEqual({ text: 'Idle', tone: 'neutral' });
    expect(v.headline).toEqual({ kind: 'text', text: 'Next show today at 3:43 PM' });
    expect(routeText(v.line)).toBe('Golden hour → Camera');
    expect(v.meta).toBe('45 minutes before sunset, about an hour from now.');
    expect(v.controls).toEqual({ play: true, playBlockedReason: null, playPrimary: true, stop: false, stopPrimary: false, skip: true });
    expect(v.hero).toMatchObject({ sourceId: 'camera', live: false, sub: 'Next: Golden hour today at 3:43 PM' });
  });

  it('waits on an armed sensor rule ahead of tomorrow’s timed show', () => {
    const v = derive({ rules: [{ rule_id: 'golden-hour', at: at('20:43', '06') }, { rule_id: 'nursery-noise', at: null }],
      next: { rule_id: 'golden-hour', rule_name: 'Golden hour', at: at('20:43', '06') } }, at('02:30', '06'));
    expect(v.headline).toEqual({ kind: 'text', text: 'Waiting on Nursery room noise' });
    expect(routeText(v.line)).toBe('Nursery noise → Nursery cam');
    expect(v.meta).toBe('Plays when the sensor turns on, until 7:00 AM. After that, Golden hour tomorrow at 3:43 PM.');
    expect(v.hero.sourceId).toBe('nursery-cam');
  });

  it('a stopped activation: headline, meta, and the row says so', () => {
    const v = derive({
      rules: [{ rule_id: 'golden-hour', at: at('20:43', '06') }, { rule_id: 'nursery-noise', at: null }],
      next: { rule_id: 'golden-hour', rule_name: 'Golden hour', at: at('20:43', '06') },
      last_show: { ended_at: at('21:02'), reason: 'stopped', rule_id: 'golden-hour', source_id: 'camera' },
    }, at('21:10'));
    expect(v.headline).toEqual({ kind: 'text', text: 'Stopped at 4:02 PM' });
    expect(v.meta).toBe('Golden hour won’t start again until tomorrow at 3:43 PM. Other rules can still play.');
    expect(v.controls.skip).toBe(false);
    expect(v.upNext[0]).toMatchObject({ when: '3:43 PM', whenSub: 'Tomorrow · stopped today' });
  });

  it('Home Assistant down: red notice, the sensor row can’t match', () => {
    const v = derive({ ha: 'disconnected' });
    expect(v.notice).toMatchObject({ tone: 'error', title: 'Home Assistant is disconnected' });
    expect(v.upNext[1]).toMatchObject({ when: 'Can’t match', whenSub: 'Home Assistant disconnected', tone: 'error' });
    expect(v.details.ha).toEqual({ text: 'Disconnected', tone: 'error' });
  });
});

describe('agenda rules need no Home Assistant', () => {
  const AGENDA: Rule = {
    id: 'agenda', name: 'Today’s agenda', enabled: true, source_id: 'camera', active_hours: null,
    trigger: { type: 'ha_state', entity_id: 'agenda.today', match: { above: 0 }, hold_after_min: 0, max_min: null },
  };
  const over = { settings: { ...SETTINGS, rules: [AGENDA] } };
  const idle = { rules: [{ rule_id: 'agenda', at: null }], next: null };

  it.each(['unconfigured', 'disconnected'] as const)('Home Assistant %s: it waits on the calendars', (ha) => {
    const v = derive({ ...idle, ha }, at('19:40'), over);
    expect(v.upNext[0]).toMatchObject({ when: 'Waiting on your calendars', whenSub: 'Any time', tone: 'wait' });
    expect(v.headline).toEqual({ kind: 'text', text: 'Waiting on your calendars' });
    expect(v.meta).toBe('Plays when there’s an event left today.');
    expect(v.hero).toMatchObject({ sourceId: 'camera', sub: 'Waiting on your calendars' });
    expect(v.notice).toBeNull();
    expect(v.controls.skip).toBe(true);
  });

  it('its row summary names the calendar agenda, not the entity', () => {
    const v = derive(idle, at('19:40'), over);
    expect(v.upNext[0]?.sub).toBe('While Calendar agenda is above 0');
  });

  it.each(['sensor', 'hold'] as const)('playing (%s): no sensor wording', (kind) => {
    const current: CurrentShow = {
      rule_id: 'agenda', rule_name: 'Today’s agenda', source_id: 'camera', source_name: 'Camera',
      start: at('20:43'), until: null, until_kind: kind, max_until: null,
    };
    const v = derive({ state: 'playing', current, ha: 'unconfigured', rules: [{ rule_id: 'agenda', at: null }] }, at('21:00'), over);
    expect(JSON.stringify([v.until, v.meta, v.hero.sub, v.upNext])).not.toMatch(/sensor|quiet|turned on|agenda\.today/i);
    expect(v.meta).toBe(kind === 'sensor'
      ? 'The calendar agenda matched at 3:43 PM and still does.'
      : 'The calendar agenda stopped matching. The show plays out its hold.');
  });

  it('a disconnected notice names only the rules that need Home Assistant', () => {
    const v = derive({ ha: 'disconnected', rules: [{ rule_id: 'agenda', at: null }, { rule_id: 'nursery-noise', at: null }], next: null },
      at('19:40'), { settings: { ...SETTINGS, rules: [AGENDA, NOISE] } });
    expect(v.notice?.body).toBe('Nursery noise can’t start until it reconnects. The director retries on its own.');
  });
});

describe('playing', () => {
  it('sun rule: route headline, until the window end, Stop', () => {
    const v = derive({ state: 'playing', current: GOLDEN_NOW, session_started_at: at('20:43') }, at('21:12'));
    expect(v.pill).toEqual({ text: 'Playing', tone: 'live' });
    expect(v.headline).toEqual({ kind: 'route', route: { lead: 'Golden hour', source: 'Camera', trigger: 'sun' } });
    expect(v.until).toEqual({ text: 'Until 4:43 PM', small: null });
    expect(v.meta).toBe('Started at 3:43 PM · no retries needed');
    expect(v.controls).toEqual({ play: false, playBlockedReason: null, playPrimary: false, stop: true, stopPrimary: true, skip: false });
    expect(v.hero).toMatchObject({ sourceId: 'camera', live: true, sub: 'Golden hour · until 4:43 PM' });
    expect(v.upNext[0]).toMatchObject({ when: 'Playing', whenSub: 'Until 4:43 PM', tone: 'live', tile: 'live' });
  });

  it('sensor rule: until it’s quiet, with the cap; the meta names the entity', () => {
    const current: CurrentShow = {
      rule_id: 'nursery-noise', rule_name: 'Nursery noise', source_id: 'nursery-cam', source_name: 'Nursery cam',
      start: at('02:42', '06'), until: at('03:12', '06'), until_kind: 'sensor', max_until: at('03:12', '06'),
    };
    const v = derive({ state: 'playing', current }, at('02:50', '06'));
    expect(v.until).toEqual({ text: 'Until it’s quiet for 5 min', small: '· 10:12 PM at the latest' });
    expect(v.meta).toBe('Nursery room noise turned on at 9:42 PM and is still on.');
    expect(v.upNext[1]).toMatchObject({ when: 'Playing', whenSub: 'Sensor on since 9:42 PM' });
  });

  describe('a sports rule', () => {
    const GAME: Rule = {
      id: 'knicks', name: 'Knicks game', enabled: true, source_id: 'camera', active_hours: null,
      trigger: { type: 'sports', team: 'sports.nba_18' },
    };
    const withGame = { settings: { ...SETTINGS, rules: [GAME] } };
    const status = { rules: [{ rule_id: 'knicks', at: null }] };

    it('waits for the game rather than "nothing in the next few days"', () => {
      const v = derive(status, at('19:40'), withGame);
      expect(v.upNext[0]).toMatchObject({ when: 'Waiting', whenSub: 'For the game', tone: 'wait' });
    });

    it('says the game is on, not the sensor', () => {
      const current: CurrentShow = {
        rule_id: 'knicks', rule_name: 'Knicks game', source_id: 'camera', source_name: 'Camera',
        start: at('02:42', '06'), until: null, until_kind: 'sensor', max_until: null,
      };
      const v = derive({ ...status, state: 'playing', current }, at('02:50', '06'), withGame);
      expect(v.upNext[0]).toMatchObject({ when: 'Playing', whenSub: 'Game on since 9:42 PM', tone: 'live' });
    });

    it('hero, idle: waits for the game ahead of the next timed show, never on a sensor', () => {
      const idle = { ...withGame, settings: { ...SETTINGS, rules: [GAME, GOLDEN] } };
      const v = derive({ rules: [{ rule_id: 'knicks', at: null }, { rule_id: 'golden-hour', at: at('20:43') }] }, at('19:40'),
        { ...idle, teamNames: { 'sports.nba_18': 'New York Knicks' } });
      expect(v.headline).toEqual({ kind: 'text', text: 'Waiting for the game' });
      expect(v.meta).toBe('Plays when New York Knicks’ game goes live. After that, Golden hour today at 3:43 PM.');
      expect(v.hero.sub).toBe('Waiting for the game');
      expect(routeText(v.line)).toBe('Knicks game → Camera');
      expect(derive({ rules: [{ rule_id: 'knicks', at: null }], next: null }, at('19:40'), withGame).meta)
        .toBe('Plays when NBA team 18’s game goes live.');
    });

    describe('while the game is live', () => {
      const current: CurrentShow = {
        rule_id: 'knicks', rule_name: 'Knicks game', source_id: 'camera', source_name: 'Camera',
        start: at('02:42', '06'), until: null, until_kind: 'sensor', max_until: null,
      };
      const live = derive({ ...status, state: 'playing', current }, at('02:50', '06'),
        { ...withGame, teamNames: { 'sports.nba_18': 'New York Knicks' } });

      it('says so in the hero and the until line, with no hold to promise', () => {
        expect(live.hero.sub).toBe('Knicks game · while the game is live');
        expect(live.until).toEqual({ text: 'While the game is live', small: null });
      });

      it('meta names the team and when it went live', () => {
        expect(live.meta).toBe('New York Knicks’ game went live at 9:42 PM and still is.');
      });
    });

    it('names the team from the loaded team list, and falls back to the league and id until then', () => {
      const names = { 'sports.nba_18': 'New York Knicks' };
      expect(derive(status, at('19:40'), { ...withGame, teamNames: names }).upNext[0]?.sub).toBe('While New York Knicks’ game is live');
      expect(derive(status, at('19:40'), withGame).upNext[0]?.sub).toBe('While NBA team 18’s game is live');
    });
  });

  it('manual: Play now stays enabled to switch sources', () => {
    const current: CurrentShow = {
      rule_id: 'manual', rule_name: 'Play now', source_id: 'bridge-cam', source_name: 'Bridge cam',
      start: at('21:52'), until: at('22:52'), until_kind: 'manual', max_until: null,
    };
    const v = derive({ state: 'playing', current }, at('21:55'));
    expect(v.headline).toEqual({ kind: 'route', route: { lead: 'Play now', source: 'Bridge cam', trigger: 'manual' } });
    expect(v.until?.text).toBe('Until 5:52 PM');
    expect(v.meta).toBe('Started from here at 4:52 PM. It plays above every rule for 60 minutes, or until you stop it.');
    expect(v.controls).toMatchObject({ play: true, playPrimary: false, stop: true, stopPrimary: true });
  });
});

describe('Play now while the receiver is not set up', () => {
  it.each(['unconfigured', 'setup'] as const)('%s: Play now is off and says why', (state) => {
    const v = derive({ state, receiver: state });
    expect(v.controls).toMatchObject({ play: false, playBlockedReason: 'Set up your HomeView first' });
  });

  it('a ready receiver gives no reason', () => {
    expect(derive({}).controls.playBlockedReason).toBeNull();
  });

  it('halted has its own notice, so no set-up hint', () => {
    expect(derive({ state: 'halted', receiver: 'halted', error: 'x', error_at: at('20:43') }).controls.playBlockedReason).toBeNull();
  });
});

describe('other states', () => {
  it('names a show that stayed paused in the last-show line', () => {
    const v = derive({
      state: 'retrying', current: GOLDEN_NOW, retry_attempt: 1, retry_at: at('20:52'),
      last_show: { ended_at: at('20:47'), reason: 'stuck_paused', rule_id: 'golden-hour', source_id: 'camera' },
    }, at('20:50'));
    expect(v.details.last).toMatchObject({ what: 'Stayed paused', code: 'stuck_paused' });
  });

  it('retrying names the retry and what happens after the last one', () => {
    const v = derive({
      state: 'retrying', current: GOLDEN_NOW, retry_attempt: 2, retry_at: at('20:52'),
      last_show: { ended_at: at('20:47'), reason: 'connection_lost', rule_id: 'golden-hour', source_id: 'camera' },
    }, at('20:50'));
    expect(v.pill).toEqual({ text: 'Retrying', tone: 'busy' });
    expect(v.until?.text).toBe('Retrying at 3:52 PM');
    expect(v.meta).toBe('Camera dropped at 3:47 PM. This is retry 2 of 3. If all 3 fail, Golden hour sits out the rest of this window and the next matching rule can play.');
    expect(v.controls).toMatchObject({ play: true, playPrimary: true, stop: true, stopPrimary: false });
    expect(v.details.last).toMatchObject({ what: 'Source stream dropped', code: 'connection_lost' });
  });

  it('waiting: says something else is using the HomeView, with Stop and Play now', () => {
    const v = derive({ state: 'waiting', current: GOLDEN_NOW }, at('20:50'));
    expect(v.pill).toEqual({ text: 'Waiting', tone: 'busy' });
    expect(v.headline.kind === 'route' && routeText(v.headline.route)).toBe('Golden hour → Camera');
    expect(v.until?.text).toBe('Something else is using the HomeView');
    expect(v.meta).toBe('HomeStage is waiting for it to finish, such as a call, then shows whatever is due. Play now takes the screen right away.');
    expect(v.hero).toMatchObject({ live: false, sub: 'Something else is using the HomeView' });
    expect(v.controls).toEqual({ play: true, playBlockedReason: null, playPrimary: false, stop: true, stopPrimary: false, skip: false });
    expect(v.notice).toBeNull();
    expect(v.upNext[0]).toMatchObject({ when: 'Waiting', whenSub: 'HomeView in use', tone: 'wait' });
  });

  it('a show that made way for something else ended without an error code', () => {
    const v = derive({ last_show: { ended_at: at('20:47'), reason: 'released', rule_id: 'golden-hour', source_id: 'camera' } }, at('20:50'));
    expect(v.details.last).toMatchObject({ what: 'Waited while something else used the HomeView', code: null });
  });

  it('skipped: rows dim, no Skip', () => {
    const v = derive({ state: 'backoff_today', backoff_cause: 'skipped', skip_until: at('05:00', '06') });
    expect(v.pill).toEqual({ text: 'Off for today', tone: 'neutral' });
    expect(v.headline).toEqual({ kind: 'text', text: 'Skipped for today' });
    expect(v.controls.skip).toBe(false);
    expect(v.upNext.every((r) => r.dim)).toBe(true);
    expect(v.upNext[1]).toMatchObject({ when: 'Skipped today', whenSub: 'Back at midnight' });
  });

  it('halted: red pill and notice, Play now off', () => {
    const v = derive({ state: 'halted', error: 'pair-verify rejected', error_at: at('20:43') });
    expect(v.pill).toEqual({ text: 'Stopped', tone: 'red' });
    expect(v.headline).toEqual({ kind: 'text', text: 'Living Room rejected the pairing' });
    expect(v.notice?.title).toBe('Re-pair to fix this');
    expect(v.controls.play).toBe(false);
  });

  it('unconfigured: points at setup, nothing can play, rules wait', () => {
    const v = derive({ state: 'unconfigured', receiver: 'unconfigured' }, at('19:40'), { deviceName: 'your HomeView' });
    expect(v.pill).toEqual({ text: 'Not set up', tone: 'neutral' });
    expect(v.headline).toEqual({ kind: 'text', text: 'Set up your HomeView' });
    expect(v.controls).toMatchObject({ play: false, stop: false, skip: false });
    expect(v.upNext.every((r) => r.when === 'Waiting for setup' && r.dim)).toBe(true);
  });

  it('setup in progress: says so and keeps Play now off', () => {
    const v = derive({ state: 'setup', receiver: 'setup' });
    expect(v.pill).toEqual({ text: 'Setting up', tone: 'busy' });
    expect(v.controls).toMatchObject({ play: false, stop: false, skip: false });
    expect(v.upNext[0]).toMatchObject({ when: 'Waiting for setup', dim: true });
  });

  it('halted: offers Re-pair in the app, or a restart when the config file owns the receiver', () => {
    const halted = { state: 'halted' as const, receiver: 'halted' as const, error: 'pair-verify rejected', error_at: at('20:43') };
    const v = derive(halted);
    expect(v.notice).toMatchObject({ title: 'Re-pair to fix this', repair: true });
    expect(v.notice?.body).toContain('Re-pair');
    expect(v.hero.sub).toBe('Stopped until you re-pair');
    const managed = derive(halted, at('19:40'), { receiverManaged: true });
    expect(managed.notice).toMatchObject({ repair: false });
    expect(managed.notice?.body).toContain('restart');
  });

  it('halted because the old receiver could not come back after setup: says so and offers Re-pair', () => {
    const v = derive({ state: 'halted', receiver: 'halted', error: 'receiver_restore_failed', error_at: at('20:43') });
    expect(v.headline).toEqual({ kind: 'text', text: 'Living Room needs pairing again' });
    expect(v.meta).toContain('couldn’t go back');
    expect(v.notice).toMatchObject({ title: 'Re-pair to fix this', repair: true });
    expect(v.details.last.what).toBe('Setup ended without a working receiver');
  });

  it('rules off: links to Settings', () => {
    const v = derive({ enabled: false }, at('19:40'), { settings: { ...SETTINGS, enabled: false } });
    expect(v.pill).toEqual({ text: 'Rules off', tone: 'neutral' });
    expect(v.metaLinksToSettings).toBe(true);
    expect(v.details.rules).toBe('Off');
    expect(v.upNext[0]).toMatchObject({ when: 'Rules off', whenSub: '3:43 PM when on', dim: true });
  });
});

describe('details', () => {
  it('last show route, the HA states and the rule count', () => {
    const v = derive({ last_show: { ended_at: at('21:43', '04'), reason: 'window_closed', rule_id: 'golden-hour', source_id: 'camera' } });
    expect(v.details.last).toEqual({ when: 'Fri, Dec 4', route: { lead: 'Golden hour', source: 'Camera', trigger: null }, what: 'Ended at window close', code: null });
    expect(v.details.ha).toEqual({ text: 'Connected', tone: 'ok' });
    expect(derive({ ha: 'unconfigured' }).details.ha).toEqual({ text: 'Not configured', tone: 'off' });
    expect(v.details.rules).toBe('On · 2 of 3 enabled');
  });
});

describe('pausedLines', () => {
  const lines = (paused: Status['paused'], now = at('14:00')) => pausedLines({ ...BASE, paused }, ctx(now));
  it('is empty when nothing is paused', () => {
    expect(lines({ skip_until: null, suppressed: [] })).toEqual([]);
  });
  it('lists the skip and each stopped rule', () => {
    expect(lines({
      skip_until: at('20:43'),
      suppressed: [{ rule_id: 'golden-hour', rule_name: 'Golden hour', until: at('23:00') }],
    })).toEqual(['Skipped until 3:43 PM', 'Golden hour stopped until 6:00 PM']);
  });
  it('names the day when the pause runs past today', () => {
    expect(lines({ skip_until: at('05:00', '06'), suppressed: [] })[0]).toMatch(/^Skipped until \w{3}, \w{3} \d+ 12:00 AM$/);
  });
});

describe('Now Playing', () => {
  const APPS = ['com.apple.TVWatchList', 'com.disney.disneyplus', 'com.plexapp.plex'];
  const TV: Rule = {
    id: 'tv-time', name: 'TV time', enabled: true, source_id: 'np', active_hours: null,
    trigger: { type: 'now_playing', device_id: 'living-room', apps: APPS, hold_after_min: 5, max_min: null },
  };
  const NP_SETTINGS: RulesSettings = {
    ...SETTINGS,
    sources: [...SETTINGS.sources, { id: 'np', name: 'Now Playing', kind: 'now_playing', now_playing: { device_id: 'living-room' } }],
    rules: [TV, GOLDEN],
  };
  const ATV: AppleTv = {
    id: 'living-room', name: 'Living Room Apple TV', model: 'Apple TV 4K', address: '192.168.1.31',
    paired: { airplay: true, companion: true }, status: 'connected', retry_in_s: null,
    now_playing: {
      play_state: 'playing', app_id: APPS[0]!, app_name: 'Apple TV+', title: 'Woe’s Hollow', series: 'Severance',
      season: 2, episode: 4, artist: null, has_artwork: true,
    },
    recent_apps: [{ bundle_id: APPS[0]!, name: 'Apple TV+' }, { bundle_id: APPS[1]!, name: 'Disney+' }, { bundle_id: APPS[2]!, name: 'Plex' }],
    used_by: { sources: ['Now Playing'], rules: ['TV time'] },
  };
  const RULES = [{ rule_id: 'tv-time', at: null }, { rule_id: 'golden-hour', at: at('20:43', '06') }];
  const NOW = at('01:55', '06'); // 8:55 PM
  const CURRENT: CurrentShow = {
    rule_id: 'tv-time', rule_name: 'TV time', source_id: 'np', source_name: 'Now Playing',
    start: at('01:51', '06'), until: null, until_kind: 'sensor', max_until: null,
  };
  const npDerive = (s: Partial<Status>, atv: AppleTv = ATV) =>
    derive({ rules: RULES, next: { rule_id: 'golden-hour', rule_name: 'Golden hour', at: at('20:43', '06') }, ...s }, NOW,
      { settings: NP_SETTINGS, appleTvs: [atv] });

  it('while it plays: until it stops, then the hold; the meta names what started it', () => {
    const v = npDerive({ state: 'playing', current: CURRENT });
    expect(v.until).toEqual({ text: 'While it plays', small: '· then 5 min after it pauses or stops' });
    expect(v.meta).toBe('Living Room Apple TV started Severance in Apple TV+ at 8:51 PM.');
    expect(v.hero.sub).toBe('TV time · while it plays');
    expect(v.upNext[0]).toMatchObject({ when: 'Playing', whenSub: 'Since 8:51 PM', tone: 'live' });
  });

  it('adds the cap, and plays out its hold once it stops', () => {
    const capped = npDerive({ state: 'playing', current: { ...CURRENT, max_until: at('03:21', '06') } });
    expect(capped.until?.small).toBe('· then 5 min after it pauses or stops · 10:21 PM at the latest');
    const held = npDerive({ state: 'playing', current: { ...CURRENT, until_kind: 'hold', until: at('02:05', '06') } }, { ...ATV, now_playing: null });
    expect(held.until?.text).toBe('Until 9:05 PM');
    expect(held.meta).toBe('Living Room Apple TV stopped playing. The show plays out its hold.');
  });

  it('idle: waits on the Apple TV, naming the apps, ahead of the next timed show', () => {
    const v = npDerive({}, { ...ATV, now_playing: null });
    expect(v.headline).toEqual({ kind: 'text', text: 'Waiting on Living Room Apple TV' });
    expect(v.meta).toBe('Shows when it plays in Apple TV+, Disney+ or Plex. After that, Golden hour tomorrow at 3:43 PM.');
    expect(v.hero).toMatchObject({ sourceId: GOLDEN.source_id, sub: 'Next: Golden hour tomorrow at 3:43 PM' }); // the idle mockup
    expect(v.controls.skip).toBe(true);
    expect(v.upNext[0]).toMatchObject({
      sub: 'While Living Room Apple TV plays · 3 apps', when: 'Waiting', whenSub: 'Nothing playing', tone: 'wait',
    });
  });

  it('idle with nothing timed: the hero is the Now Playing source, waiting', () => {
    const v = derive({ rules: [{ rule_id: 'tv-time', at: null }], next: null }, NOW,
      { settings: { ...NP_SETTINGS, rules: [TV] }, appleTvs: [{ ...ATV, now_playing: null }] });
    expect(v.hero).toMatchObject({ sourceId: 'np', sub: 'Waiting on Living Room Apple TV' });
  });

  it('names chosen apps it hasn’t seen play from the installed list', () => {
    const seenOne = { ...ATV, now_playing: null, recent_apps: [{ bundle_id: APPS[0]!, name: 'Apple TV+' }] };
    const installed = { 'living-room': { [APPS[1]!]: 'Disney+', [APPS[2]!]: 'Plex' } };
    const v = derive({ rules: RULES, next: { rule_id: 'golden-hour', rule_name: 'Golden hour', at: at('20:43', '06') } }, NOW,
      { settings: NP_SETTINGS, appleTvs: [seenOne], installedApps: installed });
    expect(v.meta).toBe('Shows when it plays in Apple TV+, Disney+ or Plex. After that, Golden hour tomorrow at 3:43 PM.');
  });

  it('an Apple TV that needs re-pair can’t match', () => {
    const v = npDerive({}, { ...ATV, status: 'needs_repair', now_playing: null });
    expect(v.upNext[0]).toMatchObject({ when: 'Can’t match', whenSub: 'Needs re-pair', tone: 'error' });
  });

  it('lists the Apple TVs under Home Assistant', () => {
    expect(npDerive({}).details.appleTvs.key).toBe('Apple TV');
    expect(derive({}).details.appleTvs).toEqual({ key: null, lines: [] });
  });
});

describe('rotation', () => {
  const SKYCAM: Rule = { ...GOLDEN, id: 'skycam', name: 'Skycam', mode: 'rotate' };
  const SLOT_END = at('21:43');
  const rotating = (over: Partial<CurrentShow['rotation'] & object> = {}): CurrentShow => ({
    ...GOLDEN_NOW, until: SLOT_END, until_kind: 'rotation',
    rotation: { index: 2, count: 3, next_rule_id: 'skycam', slot_ends_at: SLOT_END, ...over },
  });
  const settings = { ...SETTINGS, rules: [GOLDEN, SKYCAM] };
  const view = (current: CurrentShow, now: string) =>
    derive({ state: 'playing', current, session_started_at: at('20:43') }, now, { settings });

  it('the meta reads Rotating · position · next rule in minutes', () => {
    expect(view(rotating(), at('21:40')).meta).toBe('Rotating · 2 of 3 · next: Skycam in 3 min');
  });

  it('under two minutes left counts seconds, rounding up and never showing 0', () => {
    expect(view(rotating(), '2026-12-05T21:41:01Z').meta).toBe('Rotating · 2 of 3 · next: Skycam in 119 s');
    expect(view(rotating(), at('21:40')).meta).toBe('Rotating · 2 of 3 · next: Skycam in 3 min');
    expect(view(rotating(), '2026-12-05T21:42:30Z').meta).toBe('Rotating · 2 of 3 · next: Skycam in 30 s');
    expect(view(rotating(), '2026-12-05T21:42:59.9Z').meta).toBe('Rotating · 2 of 3 · next: Skycam in 1 s');
  });

  it('falls back to the rule id when the next rule is gone', () => {
    expect(view(rotating({ next_rule_id: 'gone' }), at('21:40')).meta).toBe('Rotating · 2 of 3 · next: gone in 3 min');
  });

  it('a plain show keeps its own meta', () => {
    expect(view(GOLDEN_NOW, at('21:12')).meta).toBe('Started at 3:43 PM · no retries needed');
  });
});

describe('a weather rule that plays', () => {
  const STORM: Rule = {
    id: 'storm', name: 'Storm', enabled: true, source_id: 'camera', active_hours: null,
    trigger: { type: 'weather', condition: 'alert', min_severity: 'severe', hold_after_min: 5, max_min: null },
  };
  const settings = { ...SETTINGS, rules: [STORM, ...SETTINGS.rules] };
  const current = (until_kind: 'sensor' | 'hold'): CurrentShow => ({
    rule_id: 'storm', rule_name: 'Storm', source_id: 'camera', source_name: 'Camera',
    start: at('19:00'), until: null, until_kind, max_until: null,
  });
  const play = (until_kind: 'sensor' | 'hold') =>
    derive({ state: 'playing', current: current(until_kind) }, at('19:40'), { settings });

  it('never claims a sensor turned on', () => {
    const matching = play('sensor');
    expect(matching.hero.sub).toBe('Storm · while the weather matches');
    expect(matching.meta).toBe('The weather matched at 2:00 PM and still does.');
    expect(play('hold').meta).toBe('The weather stopped matching. The show plays out its hold.');
  });

  it('says what it holds until', () => {
    expect(play('sensor').until).toEqual({ text: 'Until the alert ends', small: '· then 5 min hold' });
    const noHold: Rule = { ...STORM, trigger: { ...STORM.trigger, hold_after_min: 0 } as Rule['trigger'] };
    expect(derive({ state: 'playing', current: current('sensor') }, at('19:40'), { settings: { ...SETTINGS, rules: [noHold, ...SETTINGS.rules] } }).until?.small).toBeNull();
    const rain: Rule = { ...STORM, trigger: { type: 'weather', condition: 'raining', hold_after_min: 10, max_min: null } };
    const v = derive({ state: 'playing', current: { ...current('sensor'), max_until: at('20:30') } }, at('19:40'),
      { settings: { ...SETTINGS, rules: [rain] } });
    expect(v.until).toEqual({ text: 'Until the rain stops', small: '· then 10 min hold · 3:30 PM at the latest' });
  });
});

describe('an idle weather rule', () => {
  const STORM: Rule = {
    id: 'storm', name: 'Storm', enabled: true, source_id: 'camera', active_hours: null,
    trigger: { type: 'weather', condition: 'alert', min_severity: 'severe', hold_after_min: 5, max_min: null },
  };
  const settings = { ...SETTINGS, rules: [STORM, GOLDEN] };
  const idle = (s: Partial<Status>, over: Partial<DashContext> = {}) =>
    derive({ rules: [{ rule_id: 'storm', at: null }, { rule_id: 'golden-hour', at: at('20:43') }], ...s }, at('19:40'),
      { settings, ...over });

  it('is waited on, ahead of the next timed show', () => {
    const v = idle({});
    expect(v.headline).toEqual({ kind: 'text', text: 'Waiting on the weather' });
    expect(routeText(v.line)).toBe('Storm → Camera');
    expect(v.meta).toBe('Plays when a Severe-or-worse alert is issued. After that, Golden hour today at 3:43 PM.');
  });

  it('can’t be waited on when the alert feed doesn’t cover the location', () => {
    expect(idle({ weather: { alerts: 'not_covered', rain: 'ok' } }).headline)
      .toEqual({ kind: 'text', text: 'Next show today at 3:43 PM' });
  });

  it('a rain rule still waits while the alert feed is down', () => {
    const rain: Rule = { ...STORM, trigger: { type: 'weather', condition: 'raining', hold_after_min: 5, max_min: null } };
    const v = idle({ weather: { alerts: 'not_covered', rain: 'ok' } }, { settings: { ...SETTINGS, rules: [rain, GOLDEN] } });
    expect(v.headline).toEqual({ kind: 'text', text: 'Waiting on the weather' });
  });

  it('an extreme alert rule reads “an Extreme alert”', () => {
    const extreme: Rule = { ...STORM, trigger: { ...STORM.trigger, min_severity: 'extreme' } as Rule['trigger'] };
    expect(idle({}, { settings: { ...SETTINGS, rules: [extreme, GOLDEN] } }).meta)
      .toContain('Plays when an Extreme alert is issued.');
  });

  it('a rain rule is not waited on while the rain provider is down, and says why', () => {
    const rain: Rule = { ...STORM, trigger: { type: 'weather', condition: 'raining', hold_after_min: 5, max_min: null } };
    const v = idle({ weather: { alerts: 'ok', rain: 'waiting' } }, { settings: { ...SETTINGS, rules: [rain, GOLDEN] } });
    expect(v.headline).toEqual({ kind: 'text', text: 'Next show today at 3:43 PM' });
    expect(v.notice?.title).toBe('No rain data right now');
  });

  it('is not waited on outside its active hours', () => {
    const night: Rule = { ...STORM, active_hours: { start: '22:00', end: '23:00' } };
    expect(idle({}, { settings: { ...SETTINGS, rules: [night, GOLDEN] } }).headline)
      .toEqual({ kind: 'text', text: 'Next show today at 3:43 PM' });
  });
});
