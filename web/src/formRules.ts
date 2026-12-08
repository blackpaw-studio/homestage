// Field rules shared by the source and rule forms. Each mirrors a server limit in director/rules.py.

export type FieldErrors = Readonly<Record<string, string>>;

export const MAX_NAME_LENGTH = 60;

export const nameError = (name: string): string | null => {
  const trimmed = name.trim();
  if (!trimmed) return 'Give it a name.';
  return trimmed.length > MAX_NAME_LENGTH ? `Keep the name to ${MAX_NAME_LENGTH} characters.` : null;
};

export const isWholeIn = (n: number, min: number, max: number): boolean =>
  Number.isInteger(n) && n >= min && n <= max;

/** The 422 entries under `<list>.<index>.`, keyed relative to that item. */
export function scopedErrors(fields: FieldErrors, list: string, index: number): FieldErrors {
  const prefix = `${list}.${index}`;
  return Object.fromEntries(
    Object.entries(fields)
      .filter(([path]) => path === prefix || path.startsWith(`${prefix}.`))
      .map(([path, message]) => [path === prefix ? 'form' : path.slice(prefix.length + 1), message]),
  );
}
