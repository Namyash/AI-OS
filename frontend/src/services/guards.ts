/** Narrowing helpers for hand-written type guards on external data (the backend is an untrusted boundary). */

/** Longest text of a reply that is taken where nothing else is said: a name, a title, a sentence. */
const MAX_TEXT_LENGTH = 2_000;

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function isText(value: unknown, maxLength = MAX_TEXT_LENGTH): value is string {
  return typeof value === 'string' && value.length <= maxLength;
}

/** A whole number from 0 up: how many there are, or a moment in milliseconds since 1970. */
export function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0;
}
