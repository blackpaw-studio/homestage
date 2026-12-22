import { describe, expect, it } from 'vitest';
import {
  ApiError,
  AppleTvInUseError,
  appIconUrl,
  appleTvArtworkUrl,
  snapshotUrl,
  InvalidSettingsError,
  SourceInUseError,
  StaleSettingsError,
  UNREACHABLE,
  createApi,
  type RulesSettings,
} from './api';

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });

const SETTINGS: RulesSettings = {
  enabled: true,
  retry_count: 3,
  sources: [{ id: 'camera', name: 'Camera', kind: 'stream', url: 'rtsp://cam/stream', crop: null }],
  rules: [],
  map_tiles: { url_template: 'https://t.example/{z}/{x}/{y}.png', attribution: '© Example', api_key_set: false },
  icon_storefront: 'us',
};

describe('putRulesSettings', () => {
  it('sends JSON with the version', async () => {
    let seen: RequestInit | undefined;
    const api = createApi(async (_url, init) => {
      seen = init;
      return json(200, { settings_version: 9 });
    });
    await api.putRulesSettings(8, SETTINGS);
    expect(new Headers(seen?.headers).get('Content-Type')).toBe('application/json');
    expect(JSON.parse(seen?.body as string).settings_version).toBe(8);
  });

  it('tells a stale 409 apart from a source_in_use 409', async () => {
    const current = { settings_version: 4 };
    const stale = createApi(async () => json(409, { error: 'stale', current }));
    const err1 = await stale.putRulesSettings(3, SETTINGS).catch((e: unknown) => e);
    expect(err1).toBeInstanceOf(StaleSettingsError);
    expect((err1 as StaleSettingsError<unknown>).current).toEqual(current);

    const inUse = createApi(async () =>
      json(409, { error: 'source_in_use', source_id: 'camera', rules: ['Golden hour'] }));
    const err2 = await inUse.putRulesSettings(3, SETTINGS).catch((e: unknown) => e);
    expect(err2).toBeInstanceOf(SourceInUseError);
    expect(err2).toMatchObject({ sourceId: 'camera', rules: ['Golden hour'] });
  });

  it('maps 422 to InvalidSettingsError with the dotted field paths', async () => {
    const api = createApi(async () => json(422, { error: 'invalid', fields: { 'rules.0.name': 'too long' } }));
    const err = await api.putRulesSettings(1, SETTINGS).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(InvalidSettingsError);
    expect((err as InvalidSettingsError).fields).toEqual({ 'rules.0.name': 'too long' });
  });

  it('maps 415 to ApiError, and never mistakes another status for a 409', async () => {
    const api = createApi(async () => json(415, { error: 'content-type must be application/json' }));
    expect(await api.putRulesSettings(1, SETTINGS).catch((e: unknown) => e)).toMatchObject({ status: 415 });
    const boom = createApi(async () => json(500, { error: 'boom' }));
    expect(await boom.putRulesSettings(1, SETTINGS).catch((e: unknown) => e)).not.toBeInstanceOf(StaleSettingsError);
  });
});

describe('error codes', () => {
  it('turns the backend’s machine codes into readable messages', async () => {
    const api = createApi(async () => json(500, { error: 'save_failed' }));
    const err = await api.putRulesSettings(1, SETTINGS).catch((e: unknown) => e);
    expect((err as Error).message).toBe('The settings file couldn’t be written.');
    const api2 = createApi(async () => json(502, { error: 'snapshot_failed' }));
    expect(((await api2.snapshot('camera').catch((e: unknown) => e)) as Error).message).toBe('The source didn’t return a picture.');
  });

  it('shows the backend’s own message when it sends one, such as a blocked save naming the file', async () => {
    const message = 'The settings file /data/settings.json couldn’t be loaded, so saves are blocked.';
    const api = createApi(async () => json(423, { error: 'settings_unreadable', message }));
    const err = await api.putRulesSettings(1, SETTINGS).catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 423, code: 'settings_unreadable', message });
  });

  it('passes unknown codes through', async () => {
    const api = createApi(async () => json(500, { error: 'weird' }));
    expect(((await api.getStatus().catch((e: unknown) => e)) as Error).message).toBe('weird');
  });
});

describe('snapshot', () => {
  it('returns the blob with source dimensions from headers', async () => {
    const api = createApi(async () =>
      new Response('jpegbytes', { headers: { 'X-Source-Width': '1920', 'X-Source-Height': '1080' } }));
    const snap = await api.snapshot('camera');
    expect([snap.sourceWidth, snap.sourceHeight]).toEqual([1920, 1080]);
  });

  it('surfaces 504 as a timeout ApiError', async () => {
    const api = createApi(async () => json(504, { error: 'grab timeout' }));
    const err = await api.snapshot('camera').catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 504 });
    expect((err as Error).message).toContain('timed out');
  });
});

describe('pictureSnapshot', () => {
  it('asks for the entity by id and returns the blob with its source size', async () => {
    let url = '';
    const api = createApi(async (input) => {
      url = String(input);
      return new Response('jpegbytes', { headers: { 'X-Source-Width': '1280', 'X-Source-Height': '720' } });
    });
    const snap = await api.pictureSnapshot('camera.printer');
    expect(url).toBe('/api/ha/picture?entity_id=camera.printer');
    expect([snap.sourceWidth, snap.sourceHeight]).toEqual([1280, 720]);
  });

  it('explains a picture Home Assistant would not give', async () => {
    const api = createApi(async () => json(502, { error: 'picture_failed' }));
    expect(((await api.pictureSnapshot('camera.printer').catch((e: unknown) => e)) as Error).message)
      .toBe('Home Assistant didn’t return a picture for that entity.');
  });
});

describe('restartNow', () => {
  it('stops then plays, in order', async () => {
    const calls: string[] = [];
    const api = createApi(async (url) => {
      calls.push(String(url));
      return json(200, { ok: true });
    });
    await api.restartNow();
    expect(calls).toEqual(['/stop', '/play-now']);
  });
});

describe('snapshot query', () => {
  it('names the source in an encoded query parameter', async () => {
    let url = '';
    const api = createApi(async (u) => {
      url = String(u);
      return new Response('jpeg', { headers: { 'X-Source-Width': '640', 'X-Source-Height': '480' } });
    });
    await api.snapshot('a&b');
    expect(url).toBe('/api/snapshot?source_id=a%26b');
  });
});

describe('playNow', () => {
  it('sends no body without a source, and a JSON body with one', async () => {
    const seen: (RequestInit | undefined)[] = [];
    const api = createApi(async (_u, init) => {
      seen.push(init);
      return json(200, { ok: true });
    });
    await api.playNow();
    await api.playNow('camera');
    expect(seen[0]?.body).toBeUndefined();
    expect(JSON.parse(seen[1]?.body as string)).toEqual({ source_id: 'camera' });
    expect(new Headers(seen[1]?.headers).get('Content-Type')).toBe('application/json');
  });

  it('explains an unknown source', async () => {
    const api = createApi(async () => json(404, { error: 'unknown_source' }));
    const err = await api.playNow('gone').catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 404 });
    expect((err as Error).message).not.toBe('unknown_source');
  });
});

describe('haEntities', () => {
  it('encodes the query and returns the entities', async () => {
    let url = '';
    const entities = [{ entity_id: 'sensor.noise', name: 'Noise', state: '42' }];
    const api = createApi(async (u) => {
      url = String(u);
      return json(200, entities);
    });
    expect(await api.haEntities('front door')).toEqual(entities);
    expect(url).toBe('/api/ha/entities?q=front%20door');
  });

  it('passes a domain filter to the server when given one', async () => {
    let url = '';
    const api = createApi(async (u) => {
      url = String(u);
      return json(200, []);
    });
    await api.haEntities('photo', undefined, 'image');
    expect(url).toBe('/api/ha/entities?q=photo&domain=image');
  });

  it('turns 503 into a readable Home Assistant error', async () => {
    const api = createApi(async () => json(503, { error: 'ha_unavailable', ha: 'disconnected' }));
    const err = await api.haEntities('x').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as Error).message).toContain('Home Assistant');
  });
});

describe('replay calls', () => {
  const jpeg = () => new Response('jpeg', { headers: { 'X-Source-Width': '1088', 'X-Source-Height': '1088' } });

  it('asks for a frame at an instant, encoding it', async () => {
    let url = '';
    const api = createApi(async (u) => { url = String(u); return jpeg(); });
    await api.snapshot('delivery', undefined, '2026-12-05T23:41:00.000+00:00');
    expect(url).toBe('/api/snapshot?source_id=delivery&at=2026-12-05T23%3A41%3A00.000%2B00%3A00');
  });

  it('reads moments and changes from the card routes, encoding the id and range', async () => {
    const urls: string[] = [];
    const api = createApi(async (u) => {
      urls.push(String(u));
      return json(200, String(u).endsWith('moments') ? { moments: [], retention_start: null } : []);
    });
    expect(await api.cardMoments('a&b')).toEqual({ moments: [], retention_start: null });
    expect(await api.cardChanges('a&b', '2026-12-05T20:00:00Z', '2026-12-05T21:00:00Z')).toEqual([]);
    expect(urls).toEqual(['/api/cards/a%26b/moments',
      '/api/cards/a%26b/changes?start=2026-12-05T20%3A00%3A00Z&end=2026-12-05T21%3A00%3A00Z']);
  });

  it('words replay errors for the person, not the code', async () => {
    const tooOld = createApi(async () => json(400, { error: 'at_too_old' }));
    expect(((await tooOld.snapshot('c', undefined, 'x').catch((e: unknown) => e)) as Error).message).toContain('30 days');
    const down = createApi(async () => json(503, { error: 'ha_unavailable', message: 'Home Assistant isn’t connected, so its history can’t be read.' }));
    expect(await down.cardMoments('c').catch((e: unknown) => e)).toMatchObject({ status: 503 });
  });
});

describe('receiver setup client', () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const recording = (respond: (url: string) => Response) => createApi(async (url, init) => {
    calls.push({ url: String(url), init });
    return respond(String(url));
  });

  it('posts each wizard step as JSON and reads back the shapes', async () => {
    calls.length = 0;
    const api = recording((url) => {
      if (url.endsWith('/discover')) return json(200, { receivers: [{ id: 'A', name: 'Living Room', model: 'HomeAccessory17,1', ip: '192.0.2.226', homeview: true }] });
      if (url.endsWith('/pair/start')) return json(200, { session_id: 's1' });
      if (url.endsWith('/test')) return json(200, { seconds: 15, bind_ip: '192.0.2.15' });
      if (url.endsWith('/commit')) return json(200, { configured: true, name: 'Living Room' });
      return json(200, { ok: true });
    });
    expect((await api.discoverReceivers())[0]?.name).toBe('Living Room');
    expect(await api.pairStart('A', 'HomeStage (test)')).toBe('s1');
    await api.pairFinish('s1', '1234');
    expect(await api.testReceiver('s1', '192.0.2.15')).toEqual({ seconds: 15, bind_ip: '192.0.2.15' });
    expect((await api.commitReceiver('s1')).name).toBe('Living Room');
    await api.abortReceiver();
    expect(calls.map((c) => c.url)).toEqual([
      '/api/receiver/discover', '/api/receiver/pair/start', '/api/receiver/pair/finish', '/api/receiver/test',
      '/api/receiver/commit', '/api/receiver/abort']);
    expect(JSON.parse(calls[1]!.init!.body as string)).toEqual({ receiver: 'A', client_name: 'HomeStage (test)' });
    expect(JSON.parse(calls[2]!.init!.body as string)).toEqual({ session_id: 's1', pin: '1234' });
    expect(new Headers(calls[2]!.init!.headers).get('Content-Type')).toBe('application/json');
  });

  it('sends the session id when asking for a new code', async () => {
    calls.length = 0;
    const api = recording(() => json(200, { session_id: 's1' }));
    await api.pairStart('A', 'HomeStage', 's1');
    expect(JSON.parse(calls[0]!.init!.body as string)).toEqual({ receiver: 'A', client_name: 'HomeStage', session_id: 's1' });
  });

  it('reads a scan miss as null and keeps the error code of a failed step', async () => {
    const miss = createApi(async () => json(404, { error: 'not_found' }));
    expect(await miss.scanReceiver('192.0.2.99')).toBeNull();
    const wrong = createApi(async () => json(422, { error: 'pin_mismatch' }));
    const err = await wrong.pairFinish('s1', '9999').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 422, code: 'pin_mismatch' });
  });

  it('gets the receiver and this host’s addresses', async () => {
    const api = createApi(async (url) => String(url).endsWith('/interfaces')
      ? json(200, { addresses: [{ ip: '192.0.2.15', interface: 'eth0', same_network: true }], recommended: '192.0.2.15', fixed: null })
      : json(200, { configured: false, managed_by_config: false, name: null, ip: null, model: null, bind_ip: null, client_name: null }));
    expect((await api.receiverInterfaces()).recommended).toBe('192.0.2.15');
    expect((await api.getReceiver()).configured).toBe(false);
  });
});

describe('Apple TV client', () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const api = createApi(async (url, init) => {
    calls.push({ url: String(url), init });
    const path = String(url);
    if (path === '/api/apple-tvs') return json(200, { devices: [], max: 5 });
    if (path.endsWith('/discover')) return json(200, { apple_tvs: [{ id: 'ATV-1', name: 'Den', model: null, ip: '192.0.2.4', companion: true, added: false }] });
    if (path.endsWith('/scan')) return json(404, { error: 'not_found' });
    if (path.endsWith('/pair/start')) return json(200, { session_id: 's1' });
    if (path.endsWith('/pair/finish') || path.endsWith('/pair/skip')) return json(200, { done: true, next: null, device_id: 'den' });
    if (path.endsWith('/apps') || path.endsWith('/apps/refresh')) return json(200, { apps: [{ bundle_id: 'com.x', name: 'X' }] });
    if (init?.method === 'DELETE') return json(409, { error: 'in_use', sources: ['TV now'], rules: ['TV time'] });
    return json(200, { ok: true });
  });

  it('posts each Add Apple TV step as JSON and reads back the shapes', async () => {
    calls.length = 0;
    expect(await api.listAppleTvs()).toEqual({ devices: [], max: 5 });
    expect((await api.discoverAppleTvs())[0]!.id).toBe('ATV-1');
    expect(await api.scanAppleTv('192.0.2.9')).toBeNull();
    expect(await api.atvPairStart('ATV-1', 'airplay')).toBe('s1');
    await api.atvPairStart('ATV-1', 'companion', 's1');
    expect(await api.atvPairFinish('s1', '1234')).toEqual({ done: true, next: null, device_id: 'den' });
    expect((await api.atvPairSkip('s1')).device_id).toBe('den');
    await api.atvPairCancel();
    const bodies = calls.filter((c) => c.init?.method === 'POST').map((c) => [c.url, JSON.parse(String(c.init?.body))]);
    expect(bodies).toEqual([
      ['/api/apple-tvs/discover', {}],
      ['/api/apple-tvs/scan', { ip: '192.0.2.9' }],
      ['/api/apple-tvs/pair/start', { device: 'ATV-1', protocol: 'airplay' }],
      ['/api/apple-tvs/pair/start', { device: 'ATV-1', protocol: 'companion', session_id: 's1' }],
      ['/api/apple-tvs/pair/finish', { session_id: 's1', pin: '1234' }],
      ['/api/apple-tvs/pair/skip', { session_id: 's1' }],
      ['/api/apple-tvs/pair/cancel', {}],
    ]);
  });

  it('reads a 409 removal as the names that still use it', async () => {
    const err = await api.removeAppleTv('living room').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(AppleTvInUseError);
    expect((err as AppleTvInUseError).sources).toEqual(['TV now']);
    expect((err as AppleTvInUseError).rules).toEqual(['TV time']);
    expect(calls.at(-1)!.url).toBe('/api/apple-tvs/living%20room');
  });

  it('lists and refreshes the installed apps, and names the artwork thumbnail', async () => {
    expect(await api.appleTvApps('den')).toEqual([{ bundle_id: 'com.x', name: 'X' }]);
    expect(await api.refreshAppleTvApps('den')).toEqual([{ bundle_id: 'com.x', name: 'X' }]);
    expect(calls.at(-1)!.init?.method).toBe('POST');
    expect(appleTvArtworkUrl('den', 'h 1')).toBe('/api/apple-tvs/den/artwork?v=h%201');
  });
});

describe('snapshotUrl', () => {
  it('names the source, and a version that makes the browser fetch a new frame', () => {
    expect(snapshotUrl('tv time', 7)).toBe('/api/snapshot?source_id=tv%20time&v=7');
  });
});

describe('app icons', () => {
  it('lists the apps with their icon source', async () => {
    const apps = [{ bundle_id: 'com.example.player', name: 'Example+', source: 'itunes' }];
    const api = createApi(async (url) => {
      expect(url).toBe('/api/app-icons');
      return json(200, { apps });
    });
    expect(await api.appIcons()).toEqual(apps);
  });

  it('uploads the file as the raw body of a PUT to the encoded bundle id', async () => {
    let seen: { url: string; init?: RequestInit } | undefined;
    const api = createApi(async (url, init) => {
      seen = { url: String(url), init };
      return json(200, { bundle_id: 'com.example.a b', source: 'upload' });
    });
    const file = new Blob([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], { type: 'image/png' });
    expect(await api.uploadAppIcon('com.example.a b', file)).toEqual({ bundle_id: 'com.example.a b', source: 'upload' });
    expect(seen?.url).toBe('/api/app-icons/com.example.a%20b');
    expect(seen?.init?.method).toBe('PUT');
    expect(seen?.init?.body).toBe(file);
  });

  it('explains a refused upload', async () => {
    const api = createApi(async () => json(415, { error: 'unsupported_type' }));
    const err = await api.uploadAppIcon('com.example.player', new Blob(['<svg/>'])).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).message).toBe('Use a PNG or JPEG file.');
    expect((err as ApiError).status).toBe(415);
  });

  it('removes an upload with DELETE and returns the source shown now', async () => {
    let method: string | undefined;
    const api = createApi(async (_url, init) => {
      method = init?.method;
      return json(200, { bundle_id: 'com.example.player', source: 'itunes', removed: true });
    });
    expect(await api.deleteAppIcon('com.example.player')).toEqual({ bundle_id: 'com.example.player', source: 'itunes', removed: true });
    expect(method).toBe('DELETE');
  });

  it('builds a preview URL that changes with its version', () => {
    expect(appIconUrl('com.example.a b', 3)).toBe('/api/app-icons/com.example.a%20b?v=3');
  });
});

describe('place search and the Home Assistant home', () => {
  it('geocode sends the query encoded and returns the results', async () => {
    let seen = '';
    const place = { name: 'Springfield', admin: null, country: null, lat: 41.5, lon: -121.9, tz: 'America/Chicago' };
    const api = createApi(async (url) => {
      seen = String(url);
      return json(200, { results: [place] });
    });
    expect(await api.geocode('St. John & Co')).toEqual([place]);
    expect(seen).toBe('/api/geocode?q=St.%20John%20%26%20Co');
  });

  it('geocode throws the server message on a 502', async () => {
    const api = createApi(async () => json(502, { error: 'geocode_failed', message: 'couldn’t reach the search service' }));
    await expect(api.geocode('x')).rejects.toMatchObject({ message: 'couldn’t reach the search service' });
  });

  it('sportsTeams asks the director for one league and returns its teams', async () => {
    let seen = '';
    const teams = [{ id: '18', abbr: 'NY', name: 'New York Knicks', logo: 'https://a.espncdn.com/i/teamlogos/nba/500/ny.png' }];
    const api = createApi(async (url) => {
      seen = String(url);
      return json(200, teams);
    });
    expect(await api.sportsTeams('nba')).toEqual(teams);
    expect(seen).toBe('/api/sports/teams?league=nba');
  });

  it('sportsTeams rejects when the director cannot reach ESPN (502)', async () => {
    const api = createApi(async () => json(502, { error: 'teams_failed' }));
    await expect(api.sportsTeams('nba')).rejects.toBeInstanceOf(Error);
  });

  it('haHome is null when Home Assistant has no home (404)', async () => {
    const api = createApi(async () => json(404, { error: 'no_home' }));
    expect(await api.haHome()).toBeNull();
  });

  it('haHome returns the home', async () => {
    const api = createApi(async () => json(200, { lat: 41, lon: -122.4, tz: null }));
    expect(await api.haHome()).toEqual({ lat: 41, lon: -122.4, tz: null });
  });
});

describe('network failures', () => {
  it.each([
    ['a failed connection', new TypeError('Failed to fetch')],
    ['a timed out request', new DOMException('signal timed out', 'TimeoutError')],
  ])('says the director is unreachable for %s', async (_name, failure) => {
    const api = createApi(async () => { throw failure; });
    await expect(api.getStatus()).rejects.toThrow(UNREACHABLE);
  });

  it('leaves a cancelled request as it is', async () => {
    const api = createApi(async () => { throw new DOMException('aborted', 'AbortError'); });
    await expect(api.getStatus()).rejects.toMatchObject({ name: 'AbortError' });
  });
});
