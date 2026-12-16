// Copies CHANGELOG.md (the single committed source) into the docs tree as a build artefact.
// Adds Starlight frontmatter and drops the leading "# Changelog" H1 so the page has one title.
import { mkdir, readFile, writeFile } from 'node:fs/promises';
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
