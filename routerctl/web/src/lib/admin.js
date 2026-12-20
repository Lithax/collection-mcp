// What a person types into the Admin page's forms, turned into what the controllers take, and a few labels. Pure
// functions, so they are tested without a browser (tests/admin.test.mjs).

const UNITS = { s: 1, m: 60, h: 3600, d: 86400, w: 604800 };

/** Whole seconds from '90', '15m', '2h', '30d', '1w' or a mix such as '1h30m' (the words the command line takes). null when it is not one. */
export function parseDuration(text) {
  const raw = String(text ?? '').trim().toLowerCase();
  let total;
  if (/^\d+$/.test(raw)) total = Number(raw);
  else if (/^(?:\d+[smhdw])+$/.test(raw)) {
    total = 0;
    for (const [, n, unit] of raw.matchAll(/(\d+)([smhdw])/g)) total += Number(n) * UNITS[unit];
  } else return null;
  return Number.isSafeInteger(total) && total >= 1 ? total : null;
}

/** 5400 -> '1h30m', 2592000 -> '30d': at most two units, like the command line prints it. */
export function formatDuration(seconds) {
  let n = Math.trunc(Number(seconds));
  if (!Number.isFinite(n)) return '';
  if (n < 0) return `-${formatDuration(-n)}`;
  const out = [];
  for (const [unit, size] of [['d', 86400], ['h', 3600], ['m', 60], ['s', 1]]) {
    if (n >= size || (unit === 's' && out.length === 0)) {
      out.push(`${Math.floor(n / size)}${unit}`);
      n %= size;
    }
    if (out.length === 2) break;
  }
  return out.join('');
}

/** A list typed with commas, spaces or new lines, without empties or repeats. */
export function splitList(text) {
  const seen = [];
  for (const item of String(text ?? '').split(/[\s,]+/)) if (item && !seen.includes(item)) seen.push(item);
  return seen;
}

/** A list as the field shows it. */
export const listText = (items) => (Array.isArray(items) ? items.join(', ') : '');

/** Aliases typed one per line as SHORT=server.tool. `{ value }` is the object to send, `{ error }` says which line is wrong. */
export function parseAliases(text) {
  const value = {};
  for (const [i, line] of String(text ?? '').split('\n').entries()) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const at = trimmed.indexOf('=');
    const short = at > 0 ? trimmed.slice(0, at).trim() : '';
    const target = at > 0 ? trimmed.slice(at + 1).trim() : '';
    if (!short || !target) return { error: `Line ${i + 1} is not an alias: write SHORT=server.tool.` };
    value[short] = target;
  }
  return { value };
}

/** The aliases of a profile as the textarea shows them. */
export const aliasText = (alias) => Object.entries(alias ?? {}).map(([short, target]) => `${short}=${target}`).join('\n');

/** The on/off choice of a profile option: true -> 'on', false -> 'off', anything else (not set) -> ''. */
export const onOffOf = (value) => (value === true ? 'on' : value === false ? 'off' : '');

/** The value to send for that choice: undefined leaves the option as it is. */
export const onOffValue = (choice) => (choice === 'on' ? true : choice === 'off' ? false : undefined);

/** The badge colour for a token state. */
export const tokenTone = (state) => (state === 'active' ? 'badge-ok' : state === 'expired' ? 'badge-warn' : 'badge-bad');

/** How long a token has left, or how long ago it ended, from its expiry in epoch seconds (now is injectable for tests). */
export function expiryText(expires, now = Date.now() / 1000) {
  if (typeof expires !== 'number') return 'never expires';
  const left = Math.round(expires - now);
  return left >= 0 ? `in ${formatDuration(left)}` : `${formatDuration(-left)} ago`;
}

/** 'days, 1 to 3650' / 'seconds, 60 to 31622400': what a setting accepts. */
export function settingRange(setting) {
  const unit = setting.unit || 'a number';
  if (setting.minimum != null && setting.maximum != null) return `${unit}, ${setting.minimum} to ${setting.maximum}`;
  return unit;
}

/** What the form changes: the keys whose typed text is not empty and differs from what is set. `default` resets one. */
export function settingChanges(settings, drafts) {
  const changes = {};
  for (const s of settings) {
    const text = String(drafts[s.key] ?? '').trim();
    if (!text) continue;
    if (text.toLowerCase() === 'default') {
      if (s.explicit) changes[s.key] = 'default';
    } else if (!s.explicit || text !== String(s.value)) changes[s.key] = text;
  }
  return changes;
}
