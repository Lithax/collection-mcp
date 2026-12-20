// Pure helpers behind the sandbox edit dialog on the Sandboxes page (kept apart from the component so node can test them).

/** The units a new lifetime can be given in, with their length in seconds. */
export const TTL_UNITS = [
  ['minutes', 60],
  ['hours', 3600],
  ['days', 86400],
];

const LIMITS = [
  ['cpus', 'CPUs', false],
  ['memory_mb', 'Memory', true],
  ['pids', 'Processes', true],
];

/** Whether the CPUs, memory and processes of a sandbox of this backend can change after it was created. */
export const limitsCanChange = (backend) => backend !== 'lxc';

/** What a change of CPUs, memory and processes does on this backend (and in this state), said before anything is sent. */
export function limitsNote(backend, status) {
  if (backend === 'lxc') {
    return 'lxc cannot change CPUs, memory or processes after a sandbox is created, only its lifetime. To change them, destroy the sandbox and create a new one.';
  }
  if (backend === 'qemu') return 'qemu takes new CPUs, memory and processes the next time the sandbox starts; a new lifetime counts at once.';
  if (backend === 'docker') {
    return status === 'running'
      ? 'docker applies new CPUs, memory and processes at once.'
      : 'This sandbox is stopped: docker keeps new CPUs, memory and processes and uses them the next time it starts.';
  }
  return 'The answer says whether each change was applied at once or saved for the next start.';
}

/** The start of the dialog's form for one sandbox: its own limits, and the lifetime left as it is. */
export function editForm(box) {
  const text = (value) => (value === null || value === undefined ? '' : String(value));
  return {
    cpus: text(box?.cpus),
    memory_mb: text(box?.memory_mb),
    pids: text(box?.pids),
    ttl: 'keep', // keep | none | set
    ttlAmount: '',
    ttlUnit: '3600', // seconds in the unit, as text: the Pick holds strings
  };
}

/**
 * What the dialog sends: { args } holding only what differs from the sandbox (so the server is not asked for a change that
 * is none), or { problem } in words when a field is wrong or nothing changed.
 */
export function editArgs(box, form) {
  const args = { name: box.name };
  if (limitsCanChange(box.backend)) {
    for (const [key, label, whole] of LIMITS) {
      const text = String(form[key] ?? '').trim();
      if (text === '') continue;
      const value = Number(text);
      if (!Number.isFinite(value) || value <= 0) return { problem: `${label} must be a number above zero.` };
      if (whole && !Number.isInteger(value)) return { problem: `${label} must be a whole number.` };
      if (value !== box[key]) args[key] = value;
    }
  }
  if (form.ttl === 'none') {
    if (box.expires_in_seconds !== null && box.expires_in_seconds !== undefined) args.ttl_seconds = 0;
  } else if (form.ttl === 'set') {
    const amount = Number(String(form.ttlAmount ?? '').trim());
    const seconds = Math.round(amount * Number(form.ttlUnit));
    if (!String(form.ttlAmount ?? '').trim() || !Number.isFinite(seconds) || seconds < 1) {
      return { problem: 'The new lifetime must be a number above zero.' };
    }
    args.ttl_seconds = seconds;
  }
  if (Object.keys(args).length === 1) return { problem: 'Nothing is changed yet.' };
  return { args };
}
