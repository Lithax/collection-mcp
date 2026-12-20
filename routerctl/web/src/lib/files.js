// Helpers for the Files page. The sandbox server answers file calls in plain text, so the page reads that text here.
// The formats are the server's (sandbox/sbx/guest/fscore.py); tests/files.test.mjs pins them.

const HEADER = /^(.*\S) {2}\((\d+) entr(?:y|ies)\)$/;
const ROW = /^\[(DIR|FILE|LINK)\] +(.*)$/;
const WHEN = / {2}(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}Z)$/;
const SIZE = / {2}(\d+ B|\d+\.\d [KMG]B)$/;
const TRAILER = /\n\n\[truncated at ([^;\]]+); continue with start_line=(\d+)\]$/;

/**
 * A directory listing ("/workspace  (3 entries)" then "[DIR]  name/", "[FILE] name  1.2 KB  2026-12-20 10:00:00Z", ...)
 * as { path, count, entries: [{ kind: 'dir' | 'file' | 'link', name, size, modified }], notes }, or null when the text
 * is not a listing (the caller then shows it as it is). `notes` are the lines about truncation and hidden entries.
 */
export function parseListing(text) {
  const lines = String(text ?? '').split('\n');
  const head = HEADER.exec(lines[0]);
  if (!head) return null;
  const entries = [];
  const notes = [];
  for (const line of lines.slice(1)) {
    const row = ROW.exec(line);
    if (!row) {
      if (line.trim()) notes.push(line.trim());
      continue;
    }
    const kind = row[1] === 'DIR' ? 'dir' : row[1] === 'LINK' ? 'link' : 'file';
    let rest = row[2];
    let modified = '';
    let size = '';
    const when = WHEN.exec(rest);
    if (when) {
      modified = when[1];
      rest = rest.slice(0, when.index);
    }
    if (kind !== 'dir') {
      const sized = SIZE.exec(rest);
      if (sized) {
        size = sized[1];
        rest = rest.slice(0, sized.index);
      }
    }
    entries.push({ kind, name: kind === 'dir' ? rest.replace(/\/$/, '') : rest, size, modified });
  }
  return { path: head[1], count: Number(head[2]), entries, notes };
}

/**
 * A file the server cut short ends with "\n\n[truncated at <why>; continue with start_line=<n>]". Returns the text without
 * that line, the line to continue from (null when the file is whole) and why it was cut.
 */
export function splitTruncation(text) {
  const whole = String(text ?? '');
  const m = TRAILER.exec(whole);
  return m ? { text: whole.slice(0, m.index), next: Number(m[2]), reason: m[1] } : { text: whole, next: null, reason: '' };
}

/** `name` inside `dir`; a name that is already absolute stays as it is, and an empty `dir` leaves it relative. */
export function joinPath(dir, name) {
  if (name.startsWith('/') || !dir) return name;
  return `${dir.replace(/\/+$/, '')}/${name}`;
}

/** The folder above an absolute path ('/' stays '/'). */
export function parentPath(path) {
  const trimmed = path.replace(/\/+$/, '');
  const cut = trimmed.lastIndexOf('/');
  return cut <= 0 ? '/' : trimmed.slice(0, cut);
}

/** An absolute path as clickable segments: '/a/b' gives [{ name: 'a', path: '/a' }, { name: 'b', path: '/a/b' }]. */
export function crumbs(path) {
  const out = [];
  let walked = '';
  for (const name of path.split('/').filter(Boolean)) {
    walked += `/${name}`;
    out.push({ name, path: walked });
  }
  return out;
}

const GREP_LINE = /^(.+?):(\d+): ?(.*)$/;

/**
 * The text of a name search ("find") or a content search ("grep") as { hits, notes }. A name search answers with one absolute
 * path per line (a folder ends with "/"); a content search with "path:line: text". Lines in square brackets ("[stopped: ...]",
 * "[3 matches; scanned 9 files ...]", "[truncated at 100 results]") and "no matches" are not hits: the brackets are notes.
 */
export function parseHits(text, mode) {
  const hits = [];
  const notes = [];
  for (const raw of String(text ?? '').split('\n')) {
    const line = raw.trimEnd();
    if (!line || line === 'no matches') continue;
    if (line.startsWith('[')) {
      notes.push(line);
    } else if (mode === 'grep') {
      const m = GREP_LINE.exec(raw);
      if (m) hits.push({ path: m[1], line: Number(m[2]), text: m[3], dir: false });
      else notes.push(line);
    } else if (line.startsWith('/')) {
      const dir = line.endsWith('/');
      hits.push({ path: dir ? line.slice(0, -1) : line, dir });
    } else {
      notes.push(line);
    }
  }
  return { hits, notes };
}

/** The server's UTC time ("2026-12-20 10:00:00Z") as local time; anything else comes back as it was. */
export function localTime(text) {
  const t = new Date(String(text ?? '').replace(' ', 'T'));
  return Number.isNaN(t.getTime()) ? String(text ?? '') : t.toLocaleString();
}
