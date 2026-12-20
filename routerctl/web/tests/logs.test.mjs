import test from 'node:test';
import assert from 'node:assert/strict';
import { extractLogServers, levelBadgeClass, mergeLogEntries, shortTime } from '../src/lib/logs.js';

test('mergeLogEntries deduplicates by seq, orders ascending, and caps rows', () => {
  const a = [{ seq: 2, ts: 't2', message: 'two' }, { seq: 1, ts: 't1', message: 'one' }];
  const b = [{ seq: 2, ts: 't2', message: 'two' }, { seq: 3, ts: 't3', message: 'three' }];
  assert.deepEqual(mergeLogEntries(a, b).map((x) => x.seq), [1, 2, 3]);
  assert.deepEqual(mergeLogEntries(a, b, 2).map((x) => x.seq), [2, 3]);
});

test('extractLogServers combines known servers and call targets without router meta prefix', () => {
  const entries = [
    { target: 'sandbox.run_command' },
    { target: 'router.list_servers' },
    { target: 'github.list_issues' },
  ];
  assert.deepEqual(extractLogServers(entries, ['files']), ['files', 'github', 'sandbox']);
});

test('levelBadgeClass and shortTime format log entries cleanly', () => {
  assert.equal(levelBadgeClass('error'), 'badge-bad');
  assert.equal(levelBadgeClass('warn'), 'badge-warn');
  assert.equal(levelBadgeClass('info'), 'badge-neutral');
  assert.equal(shortTime('2026-12-20T13:45:09Z'), '13:45:09');
});
