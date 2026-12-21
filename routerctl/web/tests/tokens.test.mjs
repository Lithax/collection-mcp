import test from 'node:test';
import assert from 'node:assert/strict';
import { globMatches, inspectToken, layerAllows, splitGrant } from '../src/lib/tokens.js';

test('splitGrant and globMatches mirror router/rauth.py', () => {
  assert.deepEqual(splitGrant('-sandbox.delete_*'), { deny: true, server: 'sandbox', tool: 'delete_*' });
  assert.deepEqual(splitGrant('sandbox'), { deny: false, server: 'sandbox', tool: '*' });
  assert.equal(globMatches('delete_*', 'delete_file'), true);
  assert.equal(globMatches('delete_*', 'DELETE_file'), false);
  assert.equal(globMatches('o[13]', 'o3'), true);
  assert.equal(globMatches('o[!13]', 'o4'), true);
  assert.equal(globMatches('o[!13]', 'o1'), false);
});

test('layerAllows denies win and empty allows nothing', () => {
  assert.equal(layerAllows([], 'sandbox', 'read_file'), false);
  assert.equal(layerAllows(['sandbox.*', '-sandbox.delete_*'], 'sandbox', 'read_file'), true);
  assert.equal(layerAllows(['sandbox.*', '-sandbox.delete_*'], 'sandbox', 'delete_path'), false);
  assert.equal(layerAllows(['*'], 'github', 'push'), true);
});

test('inspectToken evaluates 3 layers across catalog for mcp tokens', () => {
  const identity = { name: 'owner', grants: ['*', '-github.delete_*'], disabled: false, known: true };
  const connection = { name: 'claude', grants: ['sandbox.*', 'github.*'], disabled: false };
  const token = { id: 'abc', identity: 'owner', connection: 'claude', use: 'mcp', state: 'active', grants: ['sandbox.*', '-sandbox.run_command'] };
  const catalog = [
    { name: 'sandbox', loaded: true, disabled: false, tools: [{ name: 'read_file' }, { name: 'run_command' }] },
    { name: 'github', loaded: true, disabled: false, tools: [{ name: 'list_issues' }, { name: 'delete_repo' }] },
    { name: 'notes', loaded: false, disabled: false, tools: [] },
  ];
  const r = inspectToken(token, connection, identity, catalog);
  assert.equal(r.effectiveActive, true);
  assert.equal(r.summary.allowedTools, 1);
  assert.equal(r.summary.totalTools, 4);
  assert.deepEqual(r.servers[0].allowedTools, ['read_file']);
  assert.deepEqual(r.servers[0].deniedTools, ['run_command']);
  assert.equal(r.servers[0].status, 'partial');
  assert.equal(r.servers[1].status, 'none');
  assert.equal(r.servers[2].status, 'unloaded_blocked');
  assert.match(r.note, /meta-tools/i);
});

test('inspectToken checks admin.read and admin.write for admin tokens and surfaces blockers', () => {
  const identity = { name: 'owner', grants: ['admin.read'], disabled: false, known: true };
  const connection = { name: 'ctl', grants: null, disabled: false };
  const token = { id: 'adm1', identity: 'owner', connection: 'ctl', use: 'admin', state: 'expired', grants: null };
  const r = inspectToken(token, connection, identity, []);
  assert.equal(r.effectiveActive, false);
  assert.ok(r.blockers.some((b) => /expired/i.test(b)));
  assert.deepEqual(r.admin, { read: true, write: false });
});

test('inspectToken flags disabled connection and empty connection grants', () => {
  const identity = { name: 'owner', grants: ['*'], disabled: false, known: true };
  const connection = { name: 'old', grants: [], disabled: true };
  const token = { id: 't1', identity: 'owner', connection: 'old', use: 'mcp', state: 'active', grants: null };
  const catalog = [{ name: 'sandbox', loaded: true, disabled: false, tools: [{ name: 'list' }] }];
  const r = inspectToken(token, connection, identity, catalog);
  assert.equal(r.effectiveActive, false);
  assert.ok(r.blockers.some((b) => /disabled/i.test(b)));
  assert.equal(r.summary.allowedTools, 0);
  assert.equal(r.layers[1].mode, 'empty');
});
