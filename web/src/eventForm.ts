// Pure logic for the card's event layout: the draft's `event` block, validation mirrored from
// director/rules.py (EventCard), and the save payload. An unset age or player is left off the
// draft, as the server leaves it off a saved card.
import type { Card, EventCard, PlayerKey } from './api';
import type { FieldErrors } from './formRules';
import { playerKeyOf, validPlayerId } from './haPlayerModel';

export const MAX_EVENT_NAME = 24;
export const MAX_EVENT_AGE = 120;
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

/** The card's title, which the event layout has no field for. */
export const eventTitle = (event: EventCard): string => `${event.name.trim()}’s birthday`;

/** The player's id, or '' when none is picked. */
export const eventPlayerId = (event: EventCard): string => (event.player ? playerKeyOf(event.player) : '');

export function eventErrors(event: EventCard): FieldErrors {
  const out: Record<string, string> = {};
  const name = event.name.trim();
  if (!name) out['card.event.name'] = 'Type a name.';
  else if ([...name].length > MAX_EVENT_NAME) out['card.event.name'] = `Keep the name to ${MAX_EVENT_NAME} characters.`;
  else if (HIDDEN_CHARS.test(name)) out['card.event.name'] = 'The name can’t have line breaks or other hidden characters.';
  const { age } = event;
  if (age != null && !(Number.isInteger(age) && age >= 1 && age <= MAX_EVENT_AGE)) {
    out['card.event.age'] = `Age is a whole number from 1 to ${MAX_EVENT_AGE}, or empty.`;
  }
  const player = event.player;
  if (player?.entity_id && !validPlayerId(player.entity_id)) out['card.event.player.entity_id'] = 'Pick a media player.';
  return out;
}

/** An event card as it is saved: nothing from the other layouts, and no age or player unless set. */
export function eventPayload(event: EventCard): Card {
  const named = setEventName(event, event.name.trim());
  const picked = setEventPlayer(named, eventPlayerId(named) ? named.player ?? null : null);
  return {
    title: eventTitle(picked), fields: [], highlight_field: null, image_entity: null, map: null,
    layout: 'event', event: setEventAge(picked, picked.age ?? null),
  };
}
