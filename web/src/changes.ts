// "N unsaved changes" for the editors: one per changed field. Objects are walked; lists and
// scalars are single fields.

const isRecord = (v: unknown): v is Readonly<Record<string, unknown>> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);

const leaves = (value: unknown, path: string, out: Map<string, string>): Map<string, string> => {
  if (!isRecord(value)) return out.set(path, JSON.stringify(value));
  Object.entries(value).forEach(([k, v]) => leaves(v, path ? `${path}.${k}` : k, out));
  return out;
};

const prefixes = (path: string): string[] =>
  path.split('.').map((_, i, parts) => parts.slice(0, i + 1).join('.'));

export function countChanges(before: unknown, after: unknown): number {
  const a = leaves(before, '', new Map());
  const b = leaves(after, '', new Map());
  const changed = [...new Set([...a.keys(), ...b.keys()])].filter((k) => a.get(k) !== b.get(k));
  // A field that went from null to an object (or back) changes several leaves; it is one field.
  const unit = (k: string) => prefixes(k).find((p) => a.has(p) || b.has(p)) ?? k;
  return new Set(changed.map(unit)).size;
}
