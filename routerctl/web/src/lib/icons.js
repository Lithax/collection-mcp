// Icon descriptors, validation, pluggable pattern matcher, and connection grouping.
// Pure module (no DOM or Svelte imports), tested in tests/icons.test.mjs.

export const ICON_DATA_URL_MAX = 65536;
const PRESET_RE = /^preset:([a-z0-9][a-z0-9_-]{0,31})$/;
const DATA_URL_RE = /^data:image\/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/;

export const PROVIDER_PRESETS = [
  { id: 'anthropic', label: 'Anthropic', hint: 'Anthropic organization', group: 'Anthropic' },
  { id: 'claude', label: 'Claude', hint: 'Claude, Sonnet, Opus, Haiku', group: 'Anthropic' },
  { id: 'openai', label: 'OpenAI', hint: 'ChatGPT, GPT, Codex, o1/o3/o4', group: 'OpenAI' },
  { id: 'google', label: 'Google', hint: 'Google, Vertex', group: 'Google' },
  { id: 'gemini', label: 'Gemini', hint: 'Gemini, AI Studio', group: 'Google' },
  { id: 'zai', label: 'Z.AI', hint: 'Zhipu, GLM', group: 'Z.AI' },
  { id: 'qwen', label: 'Qwen', hint: 'Tongyi, QwQ', group: 'Qwen' },
  { id: 'deepseek', label: 'DeepSeek', hint: 'DeepSeek R1 / V3', group: 'DeepSeek' },
];

export const GENERAL_PRESETS = [
  { id: 'user', label: 'User' },
  { id: 'crown', label: 'Owner' },
  { id: 'bot', label: 'Bot' },
  { id: 'terminal', label: 'Terminal' },
  { id: 'shield', label: 'Shield' },
  { id: 'code', label: 'Code' },
  { id: 'wrench', label: 'Tools' },
  { id: 'globe', label: 'Web' },
  { id: 'sparkles', label: 'Sparkles' },
  { id: 'key', label: 'Key' },
  { id: 'laptop', label: 'Laptop' },
  { id: 'server', label: 'Server' },
  { id: 'layers', label: 'Layers' },
  { id: 'folder', label: 'Folder' },
  { id: 'zap', label: 'Fast' },
  { id: 'cpu', label: 'Compute' },
];

export const ALL_PRESETS = [...PROVIDER_PRESETS, ...GENERAL_PRESETS];
export const PRESET_IDS = new Set(ALL_PRESETS.map((p) => p.id));
export const PROVIDER_GROUPS = [...new Set(PROVIDER_PRESETS.map((p) => p.group))];

/** Default pattern rules. More specific provider rules come before generic client/role rules. */
export const DEFAULT_PATTERN_RULES = Object.freeze([
  // Providers (match connections, groups, and profiles containing provider names)
  {
    id: 'provider-claude',
    kinds: ['connection', 'profile'],
    test: /(?:^|[^a-z0-9])(claude|sonnet|opus|haiku)(?:$|[^a-z0-9])/i,
    icon: 'preset:claude',
    group: 'Anthropic',
    label: 'Claude',
  },
  {
    id: 'provider-anthropic',
    kinds: ['connection', 'group', 'profile'],
    test: /(?:^|[^a-z0-9])(anthropic)(?:$|[^a-z0-9])/i,
    icon: 'preset:anthropic',
    group: 'Anthropic',
    label: 'Anthropic',
  },
  {
    id: 'provider-openai',
    kinds: ['connection', 'group', 'profile'],
    test: /(?:^|[^a-z0-9])(openai|chatgpt|gpt(?:[-_.0-9a-z]*)?|codex|o[134](?:-[a-z]+)?)(?:$|[^a-z0-9])/i,
    icon: 'preset:openai',
    group: 'OpenAI',
    label: 'OpenAI',
  },
  {
    id: 'provider-gemini',
    kinds: ['connection', 'profile'],
    test: /(?:^|[^a-z0-9])(gemini|aistudio|ai-studio|bard)(?:$|[^a-z0-9])/i,
    icon: 'preset:gemini',
    group: 'Google',
    label: 'Gemini',
  },
  {
    id: 'provider-google',
    kinds: ['connection', 'group', 'profile'],
    test: /(?:^|[^a-z0-9])(google|vertex)(?:$|[^a-z0-9])/i,
    icon: 'preset:google',
    group: 'Google',
    label: 'Google',
  },
  {
    id: 'provider-zai',
    kinds: ['connection', 'group', 'profile'],
    test: /(?:^|[^a-z0-9])(z\.ai|zai|zhipu|glm(?:[-_.0-9a-z]*)?)(?:$|[^a-z0-9])/i,
    icon: 'preset:zai',
    group: 'Z.AI',
    label: 'Z.AI',
  },
  {
    id: 'provider-qwen',
    kinds: ['connection', 'group', 'profile'],
    test: /(?:^|[^a-z0-9])(qwen(?:[-_.0-9a-z]*)?|tongyi|qwq)(?:$|[^a-z0-9])/i,
    icon: 'preset:qwen',
    group: 'Qwen',
    label: 'Qwen',
  },
  {
    id: 'provider-deepseek',
    kinds: ['connection', 'group', 'profile'],
    test: /(?:^|[^a-z0-9])(deepseek|deep-seek)(?:$|[^a-z0-9])/i,
    icon: 'preset:deepseek',
    group: 'DeepSeek',
    label: 'DeepSeek',
  },
  // Generic connection defaults
  {
    id: 'conn-admin',
    kinds: ['connection'],
    test: /(?:^|[^a-z0-9])(admin|routerctl-admin)(?:$|[^a-z0-9])/i,
    icon: 'preset:shield',
    label: 'Admin',
  },
  {
    id: 'conn-terminal',
    kinds: ['connection'],
    test: /(?:^|[^a-z0-9])(routerctl|cli|term|terminal|shell|bash|zsh|ssh)(?:$|[^a-z0-9])/i,
    icon: 'preset:terminal',
    label: 'CLI / Terminal',
  },
  {
    id: 'conn-device',
    kinds: ['connection'],
    test: /(?:^|[^a-z0-9])(laptop|desktop|mac|macbook|pc|workstation|phone|mobile)(?:$|[^a-z0-9])/i,
    icon: 'preset:laptop',
    label: 'Device',
  },
  {
    id: 'conn-bot',
    kinds: ['connection'],
    test: /(?:^|[^a-z0-9])(ci|cd|bot|script|worker|cron|agent|pipeline|github-actions|auto)(?:$|[^a-z0-9])/i,
    icon: 'preset:bot',
    label: 'Automation',
  },
  {
    id: 'conn-web',
    kinds: ['connection'],
    test: /(?:^|[^a-z0-9])(web|browser|oauth|http|dashboard)(?:$|[^a-z0-9])/i,
    icon: 'preset:globe',
    label: 'Web',
  },
  {
    id: 'conn-server',
    kinds: ['connection'],
    test: /(?:^|[^a-z0-9])(server|node|host|backend|daemon|bridge)(?:$|[^a-z0-9])/i,
    icon: 'preset:server',
    label: 'Server',
  },
  // Identity defaults
  {
    id: 'ident-owner',
    kinds: ['identity'],
    test: /(?:^|[^a-z0-9])(owner|root|superadmin|admin)(?:$|[^a-z0-9])/i,
    icon: 'preset:crown',
    label: 'Owner',
  },
  {
    id: 'ident-bot',
    kinds: ['identity'],
    test: /(?:^|[^a-z0-9])(ci|bot|service|svc|worker|agent|cron|deploy|build)(?:$|[^a-z0-9])/i,
    icon: 'preset:bot',
    label: 'Service',
  },
  // Profile defaults
  {
    id: 'prof-code',
    kinds: ['profile'],
    test: /(?:^|[^a-z0-9])(code|dev|build|eng|engineer|coding|work)(?:$|[^a-z0-9])/i,
    icon: 'preset:code',
    label: 'Development',
  },
  {
    id: 'prof-shield',
    kinds: ['profile'],
    test: /(?:^|[^a-z0-9])(admin|sec|security|ops|audit|restricted)(?:$|[^a-z0-9])/i,
    icon: 'preset:shield',
    label: 'Operations',
  },
  {
    id: 'prof-lean',
    kinds: ['profile'],
    test: /(?:^|[^a-z0-9])(lean|min|minimal|small|tiny|lite|fast)(?:$|[^a-z0-9])/i,
    icon: 'preset:zap',
    label: 'Minimal',
  },
  {
    id: 'prof-chat',
    kinds: ['profile'],
    test: /(?:^|[^a-z0-9])(chat|ask|assistant|general|default)(?:$|[^a-z0-9])/i,
    icon: 'preset:sparkles',
    label: 'Assistant',
  },
]);

const FALLBACK_ICONS = {
  identity: { icon: 'preset:user', label: 'Default user' },
  connection: { icon: 'preset:cpu', label: 'Default connection' },
  profile: { icon: 'preset:layers', label: 'Default profile' },
  group: { icon: 'preset:folder', label: 'Default group' },
};

let extraRules = [];

/** Register a custom pattern rule ahead of built-in defaults. Returns an unregister function. */
export function registerPatternRule(rule) {
  if (!rule || !(rule.test instanceof RegExp || typeof rule.test === 'function') || !rule.icon) {
    throw new Error('pattern rule needs a test (RegExp or function) and an icon');
  }
  const entry = { ...rule, kinds: Array.isArray(rule.kinds) && rule.kinds.length ? rule.kinds : ['*'] };
  extraRules = [entry, ...extraRules];
  return () => {
    extraRules = extraRules.filter((r) => r !== entry);
  };
}

export function resetPatternRules() {
  extraRules = [];
}

function ruleApplies(rule, kind, text) {
  if (!rule.kinds.includes('*') && !rule.kinds.includes(kind)) return false;
  return typeof rule.test === 'function' ? Boolean(rule.test(text, kind)) : rule.test.test(text);
}

/** Match a name against registered + default rules for a given kind. */
export function matchDefaultRule(kind, name, context = {}) {
  const haystack = [name, context.profile, context.group].filter(Boolean).join(' ').trim();
  if (haystack) {
    // Prefer matching the primary name first so e.g. a connection named 'chatgpt' with profile 'claude-work' stays OpenAI.
    const primary = String(name ?? '').trim();
    const rules = [...extraRules, ...DEFAULT_PATTERN_RULES];
    if (primary) {
      for (const rule of rules) {
        if (ruleApplies(rule, kind, primary)) return rule;
      }
    }
    if (haystack !== primary) {
      for (const rule of rules) {
        if (ruleApplies(rule, kind, haystack)) return rule;
      }
    }
  }
  return FALLBACK_ICONS[kind] ?? FALLBACK_ICONS.connection;
}

/** Parse a stored icon descriptor safely for rendering. */
export function parseIcon(value) {
  if (typeof value !== 'string' || !value.trim()) return { kind: 'auto', value: '' };
  const raw = value.trim();
  const presetMatch = PRESET_RE.exec(raw);
  if (presetMatch) return { kind: 'preset', value: raw, preset: presetMatch[1] };
  if (raw.startsWith('glyph:')) {
    const glyph = raw.slice(6).trim();
    if (glyph && !glyph.includes('<') && !glyph.includes('>')) {
      return { kind: 'glyph', value: `glyph:${glyph}`, glyph };
    }
  }
  if (DATA_URL_RE.test(raw) && raw.length <= ICON_DATA_URL_MAX) {
    return { kind: 'image', value: raw, src: raw };
  }
  return { kind: 'auto', value: '' };
}

export function validateIconDataUrl(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return 'Choose an image file.';
  if (raw.startsWith('data:image/svg')) return 'SVG images are not allowed; upload PNG, JPEG, WebP, or GIF.';
  if (!DATA_URL_RE.test(raw)) return 'Image must be a base64 PNG, JPEG, WebP, or GIF data URL.';
  if (raw.length > ICON_DATA_URL_MAX) return 'Image is too large after resizing (max 64 KB encoded).';
  return '';
}

export function validateGlyph(text) {
  const glyph = String(text ?? '').trim();
  if (!glyph) return 'Enter an emoji or 1–4 characters.';
  if (glyph.includes('<') || glyph.includes('>')) return 'Angle brackets are not allowed.';
  if (glyph.length > 8 || new TextEncoder().encode(glyph).length > 24) return 'Keep it to 1–4 characters or a single emoji.';
  return '';
}

/** Resolve the icon to render for an entity: explicit custom icon wins, otherwise auto-match by name. */
export function resolveIcon(explicitIcon, kind, name, context = {}) {
  const parsed = parseIcon(explicitIcon);
  if (parsed.kind !== 'auto') {
    const presetMeta = parsed.kind === 'preset' ? ALL_PRESETS.find((p) => p.id === parsed.preset) : null;
    return { spec: parsed, source: 'custom', matchedLabel: presetMeta?.label ?? 'Custom' };
  }
  const match = matchDefaultRule(kind, name, context);
  return { spec: parseIcon(match.icon), source: 'auto', matchedLabel: match.label ?? 'Default' };
}

/** Determine which group a connection belongs to. Explicit 'none' forces Ungrouped. */
export function resolveConnectionGroup(connection) {
  const raw = typeof connection?.group === 'string' ? connection.group.trim() : '';
  if (raw) {
    if (raw.toLowerCase() === 'none') {
      return { name: '', explicit: true, ungrouped: true };
    }
    return { name: raw, explicit: true, ungrouped: false };
  }
  const match = matchDefaultRule('connection', connection?.name ?? '', {});
  if (match?.group) {
    return { name: match.group, explicit: false, ungrouped: false };
  }
  return { name: '', explicit: false, ungrouped: true };
}

/** Count active tokens in a connection record. */
function countTokens(connection) {
  const tokens = Array.isArray(connection?.tokens) ? connection.tokens : [];
  let active = 0;
  for (const t of tokens) if (t?.state === 'active') active += 1;
  return { active, total: tokens.length };
}

function groupSortKey(name) {
  const idx = PROVIDER_GROUPS.indexOf(name);
  return idx >= 0 ? `0:${String(idx).padStart(2, '0')}` : `1:${name.toLowerCase()}`;
}

/** Group an identity's connections into ordered collapsible group sections. Ungrouped is always last. */
export function groupConnections(connections, savedGroups = {}) {
  const buckets = new Map();
  const ungrouped = [];

  for (const conn of Array.isArray(connections) ? connections : []) {
    const g = resolveConnectionGroup(conn);
    if (g.ungrouped) {
      ungrouped.push(conn);
    } else {
      if (!buckets.has(g.name)) buckets.set(g.name, []);
      buckets.get(g.name).push(conn);
    }
  }

  const out = [];
  for (const name of [...buckets.keys()].sort((a, b) => groupSortKey(a).localeCompare(groupSortKey(b)))) {
    const list = buckets.get(name);
    let activeTokens = 0;
    let totalTokens = 0;
    for (const c of list) {
      const counts = countTokens(c);
      activeTokens += counts.active;
      totalTokens += counts.total;
    }
    const saved = savedGroups?.[name];
    const resolved = resolveIcon(saved?.icon, 'group', name);
    out.push({
      key: `group:${name}`,
      name,
      ungrouped: false,
      icon: resolved.spec,
      explicitIcon: saved?.icon ?? '',
      iconSource: resolved.source,
      connections: list,
      activeTokens,
      totalTokens,
    });
  }

  if (ungrouped.length) {
    let activeTokens = 0;
    let totalTokens = 0;
    for (const c of ungrouped) {
      const counts = countTokens(c);
      activeTokens += counts.active;
      totalTokens += counts.total;
    }
    out.push({
      key: 'ungrouped',
      name: 'Other',
      ungrouped: true,
      icon: parseIcon('preset:folder'),
      explicitIcon: '',
      iconSource: 'auto',
      connections: ungrouped,
      activeTokens,
      totalTokens,
    });
  }

  return out;
}

/** All known group names for selectors: built-in providers + saved custom groups + existing connection groups. */
export function allGroupNames(tree = [], savedGroups = {}) {
  const seen = new Set(PROVIDER_GROUPS);
  for (const name of Object.keys(savedGroups ?? {})) {
    const trimmed = name.trim();
    if (trimmed && trimmed.toLowerCase() !== 'none') seen.add(trimmed);
  }
  for (const ident of Array.isArray(tree) ? tree : []) {
    for (const conn of ident?.connections ?? []) {
      const g = typeof conn?.group === 'string' ? conn.group.trim() : '';
      if (g && g.toLowerCase() !== 'none') seen.add(g);
    }
  }
  return [...seen].sort((a, b) => groupSortKey(a).localeCompare(groupSortKey(b)));
}
