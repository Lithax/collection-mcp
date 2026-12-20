// Run with: npm test   (node --test tests/*.test.mjs)
// The samples are written the way the sandbox server writes them (sandbox/sbx/guest/fscore.py, t_list_directory and
// _read_window), so a change there that this page cannot read shows up here.
import test from 'node:test';
import assert from 'node:assert/strict';
import { crumbs, joinPath, parentPath, parseListing, splitTruncation } from '../src/lib/files.js';

test('a plain listing: folders first, names without the trailing slash', () => {
  const got = parseListing('/workspace  (3 entries)\n[DIR]  empty/\n[DIR]  sub/\n[FILE] a.txt');
  assert.equal(got.path, '/workspace');
  assert.equal(got.count, 3);
  assert.deepEqual(got.entries, [
    { kind: 'dir', name: 'empty', size: '', modified: '' },
    { kind: 'dir', name: 'sub', size: '', modified: '' },
    { kind: 'file', name: 'a.txt', size: '', modified: '' },
  ]);
  assert.deepEqual(got.notes, []);
});

test('a detailed listing: size and modified time are split off the name', () => {
  const got = parseListing(
    '/workspace/sub  (4 entries)\n[DIR]  src/  2026-12-20 10:00:00Z\n[FILE] a b.txt  12 B  2026-12-20 10:00:01Z\n' +
      '[FILE] big.bin  1.5 MB  2026-01-02 03:04:05Z\n[LINK] latest  4 B  2026-12-20 10:00:02Z',
  );
  assert.deepEqual(got.entries, [
    { kind: 'dir', name: 'src', size: '', modified: '2026-12-20 10:00:00Z' },
    { kind: 'file', name: 'a b.txt', size: '12 B', modified: '2026-12-20 10:00:01Z' },
    { kind: 'file', name: 'big.bin', size: '1.5 MB', modified: '2026-01-02 03:04:05Z' },
    { kind: 'link', name: 'latest', size: '4 B', modified: '2026-12-20 10:00:02Z' },
  ]);
});

test('a file name with spaces and a dot-only look-alike stays whole', () => {
  const got = parseListing('/w  (2 entries)\n[FILE] my  notes (1).txt\n[FILE] .env');
  assert.deepEqual(got.entries.map((e) => e.name), ['my  notes (1).txt', '.env']);
});

test('lines about truncation and hidden entries become notes', () => {
  const got = parseListing('/w  (1 entries)\n[FILE] a\n[truncated at 1000 entries]\n[2 protected entries hidden]');
  assert.deepEqual(got.notes, ['[truncated at 1000 entries]', '[2 protected entries hidden]']);
  assert.equal(got.entries.length, 1);
});

test('an empty folder and a single entry', () => {
  assert.deepEqual(parseListing('/w/e  (0 entries)').entries, []);
  assert.equal(parseListing('/w  (1 entries)\n[FILE] a').count, 1);
});

test('text that is not a listing is not guessed at', () => {
  assert.equal(parseListing('not a directory'), null);
  assert.equal(parseListing(''), null);
  assert.equal(parseListing(undefined), null);
});

test('a cut-short file: the trailer is removed and says where to continue', () => {
  const got = splitTruncation('aaaa\nbbbb\n\n\n[truncated at 10-byte limit; continue with start_line=3]');
  assert.deepEqual(got, { text: 'aaaa\nbbbb\n', next: 3, reason: '10-byte limit' });
  const noNewline = splitTruncation('one two\n\n[truncated at line limit; continue with start_line=2]');
  assert.deepEqual(noNewline, { text: 'one two', next: 2, reason: 'line limit' });
});

test('a whole file is returned as it is, also when it mentions truncation', () => {
  assert.deepEqual(splitTruncation('abc\n'), { text: 'abc\n', next: null, reason: '' });
  const quoted = 'see [truncated at 5 bytes; continue with start_line=2] in the log\n';
  assert.equal(splitTruncation(quoted).next, null);
  assert.equal(splitTruncation('').text, '');
  assert.equal(splitTruncation(undefined).text, '');
});

test('paths', () => {
  assert.equal(joinPath('/workspace', 'a.txt'), '/workspace/a.txt');
  assert.equal(joinPath('/workspace/', 'a.txt'), '/workspace/a.txt');
  assert.equal(joinPath('/', 'a'), '/a');
  assert.equal(joinPath('/workspace', '/etc/x'), '/etc/x');
  assert.equal(joinPath('', 'a.txt'), 'a.txt');
  assert.equal(parentPath('/workspace/sub/deep'), '/workspace/sub');
  assert.equal(parentPath('/workspace'), '/');
  assert.equal(parentPath('/'), '/');
  assert.equal(parentPath('/workspace/'), '/');
  assert.deepEqual(crumbs('/a/b'), [{ name: 'a', path: '/a' }, { name: 'b', path: '/a/b' }]);
  assert.deepEqual(crumbs('/'), []);
});
