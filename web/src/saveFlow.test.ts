import { describe, expect, it } from 'vitest';
import {
  ApiError,
  InvalidSettingsError,
  SourceInUseError,
  StaleSettingsError,
  type Api,
  type RulesSettings,
  type RulesSettingsResponse,
} from './api';
import { saveRulesSettings } from './saveFlow';

const SETTINGS: RulesSettings = { enabled: true, retry_count: 3,
  map_tiles: { url_template: 'https://t.example/{z}/{x}/{y}.png', attribution: '© Example', api_key_set: false }, sources: [], rules: [], icon_storefront: 'us' };
const LOADED = { settings_version: 4, settings: SETTINGS } as RulesSettingsResponse;
const apiThat = (put: Api['putRulesSettings']) => ({ putRulesSettings: put }) as unknown as Api;

describe('saveRulesSettings', () => {
  it('saves against the loaded version', async () => {
    let version = -1;
    const saved = { ...LOADED, settings_version: 5 };
    const out = await saveRulesSettings(apiThat(async (v) => { version = v; return saved; }), LOADED, SETTINGS);
    expect(out).toEqual({ kind: 'saved', response: saved });
    expect(version).toBe(4);
  });

  it('reports 422 fields as invalid', async () => {
    const out = await saveRulesSettings(apiThat(async () => { throw new InvalidSettingsError({ 'rules.0.name': 'x' }); }), LOADED, SETTINGS);
    expect(out).toEqual({ kind: 'invalid', fields: { 'rules.0.name': 'x' } });
  });

  it('hands back the latest settings on a stale save, never re-sending', async () => {
    const latest = { ...LOADED, settings_version: 9 };
    let calls = 0;
    const out = await saveRulesSettings(
      apiThat(async () => { calls += 1; throw new StaleSettingsError(latest); }), LOADED, SETTINGS);
    expect(out).toEqual({ kind: 'conflict', latest });
    expect(calls).toBe(1);
  });

  it('names the rules that still use a deleted source', async () => {
    const out = await saveRulesSettings(
      apiThat(async () => { throw new SourceInUseError('sky', ['Morning', 'Door']); }), LOADED, SETTINGS);
    expect(out).toEqual({ kind: 'source_in_use', sourceId: 'sky', rules: ['Morning', 'Door'] });
  });

  it('rethrows anything else', async () => {
    const boom = new ApiError(500, 'boom');
    await expect(saveRulesSettings(apiThat(async () => { throw boom; }), LOADED, SETTINGS)).rejects.toBe(boom);
  });
});
