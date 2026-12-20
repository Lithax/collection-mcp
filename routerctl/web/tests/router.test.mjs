// Run with: npm test   (node --test tests/*.test.mjs)
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  argsUntouched,
  needsText,
  serverChoices,
  skeleton,
  skeletonText,
  skillChoices,
  skillNames,
  toolChoices,
} from '../src/lib/router.js';

test('a skills listing gives the names its lines start with', () => {
  assert.deepEqual(skillNames('router: how to use the router\nsandbox: disposable sandboxes\nsandbox-collab: handoff'), [
    'router',
    'sandbox',
    'sandbox-collab',
  ]);
  assert.deepEqual(skillNames('router\nsandbox\nrouter'), ['router', 'sandbox']);
  assert.deepEqual(skillNames('- github/review: upstream skill from github (hash-pinned)\n* notes, more'), ['github/review', 'notes']);
  assert.deepEqual(skillNames('(no skills)\n\n'), []);
  assert.deepEqual(skillNames(undefined), []);
});

test('the skills choice starts with the list of all of them', () => {
  assert.deepEqual(skillChoices(['router']), [
    { value: '', label: 'All skills (the list)' },
    { value: 'router', label: 'router' },
  ]);
  assert.deepEqual(skillChoices(undefined), [{ value: '', label: 'All skills (the list)' }]);
});

test('servers and tools become the options of a choice', () => {
  const rows = [
    { name: 'sandbox', connected: true },
    { name: 'github', disabled: true },
    { name: 'files', connected: false },
  ];
  assert.deepEqual(serverChoices(rows, 'Any server'), [
    { value: '', label: 'Any server' },
    { value: 'sandbox', label: 'sandbox', hint: 'connected', disabled: false },
    { value: 'github', label: 'github', hint: 'disabled', disabled: true },
    { value: 'files', label: 'files', hint: 'not connected', disabled: false },
  ]);
  assert.equal(serverChoices(rows)[0].value, 'sandbox'); // no "any" choice unless it is asked for
  assert.deepEqual(serverChoices(undefined), []);
  assert.deepEqual(
    toolChoices([
      { name: 'run_command', description: 'Run a command', advertised: true },
      { name: 'sandbox_list', description: '' },
    ]),
    [
      { value: 'run_command', label: 'run_command', hint: 'in your tool list \u00b7 Run a command' },
      { value: 'sandbox_list', label: 'sandbox_list', hint: '' },
    ],
  );
  assert.deepEqual(toolChoices(null), []);
});

test('the arguments start from what the tool requires', () => {
  const schema = {
    type: 'object',
    properties: {
      command: { type: 'string' },
      timeout: { type: 'integer' },
      all: { type: 'boolean' },
      paths: { type: 'array' },
      env: { type: 'object' },
      mode: { type: 'string', default: 'fast' },
      note: { type: 'string' },
    },
    required: ['command', 'timeout', 'all', 'paths', 'env', 'mode', 'other'],
  };
  assert.deepEqual(skeleton(schema), { command: '', timeout: 0, all: false, paths: [], env: {}, mode: 'fast', other: '' });
  assert.deepEqual(skeleton({ type: 'object' }), {});
  assert.deepEqual(skeleton(undefined), {});
  assert.equal(skeletonText({ required: ['name'], properties: { name: { type: 'string' } } }), '{\n  "name": ""\n}');
  assert.equal(skeletonText(undefined), '{}');
});

test('arguments the person changed are not replaced by the next tool\u2019s', () => {
  const filled = '{\n  "name": ""\n}';
  assert.equal(argsUntouched(filled, filled), true);
  assert.equal(argsUntouched('  ' + filled + '\n', filled), true);
  assert.equal(argsUntouched('{}', filled), true);
  assert.equal(argsUntouched('', filled), true);
  assert.equal(argsUntouched('{"name": "work"}', filled), false);
  assert.equal(argsUntouched('{"name": "work"}', ''), false);
});

test('a tool says what it needs', () => {
  assert.equal(needsText({ required: ['name', 'image'] }), 'Needs name, image.');
  assert.equal(needsText({ required: [] }), 'Takes no required arguments.');
  assert.equal(needsText(undefined), 'Takes no required arguments.');
});
