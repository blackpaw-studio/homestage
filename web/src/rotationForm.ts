// Settings › Rotation interval: mirrors director/settings.py (whole seconds, 15 to 3600, default 300).

export const DEFAULT_ROTATE_S = 300;
export const MIN_ROTATE_S = 15;
export const MAX_ROTATE_S = 3600;

/** The picker's presets, in seconds. A stored value outside these shows as a Custom entry and is kept. */
export const ROTATE_PRESETS_S: readonly number[] = [15, 30, 60, 120, 300, 600, 900, 1800, 3600];

/** "15 s", "1 min", "2 min": the short form for a whole-second duration. */
export const durationLabel = (seconds: number): string =>
  seconds < 60 || seconds % 60 !== 0 ? `${seconds} s` : `${seconds / 60} min`;

export interface IntervalOption {
  readonly value: number;
  readonly label: string;
}

/** The presets, plus a leading "Custom (N s)" entry when the stored value matches none. */
export const intervalOptions = (stored: number): readonly IntervalOption[] => {
  const presets = ROTATE_PRESETS_S.map((value) => ({ value, label: durationLabel(value) }));
  return ROTATE_PRESETS_S.includes(stored) ? presets : [{ value: stored, label: `Custom (${stored} s)` }, ...presets];
};

/** An error for a stored/typed interval, or null. */
export const validateInterval = (seconds: number): string | null =>
  Number.isInteger(seconds) && seconds >= MIN_ROTATE_S && seconds <= MAX_ROTATE_S
    ? null : `Between ${MIN_ROTATE_S} and ${MAX_ROTATE_S} seconds.`;

/** The picker's note while the server holds the interval up (seamless switching is off), else null. */
export const clampNote = (effectiveS: number, clamped: boolean): string | null =>
  clamped
    ? `Playing every ${durationLabel(effectiveS)}: without seamless switching each switch restarts the stream. The saved value is kept.`
    : null;
