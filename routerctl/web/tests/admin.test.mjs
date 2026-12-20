// Run with: npm test   (node --test tests/*.test.mjs)
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  aliasText,
  expiryText,
  formatDuration,
  listText,
  onOffOf,
  onOffValue,
  parseAliases,
  parseDuration,
  settingChanges,
  settingRange,
  splitList,
  tokenTone,
} from '../src/lib/admin.js';

test('a lifetime is read like the command line reads it', () => {
  assert.equal(parseDuration('90'), 90);
  assert.equal(parseDuration('15m'), 900);
  assert.equal(parseDuration('2h'), 7200);
  assert.equal(parseDuration('30d'), 2592000);
  assert.equal(parseDuration('1w'), 604800);
  assert.equal(parseDuration(' 1h30m '), 5400);
  assert.equal(parseDuration('1D'), 86400);
});

test('a lifetime that is not one is refused, and so is zero', () => {
  for (const bad of ['', 'soon', '-5', '1.5h', '30 days', 'd', '0', '0m', '10x', undefined, null]) {
    assert.equal(parseDuration(bad), null, JSON.stringify(bad));
  }
});

test('a lifetime is written with at most two units', () => {
  assert.equal(formatDuration(5400), '1h30m');
  assert.equal(formatDuration(90), '1m30s');
  assert.equal(formatDuration(2592000), '30d');
  assert.equal(formatDuration(0), '0s');
  assert.equal(formatDuration(90061), '1d1h');
  assert.equal(formatDuration(-60), '-1m');
  assert.equal(formatDuration('x'), '');
});

test('a token says when it ends or ended', () => {
  assert.equal(expiryText(1000 + 3600, 1000), 'in 1h');
  assert.equal(expiryText(1000 - 86400, 1000), '1d ago');
  assert.equal(expiryText(null), 'never expires');
  assert.equal(expiryText(undefined), 'never expires');
});

test('lists are split on commas, spaces and new lines, without empties or repeats', () => {
  assert.deepEqual(splitList('sandbox.*, files.read\nfiles.read  events.*,'), ['sandbox.*', 'files.read', 'events.*']);
  assert.deepEqual(splitList('   '), []);
  assert.deepEqual(splitList(undefined), []);
  assert.equal(listText(['a', 'b']), 'a, b');
  assert.equal(listText(undefined), '');
});

test('aliases are one SHORT=server.tool per line', () => {
  assert.deepEqual(parseAliases('run=sandbox.run_command\n\n  ls = sandbox.list_directory '), {
    value: { run: 'sandbox.run_command', ls: 'sandbox.list_directory' },
  });
  assert.deepEqual(parseAliases(''), { value: {} });
  assert.deepEqual(parseAliases('run=sandbox.run_command\noops'), { error: 'Line 2 is not an alias: write SHORT=server.tool.' });
  assert.match(parseAliases('=x').error, /Line 1/);
  assert.match(parseAliases('a=').error, /Line 1/);
  assert.equal(aliasText({ run: 'sandbox.run_command', ls: 'sandbox.list_directory' }), 'run=sandbox.run_command\nls=sandbox.list_directory');
  assert.equal(aliasText(undefined), '');
});

test('on and off options keep what is not set as it is', () => {
  assert.equal(onOffOf(true), 'on');
  assert.equal(onOffOf(false), 'off');
  assert.equal(onOffOf(null), '');
  assert.equal(onOffOf('maybe'), '');
  assert.equal(onOffValue('on'), true);
  assert.equal(onOffValue('off'), false);
  assert.equal(onOffValue(''), undefined);
});

test('token states have their own colour', () => {
  assert.equal(tokenTone('active'), 'badge-ok');
  assert.equal(tokenTone('expired'), 'badge-warn');
  assert.equal(tokenTone('revoked'), 'badge-bad');
});

const SETTINGS = [
  { key: 'max_ttl_days', value: 365, default: 365, explicit: false, unit: 'days', minimum: 1, maximum: 3650 },
  { key: 'default_ttl_days', value: 14, default: 30, explicit: true, unit: 'days', minimum: 1, maximum: 3650 },
  { key: 'oauth_access_ttl_seconds', value: null, default: null, explicit: false, unit: 'seconds', minimum: 60, maximum: 31622400 },
];

test('a setting says what it accepts', () => {
  assert.equal(settingRange(SETTINGS[0]), 'days, 1 to 3650');
  assert.equal(settingRange({ key: 'x' }), 'a number');
});

test('only what was typed and differs is sent; default resets only what is set', () => {
  assert.deepEqual(settingChanges(SETTINGS, {}), {});
  assert.deepEqual(settingChanges(SETTINGS, { max_ttl_days: '90d', default_ttl_days: '14' }), { max_ttl_days: '90d' });
  assert.deepEqual(settingChanges(SETTINGS, { default_ttl_days: 'DEFAULT', max_ttl_days: 'default' }), { default_ttl_days: 'default' });
  assert.deepEqual(settingChanges(SETTINGS, { oauth_access_ttl_seconds: ' 6h ' }), { oauth_access_ttl_seconds: '6h' });
});

// -- grants and tools, for the pickers, and the Identities tree
import {
  agoText,
  connectionKind,
  grantOptions,
  grantProblem,
  identityLine,
  isDeny,
  serverOptions,
  splitTokens,
  toolOptions,
  unreadServers,
} from '../src/lib/admin.js';

const CATALOG = [
  { name: 'sandbox', loaded: true, disabled: false, tools: [{ name: 'run_command', description: 'Run a shell command' }, { name: 'sandbox_list', description: '' }] },
  { name: 'github', loaded: false, disabled: false, tools: [] },
  { name: 'old', loaded: false, disabled: true, tools: [] },
];

test('a typed grant is checked the way the router checks it', () => {
  for (const ok of ['*', 'sandbox', 'sandbox.*', 'sandbox.run_command', '-github.delete_*', 'admin.*', '*.read*']) {
    assert.equal(grantProblem(ok), '', ok);
  }
  for (const bad of ['', '-', '.tool', 'sandbox.', '-.x', 'a b', 'sandbox. run']) {
    assert.notEqual(grantProblem(bad), '', JSON.stringify(bad));
  }
  assert.equal(isDeny('-sandbox.*'), true);
  assert.equal(isDeny('sandbox.*'), false);
});

test('the grants field suggests everything, then every server and tool of the catalog', () => {
  const values = grantOptions(CATALOG).map((o) => o.value);
  assert.deepEqual(values, ['*', 'admin.*', 'sandbox.*', 'sandbox.run_command', 'sandbox.sandbox_list', 'github.*', 'old.*']);
  assert.equal(grantOptions(CATALOG).find((o) => o.value === 'sandbox.run_command').group, 'sandbox');
  assert.deepEqual(grantOptions(null).map((o) => o.value), ['*', 'admin.*']);
});

test('servers and tools become the options of a choice', () => {
  assert.deepEqual(serverOptions(CATALOG).map((o) => [o.value, o.hint]), [
    ['sandbox', '2 tools'],
    ['github', 'not read yet'],
    ['old', 'disabled'],
  ]);
  assert.deepEqual(toolOptions(CATALOG, 'sandbox').map((o) => o.value), ['run_command', 'sandbox_list']);
  assert.deepEqual(toolOptions(CATALOG, 'nope'), []);
  assert.equal(unreadServers(CATALOG), 1); // github; a disabled server is not waiting to be read
  assert.equal(unreadServers(null), 0);
});

test('a connection says where it comes from and when it was last seen', () => {
  assert.equal(connectionKind({ stored: true }), 'settings saved');
  assert.equal(connectionKind({ stored: false, last_seen: 100 }), 'signed in');
  assert.equal(connectionKind({ stored: false }), 'token only');
  assert.equal(agoText(1000, 1030), 'just now');
  assert.equal(agoText(1000, 1000 + 5 * 60), '5m ago');
  assert.equal(agoText(1000, 1000 + 2 * 3600 + 5 * 60), '2h5m ago');
  assert.equal(agoText(null), '');
  assert.equal(agoText(0), '');
});

test('tokens split into the ones that work and the dead ones; an identity counts what it holds', () => {
  const claude = { name: 'claude', tokens: [{ id: 'a', state: 'active' }, { id: 'b', state: 'revoked' }, { id: 'c', state: 'expired' }] };
  const split = splitTokens(claude);
  assert.deepEqual(split.live.map((t) => t.id), ['a']);
  assert.deepEqual(split.dead.map((t) => t.id), ['b', 'c']);
  assert.deepEqual(splitTokens({}), { live: [], dead: [] });
  assert.equal(identityLine({ connections: [claude, { name: 'cli', tokens: [{ id: 'd', state: 'active' }] }] }), '2 connections · 2 active tokens');
  assert.equal(identityLine({ connections: [{ name: 'x' }] }), '1 connection · 0 active tokens');
  assert.equal(identityLine({}), '0 connections · 0 active tokens');
});

import { narrowing, nameProblem } from '../src/lib/admin.js';

test('names are checked the way the router checks them', () => {
  for (const ok of ['alice', 'a', 'claude-work', 'ops.2', 'A_b-c', 'x'.repeat(64)]) assert.equal(nameProblem(ok), '', ok);
  for (const bad of ['', '  ', '-alice', '.x', '_x', 'a b', 'a/b', 'x'.repeat(65), 'é']) assert.notEqual(nameProblem(bad), '', JSON.stringify(bad));
});

test('a connection\u2019s grants say no narrowing, nothing, or only some', () => {
  assert.deepEqual(narrowing(null), { kind: 'none', text: '' });
  assert.deepEqual(narrowing(undefined), { kind: 'none', text: '' });
  assert.deepEqual(narrowing([]), { kind: 'nothing', text: '' });
  assert.deepEqual(narrowing(['sandbox.*', '-sandbox.destroy']), { kind: 'only', text: 'sandbox.*, -sandbox.destroy' });
  // `*` alone allows all the identity may do, which is how a narrowing is removed; `*` with a deny is still a narrowing
  assert.deepEqual(narrowing(['*']), { kind: 'none', text: '' });
  assert.deepEqual(narrowing(['*', '-sandbox.destroy']), { kind: 'only', text: '*, -sandbox.destroy' });
});
