// Pure logic for the card's event layout: the draft's `event` block, validation mirrored from
// director/rules.py (EventCard), and the save payload. An unset age or player, or an empty
// message list, is left off the draft, as the server leaves it off a saved card.
import type { Card, EventCard, EventType, PlayerKey } from './api';
import type { FieldErrors } from './formRules';
import { playerKeyOf, validPlayerId } from './haPlayerModel';

export const MAX_EVENT_NAME = 24;
export const MAX_EVENT_AGE = 120;
export const MAX_EVENT_MESSAGES = 40;
export const MAX_EVENT_MESSAGE = 100;
export const MAX_PLAYBACK_DELAY_S = 30;
const DEFAULT_PLAYBACK_DELAY_S = 5;
const NEW_YEAR_TITLE = 'New Year';
// As the server's EntityId.
const ENTITY_ID = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const MAX_ENTITY_ID = 255;
const MESSAGES_PATH = 'card.event.messages';
// Control characters and line or paragraph breaks, as the server refuses them.
const HIDDEN_CHARS = /[\p{Cc}\p{Zl}\p{Zp}]/u;

export const emptyEvent = (): EventCard => ({ type: 'birthday', name: '' });

export const setEventName = (event: EventCard, name: string): EventCard => ({ ...event, name });

export function setEventAge(event: EventCard, age: number | null): EventCard {
  const { age: _age, ...rest } = event;
  return age === null ? rest : { ...rest, age };
}

export function setEventPlayer(event: EventCard, player: PlayerKey | null): EventCard {
  const { player: _player, ...rest } = event;
  return player === null ? rest : { ...rest, player };
}

/** A New Year card's delay, with the default when the draft has none. */
export const eventDelay = (event: EventCard): number | null =>
  event.playback_delay_s === undefined ? DEFAULT_PLAYBACK_DELAY_S : event.playback_delay_s;

/** What was typed for the other type stays in the draft; eventPayload leaves it out. */
export const setEventType = (event: EventCard, type: EventType): EventCard => ({ ...event, type });

export const setEventEntity = (event: EventCard, entity: string | null): EventCard => ({ ...event, entity });

export const setEventDelay = (event: EventCard, playback_delay_s: number | null): EventCard => ({ ...event, playback_delay_s });

/** The draft's messages are the text area's lines as typed; blank ones go when it is saved. */
export function setEventMessages(event: EventCard, text: string): EventCard {
  const { messages: _messages, ...rest } = event;
  return text === '' ? rest : { ...rest, messages: text.split('\n') };
}

export const messagesText = (event: EventCard): string => (event.messages ?? []).join('\n');

/** The messages as they are saved, each with the line it was typed on, from 1. */
const savedMessages = (event: EventCard) =>
  (event.messages ?? []).map((raw, i) => ({ text: raw.trim().replace(/\s+/g, ' '), line: i + 1 })).filter(({ text }) => text !== '');

export const messageCount = (event: EventCard): number => savedMessages(event).length;

/** What is wrong with the messages, naming the line when it is one of them. */
export function messagesError(event: EventCard, errors: FieldErrors): string | null {
  const found = Object.entries(errors).find(([path]) => path === MESSAGES_PATH || path.startsWith(`${MESSAGES_PATH}.`));
  if (!found) return null;
  const [path, problem] = found;
  const at = savedMessages(event)[Number(path.slice(MESSAGES_PATH.length + 1) || NaN)];
  return at ? `Line ${at.line}: ${problem}` : problem;
}

/** The card's title, which the event layout has no field for. */
export const eventTitle = (event: EventCard): string =>
  event.type === 'new_year' ? NEW_YEAR_TITLE : `${(event.name ?? '').trim()}’s birthday`;

/** The player's id, or '' when none is picked. */
export const eventPlayerId = (event: EventCard): string => (event.player ? playerKeyOf(event.player) : '');

function newYearErrors(event: EventCard): FieldErrors {
  const out: Record<string, string> = {};
  const { entity } = event;
  if (entity != null && !(ENTITY_ID.test(entity) && entity.length <= MAX_ENTITY_ID)) out['card.event.entity'] = 'Pick an entity.';
  const delay = eventDelay(event);
  if (!(delay !== null && delay >= 0 && delay <= MAX_PLAYBACK_DELAY_S)) {
    out['card.event.playback_delay_s'] = `Delay is 0 to ${MAX_PLAYBACK_DELAY_S} seconds.`;
  }
  return out;
}

export function eventErrors(event: EventCard): FieldErrors {
  if (event.type === 'new_year') return newYearErrors(event);
  const out: Record<string, string> = {};
  const name = (event.name ?? '').trim();
  if (!name) out['card.event.name'] = 'Type a name.';
  else if ([...name].length > MAX_EVENT_NAME) out['card.event.name'] = `Keep the name to ${MAX_EVENT_NAME} characters.`;
  else if (HIDDEN_CHARS.test(name)) out['card.event.name'] = 'The name can’t have line breaks or other hidden characters.';
  const { age } = event;
  if (age != null && !(Number.isInteger(age) && age >= 1 && age <= MAX_EVENT_AGE)) {
    out['card.event.age'] = `Age is a whole number from 1 to ${MAX_EVENT_AGE}, or empty.`;
  }
  const player = event.player;
  if (player?.entity_id && !validPlayerId(player.entity_id)) out['card.event.player.entity_id'] = 'Pick a media player.';
  const messages = savedMessages(event);
  if (messages.length > MAX_EVENT_MESSAGES) out[MESSAGES_PATH] = `Keep it to ${MAX_EVENT_MESSAGES} messages.`;
  messages.forEach(({ text }, i) => {
    if ([...text].length > MAX_EVENT_MESSAGE) out[`${MESSAGES_PATH}.${i}`] = `Keep each message to ${MAX_EVENT_MESSAGE} characters.`;
    else if (HIDDEN_CHARS.test(text)) out[`${MESSAGES_PATH}.${i}`] = 'A message can’t have hidden characters.';
  });
  return out;
}

function birthdayPayload(event: EventCard): EventCard {
  const { entity: _entity, playback_delay_s: _delay, ...own } = event;
  const named = setEventName(own, (own.name ?? '').trim());
  const picked = setEventPlayer(named, eventPlayerId(named) ? named.player ?? null : null);
  return setEventMessages(setEventAge(picked, picked.age ?? null), savedMessages(picked).map(({ text }) => text).join('\n'));
}

const newYearPayload = (event: EventCard): EventCard =>
  ({ type: 'new_year', entity: event.entity ?? null, playback_delay_s: eventDelay(event) });

/** An event card as it is saved: nothing from the other layouts or the other type, and nothing optional unless set. */
export function eventPayload(event: EventCard): Card {
  return {
    title: eventTitle(event), fields: [], highlight_field: null, image_entity: null, map: null,
    layout: 'event',
    event: event.type === 'new_year' ? newYearPayload(event) : birthdayPayload(event),
  };
}
