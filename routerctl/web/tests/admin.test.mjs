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
