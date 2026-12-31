// The gallery's topics, each made of one or two recipes (gallery.ts): a card, and optionally a rule that plays a
// source for it. One Add builds every chosen part in a single result, so one save puts them in together or not at all.
import type { RulesSettings } from './api';
import {
  blockedFor, recipeById, type BuildResult, type EntityInput, type GalleryContext, type GalleryInputs, type InputKind, type Recipe,
} from './gallery';

export interface TopicPart {
  readonly recipe: string;
  /** Present for a part the page offers behind a switch (off by default); its label. */
  readonly toggle?: string;
}

export interface Topic {
  readonly id: string;
  readonly title: string;
  /** The one sentence on the topic's page. */
  readonly blurb: string;
  /** Can be added again (another team, another window); never shown as added. */
  readonly repeatable: boolean;
  readonly parts: readonly TopicPart[];
  /** The lede when only the part behind the switch is left; default: the rule-for-the-camera wording. */
  readonly lockedLede?: string;
  /** Inputs this topic starts on instead of the shared ones (the agenda's morning window). */
  readonly defaults?: Partial<GalleryInputs>;
}

export const TOPICS: readonly Topic[] = [
  {
    id: 'my-team', title: 'My team', repeatable: true,
    blurb: 'Live scores for your team on the HomeView, whenever they play.',
    parts: [{ recipe: 'team-games' }, { recipe: 'team-live', toggle: 'Also play the camera while the game is on' }],
  },
  {
    id: 'rain', title: 'Rain', repeatable: false,
    blurb: 'The chance of rain over the next hour, shown when it’s likely.',
    parts: [{ recipe: 'rain' }, { recipe: 'rain-near', toggle: 'Also play the camera when rain is near' }],
  },
  {
    id: 'alerts', title: 'Weather alerts', repeatable: false,
    blurb: 'National Weather Service alerts for your home, shown while one is active. US only.',
    parts: [{ recipe: 'alerts' }],
  },
  {
    id: 'now-playing', title: 'Now Playing', repeatable: false,
    blurb: 'Show what an Apple TV or Home Assistant player is playing, while it plays.',
    parts: [{ recipe: 'now-playing' }, { recipe: 'now-playing-activity', toggle: 'Also show it as a pill over other scenes' }],
    lockedLede: 'You already have a Now Playing rule. Add a pill that shows what’s playing over other scenes.',
  },
  {
    id: 'golden-hour', title: 'Golden hour', repeatable: false,
    blurb: 'Play a source from 45 minutes before sunset until 15 minutes after.',
    parts: [{ recipe: 'golden-hour' }],
  },
  {
    id: 'mornings', title: 'Mornings', repeatable: true,
    blurb: 'Play a source on weekday mornings, between two times.',
    parts: [{ recipe: 'weekday-mornings' }],
  },
  {
    id: 'doorbell', title: 'Doorbell', repeatable: true,
    blurb: 'Show a camera for a few seconds when someone rings, then go back to what was playing.',
    parts: [{ recipe: 'doorbell-popup' }],
  },
  {
    id: 'someone-at-camera', title: 'Someone at the camera', repeatable: true,
    blurb: 'Show a camera for a few seconds when it sees a person, then go back to what was playing.',
    parts: [{ recipe: 'camera-person-popup' }],
  },
  {
    id: 'delivery', title: 'Delivery', repeatable: true,
    blurb: 'Track a food order on the HomeView while it’s on its way.',
    parts: [{ recipe: 'delivery-card' }],
  },
  {
    id: 'progress', title: 'Progress', repeatable: true,
    blurb: 'Show a 3D print or an appliance’s progress while it runs.',
    parts: [{ recipe: 'progress-card' }],
  },
  {
    id: 'morning-briefing', title: 'Morning briefing', repeatable: false,
    blurb: 'Today’s weather and events for your location in Settings, on the HomeView between two times.',
    parts: [{ recipe: 'morning-briefing' }, { recipe: 'agenda-rule-off', toggle: 'Turn off the agenda rule' }],
    defaults: { start: '07:00', end: '10:00' },
  },
  {
    id: 'agenda', title: 'Today’s agenda', repeatable: false,
    blurb: 'What is left on your calendars today, on the HomeView between two times.',
    parts: [{ recipe: 'agenda-today' }],
    defaults: { start: '07:00', end: '10:00' },
  },
  {
    id: 'next-up', title: 'Next up', repeatable: false,
    blurb: 'A chip beside the clock counting down to your next event.',
    parts: [{ recipe: 'next-up' }],
  },
];

/** The inputs a topic's page starts on: the shared ones, with the topic's own defaults over them. */
export const topicInputs = (topic: Topic, base: GalleryInputs): GalleryInputs =>
  topic.defaults === undefined ? base : { ...base, ...topic.defaults };

export interface TopicPlan {
  /** Everything the topic can create is already there. */
  readonly added: boolean;
  /** What Add will create, in order. */
  readonly parts: readonly Recipe[];
  /** The switch the page shows. `locked`: the optional part is all that is left, so it is on and not a choice. */
  readonly toggle: { readonly label: string; readonly on: boolean; readonly locked: boolean } | null;
  /** The pickers the page shows: those of the parts Add will create. */
  readonly inputs: readonly InputKind[];
  /** The entity pickers the page shows: those of the parts Add will create. */
  readonly entityInputs: readonly EntityInput[];
}

const INPUT_KINDS = ['team', 'player', 'source', 'calendar', 'window', 'unit', 'lead', 'entity'] as const;

/** Required pickers first, then the optional ones, each group in declared order. */
export const orderEntityInputs = (inputs: readonly EntityInput[]): readonly EntityInput[] =>
  [...inputs.filter((e) => !e.optional), ...inputs.filter((e) => e.optional)];

const recipeOf = (part: TopicPart): Recipe => {
  const r = recipeById(part.recipe);
  if (!r) throw new Error(`topic part names no recipe: ${part.recipe}`);
  return r;
};

/** What the topic's page offers against these settings. `wantOptional` is the switch's position. */
export function planTopic(s: RulesSettings, topic: Topic, inputs: GalleryInputs, wantOptional: boolean, ctx: GalleryContext): TopicPlan {
  const remaining = topic.parts.filter((p) => !recipeOf(p).done(s, inputs, ctx));
  // A one-off the picked inputs already have (this player's rule, with others still to set up) can't be built again.
  const open = remaining.filter((p) => recipeOf(p).repeatable || !recipeOf(p).added(s, inputs));
  const required = open.filter((p) => p.toggle === undefined);
  const optional = open.filter((p) => p.toggle !== undefined);
  const first = optional[0];
  const toggle = first?.toggle === undefined ? null : { label: first.toggle, on: required.length === 0 || wantOptional, locked: required.length === 0 };
  const parts = [...required, ...(toggle?.on ? optional : [])].map(recipeOf);
  const kinds = new Set(parts.flatMap((r) => r.inputs));
  // A recipe that doesn't need Home Assistant offers its entity pickers only while it is connected.
  const entityInputs = orderEntityInputs(parts.flatMap((r) => (ctx.haConnected || r.inputs.includes('entity') ? r.entityInputs ?? [] : [])));
  return { added: remaining.length === 0, parts, toggle, inputs: INPUT_KINDS.filter((k) => kinds.has(k)), entityInputs };
}

const sum = (parts: readonly Recipe[], key: 'activities' | 'sources' | 'rules'): number => parts.reduce((n, r) => n + (r.adds[key] ?? 0), 0);

/** Why the plan can't be added to these settings at all, whatever the inputs' values; null when it can. */
export function topicBlocked(s: RulesSettings, plan: TopicPlan, ctx: GalleryContext): string | null {
  const adds = { activities: sum(plan.parts, 'activities'), sources: sum(plan.parts, 'sources'), rules: sum(plan.parts, 'rules') };
  return blockedFor(s, adds, plan.inputs, ctx);
}

/** The settings with exactly these parts added, or why they can't be. A part that is a one-off and already exists
 * blocks the whole save, so a conflict rebase never adds, or drops, a part the user did not choose. */
function buildParts(s: RulesSettings, topic: Topic, parts: readonly Recipe[], inputs: GalleryInputs, ctx: GalleryContext): BuildResult {
  if (parts.some((r) => !r.reapplies && r.done(s, inputs, ctx))) return { blocked: `${topic.title} is already added.` };
  const kinds = new Set(parts.flatMap((r) => r.inputs));
  const blocked = blockedFor(s, { activities: sum(parts, 'activities'), sources: sum(parts, 'sources'), rules: sum(parts, 'rules') }, INPUT_KINDS.filter((k) => kinds.has(k)), ctx);
  if (blocked) return { blocked };
  let current = s;
  for (const recipe of parts) {
    const out = recipe.build(current, inputs);
    if ('blocked' in out) return out;
    current = out.settings;
  }
  return { settings: current };
}

/** The settings with every part the page plans added, or why it can't be. */
export function buildTopic(s: RulesSettings, topic: Topic, inputs: GalleryInputs, wantOptional: boolean, ctx: GalleryContext): BuildResult {
  const plan = planTopic(s, topic, inputs, wantOptional, ctx);
  if (plan.added) return { blocked: `${topic.title} is already added.` };
  if (plan.parts.length === 0) return { blocked: 'This player is already set up. Pick another.' };
  return buildParts(s, topic, plan.parts, inputs, ctx);
}

/** The sentence under the topic's title: its blurb, or, when only the part behind the switch is left, what that part
 * adds (the rule that plays the camera, unless the topic says otherwise). */
export const topicLede = (topic: Topic, plan: TopicPlan): string =>
  plan.toggle?.locked === true
    ? topic.lockedLede ?? `${topic.title} is already on the header. Add a rule to play the camera when it’s needed.`
    : topic.blurb;

/** The topic is done for the grid's check: everything it can create exists. */
export const topicAdded = (s: RulesSettings, topic: Topic, inputs: GalleryInputs, ctx: GalleryContext): boolean =>
  planTopic(s, topic, inputs, false, ctx).added;

/** The edit a save applies to the latest settings: exactly the parts (recipe ids) the page planned when Add was tapped,
 * not a fresh plan. A blocked topic throws its reason: a save must stop and say why, never report success for settings
 * it left unchanged. */
export const topicApply = (topic: Topic, partIds: readonly string[], inputs: GalleryInputs, ctx: GalleryContext) =>
  (base: RulesSettings): RulesSettings => {
    const parts = partIds.map((id) => recipeOf({ recipe: id }));
    const out = buildParts(base, topic, parts, inputs, ctx);
    if ('blocked' in out) throw new Error(out.blocked);
    return out.settings;
  };
