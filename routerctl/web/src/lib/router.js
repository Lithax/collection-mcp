// What the Router page needs to turn the router's answers into choices, and a call's arguments into a starting point. Pure
// functions, so they are tested without a browser (tests/router.test.mjs).

/** The names a skills listing starts its lines with (`router: how to use the router`, `server/skill: ...`), without repeats.
 *  The listing is plain text, so this reads it loosely: a line that does not start with a name adds nothing. */
export function skillNames(text) {
  const out = [];
  for (const line of String(text ?? '').split('\n')) {
    const first = (line.trim().replace(/^[-*•]\s+/, '').split(/\s+/)[0] ?? '').replace(/[:,]$/, '');
    if (/^[A-Za-z0-9][A-Za-z0-9_./-]{0,63}$/.test(first) && !out.includes(first)) out.push(first);
  }
  return out;
}

/** The skills as the options of a choice; the first one (value '') lists them all. */
export const skillChoices = (names) => [
  { value: '', label: 'All skills (the list)' },
  ...(Array.isArray(names) ? names : []).map((n) => ({ value: n, label: n })),
];

/** The servers the router listed, as the options of a choice; `anyLabel` is the first one (value ''), when it is given. */
export function serverChoices(rows, anyLabel = '') {
  const out = anyLabel ? [{ value: '', label: anyLabel }] : [];
  for (const s of Array.isArray(rows) ? rows : []) {
    const hint = s.disabled ? 'disabled' : s.connected ? 'connected' : 'not connected';
    out.push({ value: s.name, label: s.name, hint, disabled: Boolean(s.disabled) });
  }
  return out;
}

/** The tools a server listed, as the options of a choice. A tool that is in the caller's tool list says so. */
export function toolChoices(rows) {
  return (Array.isArray(rows) ? rows : []).map((t) => ({
    value: t.name,
    label: t.name,
    hint: [t.advertised ? 'in your tool list' : '', t.description || ''].filter(Boolean).join(' · '),
  }));
}

/** A starting point for a tool's arguments: every required property with an empty value of its type (or its default). */
export function skeleton(inputSchema) {
  const out = {};
  const props = inputSchema?.properties ?? {};
  for (const key of inputSchema?.required ?? []) {
    const p = props[key] ?? {};
    if ('default' in p) out[key] = p.default;
    else if (p.type === 'integer' || p.type === 'number') out[key] = 0;
    else if (p.type === 'boolean') out[key] = false;
    else if (p.type === 'array') out[key] = [];
    else if (p.type === 'object') out[key] = {};
    else out[key] = '';
  }
  return out;
}

/** The skeleton as the arguments field shows it. */
export const skeletonText = (inputSchema) => JSON.stringify(skeleton(inputSchema), null, 2);

/** Is the arguments field still what the page put there (nothing typed over it)? An empty field counts as untouched too. */
export const argsUntouched = (text, filled) => {
  const now = String(text ?? '').trim();
  return now === '' || now === '{}' || now === String(filled ?? '').trim();
};

/** One line on what a tool needs, from its input schema: 'needs name, image' or 'takes no required arguments'. */
export function needsText(inputSchema) {
  const required = Array.isArray(inputSchema?.required) ? inputSchema.required : [];
  return required.length ? `Needs ${required.join(', ')}.` : 'Takes no required arguments.';
}
