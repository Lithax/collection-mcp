import test from 'node:test';
import assert from 'node:assert/strict';
import {
  SECRET_MASK,
  configToDraft,
  defaultServerDraft,
  draftToConfig,
  filterServers,
  serverCounts,
  serverState,
  validateServerDraft,
} from '../src/lib/servers.js';

const SAMPLE = [
  { name: 'sandbox', transport: 'http', connected: true, disabled: false, endpoint: 'http://127.0.0.1:9001/mcp' },
  { name: 'broken', transport: 'http', connected: false, disabled: false, last_error: 'port refused' },
  { name: 'idle', transport: 'http', connected: false, disabled: false },
  { name: 'old', transport: 'stdio', connected: false, disabled: true },
];

test('server state and counts classify disabled, error, connected, idle', () => {
  assert.equal(serverState(SAMPLE[0]), 'connected');
  assert.equal(serverState(SAMPLE[1]), 'error');
  assert.equal(serverState(SAMPLE[2]), 'idle');
  assert.equal(serverState(SAMPLE[3]), 'disabled');
  assert.deepEqual(serverCounts(SAMPLE), { total: 4, connected: 1, error: 1, idle: 1, disabled: 1 });
});

test('filterServers filters by status and search text', () => {
  assert.deepEqual(filterServers(SAMPLE, { status: 'error' }).map((s) => s.name), ['broken']);
  assert.deepEqual(filterServers(SAMPLE, { query: 'refused' }).map((s) => s.name), ['broken']);
  assert.deepEqual(filterServers(SAMPLE, { status: 'all', query: '9001' }).map((s) => s.name), ['sandbox']);
});

test('configToDraft and draftToConfig round-trip HTTP, stdio, and managed configs', () => {
  const httpDraft = configToDraft(
    'sandbox',
    {
      url: 'http://127.0.0.1:9001/mcp',
      transport: 'sse',
      sessions: 'shared',
      headers: { Authorization: SECRET_MASK, 'X-App': 'demo' },
      allow_tools: ['read_*'],
      deny_tools: ['delete_*'],
      skills: { enable: true, pins: { guide: 'sha256:abc' } },
      notices: true,
    },
    { maskedHeaders: ['Authorization'] },
  );
  assert.equal(httpDraft.mode, 'http');
  assert.equal(httpDraft.headers[0].masked, true);
  assert.deepEqual(draftToConfig(httpDraft), {
    url: 'http://127.0.0.1:9001/mcp',
    transport: 'sse',
    sessions: 'shared',
    headers: { Authorization: SECRET_MASK, 'X-App': 'demo' },
    allow_tools: ['read_*'],
    deny_tools: ['delete_*'],
    skills: { enable: true, pins: { guide: 'sha256:abc' } },
    notices: true,
  });

  const managedDraft = configToDraft('local', {
    path: '/home/u/mcp/local',
    module: 'local.server',
    args: ['--port', '9100'],
    autostart: true,
    start_timeout: 45,
    inherit_env: ['API_KEY'],
  });
  assert.equal(managedDraft.mode, 'managed');
  assert.equal(managedDraft.entryKind, 'module');
  assert.deepEqual(draftToConfig(managedDraft), {
    path: '/home/u/mcp/local',
    module: 'local.server',
    args: ['--port', '9100'],
    autostart: true,
    start_timeout: 45,
    inherit_env: ['API_KEY'],
  });
});

test('validateServerDraft catches missing fields and bad patterns', () => {
  const d = defaultServerDraft();
  assert.match(validateServerDraft(d), /name/);
  d.name = 'my-server';
  assert.match(validateServerDraft(d), /URL/);
  d.url = 'ftp://example.com';
  assert.match(validateServerDraft(d), /http/);
  d.url = 'http://127.0.0.1:9000/mcp';
  assert.equal(validateServerDraft(d), '');

  d.mode = 'managed';
  d.path = '/home/u/srv';
  d.entry = 'server.py';
  d.startTimeout = '500';
  assert.match(validateServerDraft(d), /1 and 120/);
  d.startTimeout = '20';
  d.skillPins = [{ key: 's', value: 'md5:bad' }];
  assert.match(validateServerDraft(d), /sha256:/);
});
