import {
  InvalidSettingsError,
  SourceInUseError,
  StaleSettingsError,
  type Api,
  type RulesSettings,
  type RulesSettingsResponse,
} from './api';

export type RulesSaveOutcome =
  | { readonly kind: 'saved'; readonly response: RulesSettingsResponse }
  /** Server field paths, e.g. `rules.0.trigger.days`; scope them with the form's *ErrorsFromServer. */
  | { readonly kind: 'invalid'; readonly fields: Readonly<Record<string, string>> }
  /** Saved elsewhere since loading: the caller shows `latest` and never re-sends the stale draft. */
  | { readonly kind: 'conflict'; readonly latest: RulesSettingsResponse }
  | { readonly kind: 'source_in_use'; readonly sourceId: string; readonly rules: readonly string[] };

/** PUT the v3 draft against the loaded version and classify the refusals the page must explain. */
export async function saveRulesSettings(
  api: Api,
  loaded: RulesSettingsResponse,
  draft: RulesSettings,
): Promise<RulesSaveOutcome> {
  try {
    return { kind: 'saved', response: await api.putRulesSettings(loaded.settings_version, draft) };
  } catch (e) {
    if (e instanceof InvalidSettingsError) return { kind: 'invalid', fields: e.fields };
    if (e instanceof SourceInUseError) return { kind: 'source_in_use', sourceId: e.sourceId, rules: e.rules };
    if (e instanceof StaleSettingsError) return { kind: 'conflict', latest: e.current };
    throw e;
  }
}
