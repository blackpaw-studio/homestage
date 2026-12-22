// Which triggers Home Assistant answers. `agenda.today` looks like an HA entity but is the director's own,
// built from whichever calendars are set up, so nothing about it waits on HA.
import { AGENDA_TODAY } from './activitiesForm';
import type { Trigger } from './api';

export const isAgenda = (t: Trigger): boolean => t.type === 'ha_state' && t.entity_id === AGENDA_TODAY;

/** Whether only Home Assistant can answer the trigger: a sensor state or a pop-up event. */
export const needsHa = (t: Trigger): boolean => t.type === 'ha_event' || (t.type === 'ha_state' && !isAgenda(t));

export const CALENDARS_WAIT = 'Waiting on your calendars';
