// Pure helpers for the Servers management view and the structured ServerDialog config editor.
// Zero raw JSON textareas: every servers.json field maps to a typed form field or row editor.

export const SECRET_MASK = '••••••';

export function serverState(s) {
  if (s?.disabled) return 'disabled';
  if (s?.last_error) return 'error';
  if (s?.connected) return 'connected';
  return 'idle';
}

export function serverCounts(servers) {
  const counts = { total: 0, connected: 0, idle: 0, error: 0, disabled: 0 };
  for (const s of Array.isArray(servers) ? servers : []) {
    counts.total += 1;
    counts[serverState(s)] += 1;
  }
  return counts;
}

export function filterServers(servers, { status = 'all', query = '' } = {}) {
  const q = String(query || '').trim().toLowerCase();
  return (Array.isArray(servers) ? servers : []).filter((s) => {
    const st = serverState(s);
    if (status && status !== 'all' && st !== status) return false;
    if (!q) return true;
    const hay = [s.name, s.description, s.transport, s.endpoint, s.last_error, s.managed_status]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return hay.includes(q);
  });
}

export function kvToRows(obj, maskedKeys = []) {
  const masked = new Set(Array.isArray(maskedKeys) ? maskedKeys : []);
  if (!obj || typeof obj !== 'object') return [];
  return Object.entries(obj).map(([key, value]) => ({
    key: String(key),
    value: String(value ?? ''),
    masked: masked.has(key) && String(value ?? '') === SECRET_MASK,
  }));
}

export function rowsToKv(rows) {
  const out = {};
  for (const row of Array.isArray(rows) ? rows : []) {
    const key = String(row?.key ?? '').trim();
    if (!key) continue;
    out[key] = String(row?.value ?? '');
  }
  return out;
}

export function defaultServerDraft() {
  return {
    name: '',
    mode: 'http', // 'http' | 'stdio' | 'managed'
    description: '',
    disabled: false,
    notices: false,
    identityAssertion: '', // '' (inherit) | 'on' | 'off'
    // http / managed-http
    url: '',
    transport: 'http', // 'http' | 'sse'
    sessions: 'auto', // 'auto' | 'per_client' | 'shared'
    manifestUrl: '',
    headers: [],
    // stdio
    command: '',
    cwd: '',
    // managed
    path: '',
    entryKind: 'entry', // 'entry' | 'module'
    entry: '',
    module: '',
    autostart: false,
    startTimeout: '30',
    inheritEnv: [],
    // shared stdio/managed
    args: [],
    env: [],
    // tool ceiling
    allowTools: [],
    denyTools: [],
    // skills
    skillsEnabled: false,
    skillPins: [],
  };
}

export function configToDraft(name, cfg = {}, { maskedHeaders = [], maskedEnv = [] } = {}) {
  const c = cfg && typeof cfg === 'object' ? cfg : {};
  const mode = c.path ? 'managed' : c.command ? 'stdio' : 'http';
  const sk = c.skills;
  const skillsEnabled = sk === true || (sk && typeof sk === 'object' && sk.enable !== false);
  const pins = sk && typeof sk === 'object' && sk.pins && typeof sk.pins === 'object'
    ? Object.entries(sk.pins).map(([key, value]) => ({ key, value: String(value ?? '') }))
    : [];
  return {
    name: String(name || ''),
    mode,
    description: String(c.description || ''),
    disabled: !!c.disabled,
    notices: !!c.notices,
    identityAssertion: c.identity_assertion === true ? 'on' : c.identity_assertion === false ? 'off' : '',
    url: String(c.url || ''),
    transport: c.transport === 'sse' ? 'sse' : 'http',
    sessions: ['per_client', 'shared'].includes(c.sessions) ? c.sessions : 'auto',
    manifestUrl: String(c.manifest_url || ''),
    headers: kvToRows(c.headers, maskedHeaders),
    command: String(c.command || ''),
    cwd: String(c.cwd || ''),
    path: String(c.path || ''),
    entryKind: c.module ? 'module' : 'entry',
    entry: String(c.entry || ''),
    module: String(c.module || ''),
    autostart: !!c.autostart,
    startTimeout: c.start_timeout != null ? String(c.start_timeout) : '30',
    inheritEnv: Array.isArray(c.inherit_env) ? c.inherit_env.map(String) : [],
    args: Array.isArray(c.args) ? c.args.map(String) : [],
    env: kvToRows(c.env, maskedEnv),
    allowTools: Array.isArray(c.allow_tools) ? c.allow_tools.map(String) : [],
    denyTools: Array.isArray(c.deny_tools) ? c.deny_tools.map(String) : [],
    skillsEnabled,
    skillPins: pins,
  };
}

export function validateServerDraft(draft, { isNew = true } = {}) {
  if (isNew) {
    const n = String(draft.name || '').trim();
    if (!n) return 'Give the server a name.';
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(n)) {
      return 'Use letters, digits, dots, dashes and underscores (at most 64), starting with a letter or digit.';
    }
  }
  if (draft.mode === 'http') {
    const url = String(draft.url || '').trim();
    if (!url) return 'Enter the server URL (http:// or https://).';
    if (!/^https?:\/\/\S+/i.test(url)) return 'URL must start with http:// or https://.';
  } else if (draft.mode === 'stdio') {
    if (!String(draft.command || '').trim()) return 'Enter the command to launch this stdio server.';
  } else if (draft.mode === 'managed') {
    if (!String(draft.path || '').trim()) return 'Enter the absolute project path on the router host.';
    if (draft.entryKind === 'module' && !String(draft.module || '').trim()) {
      return 'Enter the Python module name (for example pkg.server).';
    }
    if (draft.entryKind !== 'module' && !String(draft.entry || '').trim()) {
      return 'Enter the entry script inside the project directory (for example server.py).';
    }
    const url = String(draft.url || '').trim();
    if (url && !/^https?:\/\/\S+/i.test(url)) return 'Optional URL must start with http:// or https://.';
    const timeout = String(draft.startTimeout || '').trim();
    if (timeout) {
      const n = Number(timeout);
      if (!Number.isFinite(n) || n < 1 || n > 120) return 'Start timeout must be between 1 and 120 seconds.';
    }
  }
  if (draft.manifestUrl && !/^https?:\/\/\S+/i.test(String(draft.manifestUrl).trim())) {
    return 'Manifest URL must start with http:// or https://.';
  }
  for (const row of draft.skillPins || []) {
    const k = String(row.key || '').trim();
    const v = String(row.value || '').trim();
    if (k && v && !v.startsWith('sha256:')) return `Skill pin “${k}” must start with sha256:.`;
  }
  return '';
}

export function draftToConfig(draft) {
  const cfg = {};
  if (String(draft.description || '').trim()) cfg.description = String(draft.description).trim();
  if (draft.disabled) cfg.disabled = true;
  if (draft.notices) cfg.notices = true;
  if (draft.identityAssertion === 'on') cfg.identity_assertion = true;
  if (draft.identityAssertion === 'off') cfg.identity_assertion = false;

  if (draft.mode === 'http' || (draft.mode === 'managed' && String(draft.url || '').trim())) {
    cfg.url = String(draft.url).trim();
    if (draft.transport === 'sse') cfg.transport = 'sse';
    if (draft.sessions && draft.sessions !== 'auto') cfg.sessions = draft.sessions;
    if (String(draft.manifestUrl || '').trim()) cfg.manifest_url = String(draft.manifestUrl).trim();
    const headers = rowsToKv(draft.headers);
    if (Object.keys(headers).length) cfg.headers = headers;
  }

  if (draft.mode === 'stdio') {
    cfg.command = String(draft.command).trim();
    if (String(draft.cwd || '').trim()) cfg.cwd = String(draft.cwd).trim();
  }

  if (draft.mode === 'managed') {
    cfg.path = String(draft.path).trim();
    if (draft.entryKind === 'module') cfg.module = String(draft.module).trim();
    else cfg.entry = String(draft.entry).trim();
    if (draft.autostart) cfg.autostart = true;
    const t = String(draft.startTimeout || '').trim();
    if (t && t !== '30') cfg.start_timeout = Number(t);
    const inherit = (draft.inheritEnv || []).map((x) => String(x).trim()).filter(Boolean);
    if (inherit.length) cfg.inherit_env = inherit;
  }

  if (draft.mode === 'stdio' || draft.mode === 'managed') {
    const args = (draft.args || []).map((x) => String(x)).filter((x) => x.trim() !== '');
    if (args.length) cfg.args = args;
    const env = rowsToKv(draft.env);
    if (Object.keys(env).length) cfg.env = env;
  }

  const allow = (draft.allowTools || []).map((x) => String(x).trim()).filter(Boolean);
  if (allow.length) cfg.allow_tools = allow;
  const deny = (draft.denyTools || []).map((x) => String(x).trim()).filter(Boolean);
  if (deny.length) cfg.deny_tools = deny;

  const pins = {};
  for (const row of draft.skillPins || []) {
    const k = String(row.key || '').trim();
    const v = String(row.value || '').trim();
    if (k && v) pins[k] = v;
  }
  if (draft.skillsEnabled || Object.keys(pins).length) {
    cfg.skills = Object.keys(pins).length ? { enable: true, pins } : true;
  }
  return cfg;
}
