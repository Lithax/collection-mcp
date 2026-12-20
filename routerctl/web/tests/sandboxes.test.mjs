// Run with: npm test   (node --test tests/*.test.mjs)
import test from 'node:test';
import assert from 'node:assert/strict';
import { editArgs, editForm, limitsCanChange, limitsNote } from '../src/lib/sandboxes.js';

const docker = { name: 'work', backend: 'docker', cpus: 1, memory_mb: 1024, pids: 512, expires_in_seconds: 3600 };

test('the form starts from the limits the sandbox has and leaves the lifetime alone', () => {
  assert.deepEqual(editForm(docker), { cpus: '1', memory_mb: '1024', pids: '512', ttl: 'keep', ttlAmount: '', ttlUnit: '3600' });
  assert.deepEqual(editForm({ name: 'x' }).cpus, '');
});

test('only what differs from the sandbox is sent', () => {
  const form = { ...editForm(docker), cpus: '2', memory_mb: '1024' };
  assert.deepEqual(editArgs(docker, form), { args: { name: 'work', cpus: 2 } });
});

test('an untouched form changes nothing', () => {
  assert.deepEqual(editArgs(docker, editForm(docker)), { problem: 'Nothing is changed yet.' });
});

test('a field that is not a positive number, or not whole where it must be, is named', () => {
  assert.match(editArgs(docker, { ...editForm(docker), cpus: 'lots' }).problem, /^CPUs must be a number above zero/);
  assert.match(editArgs(docker, { ...editForm(docker), memory_mb: '0' }).problem, /^Memory must be a number above zero/);
  assert.match(editArgs(docker, { ...editForm(docker), pids: '-4' }).problem, /^Processes must be a number above zero/);
  assert.match(editArgs(docker, { ...editForm(docker), pids: '10.5' }).problem, /^Processes must be a whole number/);
  assert.equal(editArgs(docker, { ...editForm(docker), cpus: '0.5' }).args.cpus, 0.5);
});

test('a new lifetime is counted from now in the unit chosen', () => {
  const set = (ttlAmount, ttlUnit) => editArgs(docker, { ...editForm(docker), ttl: 'set', ttlAmount, ttlUnit });
  assert.deepEqual(set('4', 3600), { args: { name: 'work', ttl_seconds: 14400 } });
  assert.deepEqual(set('1.5', 60), { args: { name: 'work', ttl_seconds: 90 } });
  assert.deepEqual(set('2', 86400).args.ttl_seconds, 172800);
  assert.match(set('', 3600).problem, /^The new lifetime must be a number above zero/);
  assert.match(set('0', 3600).problem, /^The new lifetime must be a number above zero/);
  assert.match(set('soon', 3600).problem, /^The new lifetime must be a number above zero/);
});

test('no time limit is sent as 0, and not at all for a sandbox that has none', () => {
  assert.deepEqual(editArgs(docker, { ...editForm(docker), ttl: 'none' }), { args: { name: 'work', ttl_seconds: 0 } });
  const unlimited = { ...docker, expires_in_seconds: null };
  assert.deepEqual(editArgs(unlimited, { ...editForm(unlimited), ttl: 'none' }), { problem: 'Nothing is changed yet.' });
});

test('lxc only takes a lifetime: its limit fields are ignored', () => {
  const lxc = { ...docker, backend: 'lxc' };
  assert.equal(limitsCanChange('lxc'), false);
  assert.equal(limitsCanChange('docker'), true);
  assert.deepEqual(editArgs(lxc, { ...editForm(lxc), cpus: '4' }), { problem: 'Nothing is changed yet.' });
  assert.deepEqual(editArgs(lxc, { ...editForm(lxc), cpus: '4', ttl: 'set', ttlAmount: '1', ttlUnit: 3600 }), {
    args: { name: 'work', ttl_seconds: 3600 },
  });
});

test('each backend is told what a change of limits does', () => {
  assert.match(limitsNote('docker', 'running'), /at once/);
  assert.match(limitsNote('docker', 'stopped'), /stopped.*next time it starts/);
  assert.match(limitsNote('docker'), /next time it starts/);
  assert.match(limitsNote('qemu'), /next time the sandbox starts/);
  assert.match(limitsNote('lxc'), /cannot change/);
  assert.ok(limitsNote('other'));
});
