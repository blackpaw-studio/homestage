// Settings › Rotation interval: mirrors director/settings.py (1 to 60 whole minutes, default 5).

export const DEFAULT_ROTATE_MIN = 5;
export const MAX_ROTATE_MIN = 60;

/** An error for the interval field, or null. A blank field arrives as NaN. */
export const validateInterval = (minutes: number): string | null =>
  Number.isInteger(minutes) && minutes >= 1 && minutes <= MAX_ROTATE_MIN ? null : `Between 1 and ${MAX_ROTATE_MIN} minutes.`;
