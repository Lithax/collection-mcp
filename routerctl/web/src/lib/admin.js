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

/** The aliases of a profile as one line each, SHORT=server.tool (how the command line writes them). */
export const aliasText = (alias) => Object.entries(alias ?? {}).map(([short, target]) => `${short}=${target}`).join('\n');

/** The aliases of a profile as the rows of the editor. */
export const aliasRows = (alias) => Object.entries(alias ?? {}).map(([short, target]) => ({ short, target }));

/** Why a short name is not one the router takes (a name, and no dot: a dot would make it look like server.tool), or ''. */
export function shortNameProblem(text) {
  const problem = nameProblem(text);
  if (problem) return problem;
  return String(text).includes('.') ? 'A short name has no dot.' : '';
}

/** The rows of the alias editor as the object to send. Rows with nothing in them are skipped; `{ error }` names the first row that
 *  cannot be saved (rows are counted as the person sees them, from 1). */
export function aliasObject(rows) {
  const value = {};
  for (const [i, row] of (Array.isArray(rows) ? rows : []).entries()) {
    const short = String(row?.short ?? '').trim();
    const target = String(row?.target ?? '').trim();
    if (!short && !target) continue;
    const at = `Short name ${i + 1}`;
    const problem = short ? shortNameProblem(short) : 'write the short name.';
    if (problem) return { error: `${at}: ${problem.charAt(0).toLowerCase()}${problem.slice(1)}` };
    if (!target) return { error: `${at}: choose the tool “${short}” stands for.` };
    if (!target.includes('.') || target.includes('*') || /\s/.test(target) || target.startsWith('.') || target.endsWith('.')) {
      return { error: `${at}: the tool is one tool, written server.tool.` };
    }
    if (short in value) return { error: `${at}: “${short}” is already used above.` };
    value[short] = target;
  }
  return { value };
}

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

// -- grants and tools, for the pickers (the lists come from the router's catalog)

/** A grant that takes something away: `-server.tool`. */
export const isDeny = (grant) => String(grant).startsWith('-');

/** Why a typed grant is not one, in the router's own terms, or '' when it is: `[-]server[.tool]`, globs allowed. */
export function grantProblem(text) {
  const grant = String(text ?? '').trim();
  const body = grant.startsWith('-') ? grant.slice(1) : grant;
  const dot = body.indexOf('.');
  const server = dot < 0 ? body : body.slice(0, dot);
  const tool = dot < 0 ? '*' : body.slice(dot + 1);
  if (/\s/.test(grant) || !server || !tool) return 'Write server.tool, for example sandbox.* or -github.delete_*.';
  return '';
}

const ADMIN_GRANTS = [
  { value: 'admin.*', group: 'Admin API (--use admin)', hint: 'read & write identities, profiles, tokens, config, logs' },
  { value: 'admin.read', group: 'Admin API (--use admin)', hint: 'read-only admin API (status, logs, config)' },
  { value: 'admin.write', group: 'Admin API (--use admin)', hint: 'edit identities, tokens, settings, servers' },
];
const EVENTS_GRANTS = [
  { value: 'events.*', group: 'Events stream (--use events)', hint: 'all event stream actions' },
  { value: 'events.read', group: 'Events stream (--use events)', hint: 'subscribe to /events refresh stream' },
];
const NOTICE_GRANTS = [
  { value: 'notice.*', group: 'Notices (--use notice)', hint: 'all notice actions' },
  { value: 'notice.push', group: 'Notices (--use notice)', hint: 'push notices via POST /notice' },
];

/** What a grants field may suggest, scoped to a token `use` ('mcp', 'admin', 'events', 'notice') or 'all' (identities/connections).
 *  Router MCP tools (open, list_servers, describe, call, expose, hide, restart_server, read_skill) have no `router.*` grant:
 *  they are always available to `mcp` tokens and scoped by upstream server grants. */
export function grantOptions(catalog, { scope = 'all' } = {}) {
  const out = [];
  const mcpTools = () => {
    out.push({ value: '*', group: 'MCP tools (all servers)', hint: 'every upstream server and tool' });
    for (const s of Array.isArray(catalog) ? catalog : []) {
      out.push({ value: `${s.name}.*`, group: s.name, hint: `all tools of ${s.name}` });
      for (const t of s.tools ?? []) out.push({ value: `${s.name}.${t.name}`, group: s.name, hint: t.description || '' });
    }
  };
  if (scope === 'admin') {
    out.push(...ADMIN_GRANTS);
    return out;
  }
  if (scope === 'events') {
    out.push(...EVENTS_GRANTS);
    return out;
  }
  if (scope === 'notice') {
    out.push(...NOTICE_GRANTS);
    return out;
  }
  if (scope === 'mcp') {
    mcpTools();
    return out;
  }
  mcpTools();
  out.push(...ADMIN_GRANTS, ...EVENTS_GRANTS, ...NOTICE_GRANTS);
  return out;
}

/** Plain-language explanation shown under grant pickers so `admin.*` and router tools are never confused. */
export function grantScopeNote(scope = 'all') {
  if (scope === 'admin') {
    return 'admin.* applies only to the Admin REST API (/admin/*). It cannot call MCP tools.';
  }
  if (scope === 'events') {
    return 'events.read lets this token subscribe to the /events refresh stream only.';
  }
  if (scope === 'notice') {
    return 'notice.push lets this token push status notices via POST /notice only.';
  }
  if (scope === 'mcp') {
    return 'Router tools (open, list_servers, describe, call, expose, hide, restart_server, read_skill) need no router.* grant — they are always available to mcp tokens and filtered by these upstream server grants. admin.* has no effect on mcp tokens.';
  }
  return 'Router tools (open, list_servers, describe, call, etc.) are always available to mcp tokens and filtered by upstream server grants. admin.*, events.*, and notice.* apply only to tokens issued with that matching use.';
}

/** Warn when selected grants look meant for a different token `use` (e.g. admin.* on an mcp token). */
export function grantMismatches(grants, use) {
  const list = Array.isArray(grants) ? grants : [];
  const special = new Set(['admin', 'events', 'notice']);
  const bad = [];
  for (const g of list) {
    const body = String(g).startsWith('-') ? String(g).slice(1) : String(g);
    const prefix = body.split('.', 1)[0];
    if (use === 'mcp' && special.has(prefix)) bad.push(g);
    else if (special.has(use) && prefix !== use && prefix !== '*') bad.push(g);
  }
  return bad;
}

/** What an expose list may suggest: each server as `server.*` and each of its tools. A profile only lists tools, so no `*`, no
 *  admin/events/notice scopes and no Deny (a profile never takes anything away: that is what grants are for). */
export const exposeOptions = (catalog) =>
  grantOptions(catalog, { scope: 'mcp' }).filter((o) => o.group !== 'MCP tools (all servers)');

/** Every tool of the catalog as `server.tool`: the choices for what a short name stands for. */
export function toolTargets(catalog) {
  const out = [];
  for (const s of Array.isArray(catalog) ? catalog : []) {
    for (const t of s.tools ?? []) out.push({ value: `${s.name}.${t.name}`, label: `${s.name}.${t.name}`, hint: t.description || '' });
  }
  return out;
}

/** The servers of the catalog as the options of a choice. A server the router has not read yet says so. */
export function serverOptions(catalog) {
  return (Array.isArray(catalog) ? catalog : []).map((s) => ({
    value: s.name,
    label: s.name,
    hint: s.disabled ? 'disabled' : s.loaded ? `${s.tools?.length ?? 0} tools` : 'not read yet',
  }));
}

/** The tools of one server as the options of a choice (empty for an unknown server). */
export function toolOptions(catalog, server) {
  const s = (Array.isArray(catalog) ? catalog : []).find((x) => x.name === server);
  return (s?.tools ?? []).map((t) => ({ value: t.name, label: t.name, hint: t.description || '' }));
}

/** How many servers the catalog lists without their tools (the router reads those only when asked). */
export const unreadServers = (catalog) => (Array.isArray(catalog) ? catalog : []).filter((s) => !s.loaded && !s.disabled).length;

// -- the Identities tree

/** Presets for the lifetime of a token: what a person reads and the text parseDuration takes. */
export const LIFETIMES = [
  { value: '1d', label: '1 day' },
  { value: '7d', label: '7 days' },
  { value: '30d', label: '30 days' },
  { value: '90d', label: '90 days' },
  { value: '365d', label: '1 year' },
];

/** Where a connection comes from: settings an admin saved, a client that signed in, or only a token made for it. */
export const connectionKind = (c) => (c.stored ? 'settings saved' : c.last_seen ? 'signed in' : 'token only');

/** 'just now', '5m ago', '2h5m ago' from epoch seconds ('' when there is none). */
export function agoText(seconds, now = Date.now() / 1000) {
  if (typeof seconds !== 'number' || !(seconds > 0)) return '';
  const age = Math.max(0, Math.round(now - seconds));
  return age < 60 ? 'just now' : `${formatDuration(age)} ago`;
}

/** The tokens of a connection that still work, and the ones that do not (expired or revoked). */
export function splitTokens(connection) {
  const tokens = Array.isArray(connection?.tokens) ? connection.tokens : [];
  return { live: tokens.filter((t) => t.state === 'active'), dead: tokens.filter((t) => t.state !== 'active') };
}

/** One line of what an identity holds, for its row. */
export function identityLine(identity) {
  const n = identity.connections?.length ?? 0;
  const tokens = (identity.connections ?? []).reduce((sum, c) => sum + splitTokens(c).live.length, 0);
  return `${n} ${n === 1 ? 'connection' : 'connections'} · ${tokens} active ${tokens === 1 ? 'token' : 'tokens'}`;
}

/** Why a name is not one the router accepts for an identity, connection or profile, or '' when it is (the router's own rule). */
export function nameProblem(text) {
  const name = String(text ?? '').trim();
  if (!name) return 'Give it a name.';
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(name)) {
    return 'Use letters, digits, dots, dashes and underscores (at most 64), starting with a letter or digit.';
  }
  return '';
}

/** What a connection's own grants mean, for a sentence: null = no narrowing, [] = nothing allowed, a list = only those.
 *  `*` alone allows everything the identity may do (the router matches it against every server and tool): it is how a
 *  narrowing is taken away, since the router can replace a connection's grants but not delete them. */
export function narrowing(grants) {
  if (!Array.isArray(grants)) return { kind: 'none', text: '' };
  if (grants.length === 1 && grants[0] === '*') return { kind: 'none', text: '' };
  return grants.length ? { kind: 'only', text: grants.join(', ') } : { kind: 'nothing', text: '' };
}
