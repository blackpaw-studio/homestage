// The one-line status under each rule on the Rules page").
import type { Rule, Status, WeatherStatus, WeatherTrigger } from './api';
import { CALENDARS_WAIT, isAgenda } from './needsHa';
import { SEVERITY_NAME } from './ruleText';
import { dayOffset, fmtAtDay, fmtTime } from './format';
import { clock12, inHours } from './ruleText';

export interface StatusLine {
  readonly text: string;
  readonly tone: '' | 'live' | 'error' | 'off';
}

/** Why a weather rule isn't playing: a source with no data reads differently from a condition that isn't met. */
function weatherWaiting(trigger: WeatherTrigger, weather: WeatherStatus): StatusLine {
  if (trigger.condition === 'alert') {
    if (weather.alerts === 'not_covered') return { text: 'NWS doesn’t cover this location', tone: 'error' };
    if (weather.alerts === 'waiting') return { text: 'No alert data yet', tone: '' };
    const level = trigger.min_severity === 'extreme' ? 'Extreme' : `${SEVERITY_NAME[trigger.min_severity]}-or-worse`;
    return { text: `No ${level} alerts`, tone: '' };
  }
  return { text: weather.rain === 'waiting' ? 'No rain data yet' : 'Waiting for rain', tone: '' };
}

export function ruleStatusLine(rule: Rule, s: Status, now: Date, tz: string): StatusLine {
  const cur = s.current;
  if (cur && cur.rule_id === rule.id && s.state === 'waiting') return { text: 'Waiting for the HomeView', tone: '' };
  if (cur && cur.rule_id === rule.id && s.state !== 'idle') {
    if (cur.until_kind === 'rotation' && cur.rotation) {
      return { text: `Rotating · ${cur.rotation.index} of ${cur.rotation.count}`, tone: 'live' };
    }
    const held = rule.trigger.type === 'now_playing' ? ' while the Apple TV plays'
      : rule.trigger.type === 'weather' ? ' while the weather matches'
        : rule.trigger.type === 'sports' ? ' while the game is live'
          : isAgenda(rule.trigger) ? ' while the agenda matches' : ' while the sensor matches';
    const until = cur.until_kind === 'sensor' ? held
      : cur.until ? ` until ${dayOffset(cur.until, now, tz) === 0 ? fmtTime(cur.until, tz) : fmtAtDay(cur.until, now, tz)}` : '';
    return { text: `Playing${until}`, tone: 'live' };
  }
  if (s.state === 'unconfigured' || s.state === 'setup') return { text: 'Waiting for setup', tone: 'off' };
  if (!rule.enabled) return { text: 'Off', tone: 'off' };
  if (!s.enabled) return { text: 'Rules are off', tone: 'off' };
  const h = rule.active_hours;
  const hours = !h ? '' : inHours(h, now.toISOString(), tz) ? ` · until ${clock12(h.end)}` : ` · from ${clock12(h.start)}`;
  if (rule.trigger.type === 'now_playing') return { text: `Waiting on the Apple TV${hours}`, tone: '' };
  if (rule.trigger.type === 'sports') return { text: `Waiting for the game${hours}`, tone: '' };
  if (rule.trigger.type === 'weather') {
    const w = weatherWaiting(rule.trigger, s.weather);
    return w.tone === 'error' ? w : { ...w, text: `${w.text}${hours}` };
  }
  // The agenda is the director's own: Home Assistant being down doesn't stop it.
  if (isAgenda(rule.trigger)) return { text: `${CALENDARS_WAIT}${hours}`, tone: '' };
  if (rule.trigger.type === 'ha_state' || rule.trigger.type === 'ha_event') {
    if (s.ha === 'disconnected') return { text: 'Can’t match while Home Assistant is disconnected', tone: 'error' };
    if (s.ha === 'unconfigured') return { text: 'Can’t match until Home Assistant is configured', tone: 'error' };
    return { text: `Waiting on ${rule.trigger.type === 'ha_event' ? 'event' : 'sensor'}${hours}`, tone: '' };
  }
  const at = s.rules.find((o) => o.rule_id === rule.id)?.at;
  return at ? { text: `Next ${fmtAtDay(at, now, tz)}`, tone: '' } : { text: 'Nothing in the next few days', tone: '' };
}
