// The Python side (tests/test_gallery_fixture.py) validates exactly these bytes against the real settings
// validator. Regenerate with `UPDATE_GALLERY_FIXTURE=1 npx vitest run src/gallery.fixture.test.ts`; without it this
// fails when gallery.ts changed and the committed file didn't, so a recipe can't drift from the server's rules.
import fs from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { RulesSettings } from './api';
import { MAX_ACTIVITIES, SPORTS_LEAGUES } from './activitiesForm';
import { RECIPES, type GalleryInputs } from './gallery';
import { BASE, INPUTS, KITCHEN_SPEAKER, NOW_PLAYING_SOURCE } from './galleryBase';
import { MAX_RULES } from './ruleForm';
import { MAX_SOURCES } from './sourceForm';

const FIXTURE = new URL('../../tests/fixtures/gallery/recipes.json', import.meta.url);
const APPLE_TV_IDS = ['living-room', 'bedroom'];
const TAKEN: RulesSettings = { ...BASE, sources: [...BASE.sources, NOW_PLAYING_SOURCE] };

interface Case { readonly name: string; readonly recipe: string; readonly base: RulesSettings; readonly inputs: GalleryInputs }
const cases: readonly Case[] = [
  ...RECIPES.map((r) => ({ name: r.id, recipe: r.id, base: BASE, inputs: INPUTS })),
  { name: 'now-playing, slug taken', recipe: 'now-playing', base: TAKEN, inputs: INPUTS },
  { name: 'now-playing, Home Assistant player', recipe: 'now-playing', base: BASE, inputs: { ...INPUTS, player: KITCHEN_SPEAKER } },
  { name: 'team-live, second team', recipe: 'team-live', base: BASE, inputs: { ...INPUTS, team: { league: 'nhl', id: '3', name: 'New York Rangers' } } },
];

const generated = () => {
  const out = cases.map(({ name, recipe, base, inputs }) => {
    const built = RECIPES.find((r) => r.id === recipe)?.build(base, inputs);
    if (!built || 'blocked' in built) throw new Error(`${name}: ${built && 'blocked' in built ? built.blocked : 'unknown recipe'}`);
    return { name, recipe, base, inputs, settings: built.settings };
  });
  return {
    limits: { activities: MAX_ACTIVITIES, rules: MAX_RULES, sources: MAX_SOURCES },
    leagues: SPORTS_LEAGUES.map((l) => l.id),
    apple_tv_ids: APPLE_TV_IDS,
    cases: out,
  };
};
const text = () => JSON.stringify(generated(), null, 2) + '\n';

describe('gallery fixture', () => {
  it('matches what gallery.ts builds (regenerate with UPDATE_GALLERY_FIXTURE=1)', () => {
    if (process.env.UPDATE_GALLERY_FIXTURE === '1') fs.writeFileSync(FIXTURE, text());
    expect(fs.readFileSync(FIXTURE, 'utf8')).toBe(text());
  });
});
