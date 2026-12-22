// Copies the root files the site publishes (each the single committed source) into the site as build
// artefacts. CHANGELOG.md gets Starlight frontmatter and loses its leading "# Changelog" H1 so the page
// has one title. INSTALL_AGENT.md is served as is, for a coding agent to fetch.
import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const source = resolve(here, '../../CHANGELOG.md');
const target = resolve(here, '../src/content/docs/project/changelog.md');

const body = (await readFile(source, 'utf8')).replace(/^\s*# Changelog[^\n]*\n/, '');
const page = `---\ntitle: Changelog\ndescription: Release notes for every HomeStage version.\nsidebar:\n  order: 90\n---\n${body}`;

await mkdir(dirname(target), { recursive: true });
await writeFile(target, page);
console.log(`synced ${source} -> ${target}`);

const runbook = resolve(here, '../../INSTALL_AGENT.md');
const published = resolve(here, '../public/INSTALL_AGENT.md');
await copyFile(runbook, published);
console.log(`synced ${runbook} -> ${published}`);
