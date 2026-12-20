// Small helpers that turn the controllers' JSON into text. Nothing here knows about a particular page.

/** One value as it should read in a table cell or a key/value row. */
export function cell(value) {
  if (value === null || value === undefined || value === '') return '';
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  if (Array.isArray(value)) return value.map(cell).join(', ');
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** True for a non-empty list of plain objects: those lay out as a table. */
export function isRows(data) {
  return Array.isArray(data) && data.length > 0 && data.every((x) => x && typeof x === 'object' && !Array.isArray(x));
}

/** Every key used by any row, in the order first seen. */
export function columns(rows) {
  const seen = [];
  for (const row of rows) for (const key of Object.keys(row)) if (!seen.includes(key)) seen.push(key);
  return seen;
}

export const label = (key) => String(key).replaceAll('_', ' ');

/** Epoch seconds as a local date and time ('' when there is none). */
export function when(seconds) {
  return typeof seconds === 'number' && seconds > 0 ? new Date(seconds * 1000).toLocaleString() : '';
}

/** A length of time in seconds, in at most two units: 45 s, 12 min, 3 h 5 min, 2 d 4 h ('' when it is not a number). */
export function span(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '';
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 24) return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d} d ${h % 24} h` : `${d} d`;
}

/** Mebibytes as 512 MiB or 1.5 GiB ('' when it is not a number). */
export function mib(n) {
  if (typeof n !== 'number' || !Number.isFinite(n)) return '';
  return n >= 1024 ? `${+(n / 1024).toFixed(1)} GiB` : `${n} MiB`;
}

/** The text of a form field as a number, or undefined when it is empty. NaN when it is not a number (the caller says so). */
export function numberOrNone(text) {
  const t = String(text ?? '').trim();
  return t === '' ? undefined : Number(t);
}
