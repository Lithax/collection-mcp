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
