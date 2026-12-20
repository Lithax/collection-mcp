// Pure helpers for the live Logs view: merging incremental log pages, filtering, server detection, and formatting.

export const MAX_LOG_ROWS = 500;

export function mergeLogEntries(existing, incoming, maxRows = MAX_LOG_ROWS) {
  const seen = new Set();
  const merged = [];
  for (const item of [...(Array.isArray(existing) ? existing : []), ...(Array.isArray(incoming) ? incoming : [])]) {
    if (!item || typeof item !== 'object') continue;
    const key = item.seq != null && item.seq > 0 ? `seq:${item.seq}` : `${item.ts}|${item.source}|${item.message}`;
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(item);
  }
  merged.sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0));
  return merged.length > maxRows ? merged.slice(merged.length - maxRows) : merged;
}

export function extractLogServers(entries, knownServers = []) {
  const names = new Set((Array.isArray(knownServers) ? knownServers : []).map((s) => (typeof s === 'string' ? s : s?.name)).filter(Boolean));
  for (const item of Array.isArray(entries) ? entries : []) {
    const target = String(item?.target || '');
    if (target.includes('.')) {
      const prefix = target.split('.', 1)[0];
      if (prefix && prefix !== 'router') names.add(prefix);
    }
  }
  return [...names].sort();
}

export function levelBadgeClass(level) {
  if (level === 'error') return 'badge-bad';
  if (level === 'warn') return 'badge-warn';
  return 'badge-neutral';
}

export function shortTime(iso) {
  const s = String(iso || '');
  const t = s.indexOf('T');
  if (t >= 0) return s.slice(t + 1, t + 9);
  return s;
}
