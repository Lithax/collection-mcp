<script>
  // Servers and keys: inspect live server health, diagnose issues, run actions (probe, restart, stop, enable/disable),
  // tail managed server logs, and edit servers.json directly via a structured dialog (never a raw JSON textarea).
  import { onMount } from 'svelte';
  import AlertTriangle from '@lucide/svelte/icons/alert-triangle';
  import Check from '@lucide/svelte/icons/check';
  import Copy from '@lucide/svelte/icons/copy';
  import Eye from '@lucide/svelte/icons/eye';
  import Pencil from '@lucide/svelte/icons/pencil';
  import Plus from '@lucide/svelte/icons/plus';
  import Power from '@lucide/svelte/icons/power';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import RotateCw from '@lucide/svelte/icons/rotate-cw';
  import ScrollText from '@lucide/svelte/icons/scroll-text';
  import Square from '@lucide/svelte/icons/square';
  import Stethoscope from '@lucide/svelte/icons/stethoscope';
  import Trash2 from '@lucide/svelte/icons/trash-2';
  import * as Collapsible from '$lib/components/ui/collapsible/index.js';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import ServerDialog from './ServerDialog.svelte';
  import ServerLogDialog from './ServerLogDialog.svelte';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { agoText } from '../../lib/admin.js';
  import { filterServers, serverCounts, serverState } from '../../lib/servers.js';

  let { catalog = [] } = $props();

  let servers = $state(null);
  let key = $state(null);
  let revoked = $state(null);
  let manifest = $state(null); // { server, result }
  let copied = $state('');
  let actionBusy = $state(''); // `${server}:${action}`
  let actionResult = $state(null);
  let statusFilter = $state('all');
  let query = $state('');

  let editDialog = $state({ open: false, serverName: '' });
  let logDialog = $state({ open: false, server: '' });
  let confirm = $state({ open: false, title: '', body: '', label: 'Delete', action: null, busy: false });

  const allRows = $derived(servers?.ok && Array.isArray(servers.data) ? servers.data : []);
  const counts = $derived(serverCounts(allRows));
  const rows = $derived(filterServers(allRows, { status: statusFilter, query }));
  const ids = $derived(revoked?.ok && Array.isArray(revoked.data) ? revoked.data : []);
  const manifestText = $derived(
    manifest?.result?.ok && manifest.result.data != null ? JSON.stringify(manifest.result.data, null, 2) : '',
  );

  const FILTERS = [
    { id: 'all', label: 'All' },
    { id: 'connected', label: 'Connected' },
    { id: 'error', label: 'Issues' },
    { id: 'idle', label: 'Idle' },
    { id: 'disabled', label: 'Disabled' },
  ];

  function stateBadge(s) {
    const st = serverState(s);
    if (st === 'disabled') return { label: 'disabled', cls: 'badge-warn' };
    if (st === 'error') return { label: 'issue', cls: 'badge-bad' };
    if (st === 'connected') return { label: 'connected', cls: 'badge-ok' };
    return { label: s.connected === false ? 'idle' : 'configured', cls: 'badge-neutral' };
  }

  async function loadServers() {
    servers = await run('admin.servers');
  }

  onMount(async () => {
    await Promise.all([
      loadServers(),
      run('admin.public_key').then((r) => (key = r)),
      run('admin.revocations').then((r) => (revoked = r)),
    ]);
  });

  async function doAction(server, action) {
    actionBusy = `${server}:${action}`;
    actionResult = null;
    const r = await run('admin.server_action', { server, action });
    actionBusy = '';
    actionResult = r;
    await loadServers();
  }

  async function showManifest(server) {
    manifest = { server, result: null };
    manifest = { server, result: await run('admin.manifest', { server }) };
  }

  function askRemove(s) {
    confirm = {
      open: true,
      title: `Delete ${s.name}?`,
      body: `Removes “${s.name}” from servers.json, drops its active sessions, and stops its managed process if running.`,
      label: 'Delete server',
      busy: false,
      action: async () => {
        const r = await run('admin.remove_server', { server: s.name });
        actionResult = r;
        await loadServers();
        return r;
      },
    };
  }

  async function confirmed() {
    if (!confirm.action) return;
    confirm.busy = true;
    await confirm.action();
    confirm.busy = false;
    confirm.open = false;
  }

  async function copyKey() {
    try {
      await navigator.clipboard.writeText(key.data);
      copied = 'Copied.';
    } catch {
      copied = 'Could not copy: select the text and copy it.';
    }
  }
</script>

<section class="card space-y-4" aria-labelledby="servers-title">
  <div class="flex flex-wrap items-start justify-between gap-3">
    <div>
      <h2 id="servers-title" class="h2">Servers</h2>
      <p class="hint mt-0.5">
        Manage <span class="mono">servers.json</span> directly, inspect live health and active sessions, and fix connection issues.
      </p>
    </div>
    <div class="flex flex-wrap gap-2">
      <button class="btn" type="button" onclick={loadServers}>
        <RefreshCw size={16} /> Refresh
      </button>
      <button class="btn btn-primary" type="button" onclick={() => (editDialog = { open: true, serverName: '' })}>
        <Plus size={16} /> Add server
      </button>
    </div>
  </div>

  {#if allRows.length}
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap gap-1.5" role="group" aria-label="Filter servers by state">
        {#each FILTERS as f (f.id)}
          <button
            type="button"
            class="btn h-8 px-2.5 text-xs {statusFilter === f.id ? 'btn-primary' : ''}"
            aria-pressed={statusFilter === f.id}
            onclick={() => (statusFilter = f.id)}
          >
            {f.label} <span class="tabular-nums opacity-75">{f.id === 'all' ? counts.total : counts[f.id]}</span>
          </button>
        {/each}
      </div>
      <div class="w-full sm:w-56">
        <input class="input h-8 text-xs" aria-label="Search servers" placeholder="Filter by name, URL, error…" bind:value={query} />
      </div>
    </div>
  {/if}

  {#if actionResult}
    {#if actionResult.ok && actionResult.kind === 'server_action' && !actionResult.data?.ok}
      <div class="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm" role="alert">
        <p class="font-medium text-destructive">{actionResult.data?.message || 'Action failed'}</p>
        {#if actionResult.data?.error}<p class="mono mt-1 break-words text-xs">{actionResult.data.error}</p>{/if}
      </div>
    {:else}
      <Result result={actionResult} />
    {/if}
  {/if}

  {#if rows.length}
    <ul class="space-y-3">
      {#each rows as s (s.name)}
        <li class="rounded-lg border p-3.5 space-y-3">
          <div class="min-w-0 space-y-1.5">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-semibold text-base">{s.name}</span>
              <span class="badge {stateBadge(s).cls}">{stateBadge(s).label}</span>
              {#if s.transport}<span class="badge badge-neutral">{s.transport}</span>{/if}
              {#if s.managed}<span class="badge badge-neutral">managed</span>{/if}
              {#if s.sessions_mode && s.sessions_mode !== 'stdio' && s.sessions_mode !== 'auto'}
                <span class="badge badge-neutral">sessions: {s.sessions_mode}</span>
              {/if}
              {#if s.notices}<span class="badge badge-neutral">notices</span>{/if}
              {#if s.skills}<span class="badge badge-neutral">skills</span>{/if}
            </div>

            {#if s.description}<p class="text-sm break-words">{s.description}</p>{/if}
            {#if s.endpoint}<p class="mono text-muted-foreground break-all">{s.endpoint}</p>{/if}

            <p class="hint">
              {#if s.catalog_loaded && s.tool_count != null}{s.tool_count} {s.tool_count === 1 ? 'tool' : 'tools'}{:else if !s.disabled}tools not read yet{/if}
              {#if s.session_count} · {s.session_count} active {s.session_count === 1 ? 'session' : 'sessions'}{/if}
              {#if s.last_latency_ms != null} · last {s.last_latency_ms}ms{/if}
              {#if s.last_ok_at} · ok {agoText(s.last_ok_at)}{/if}
              {#if s.managed_status} · {s.managed_status}{/if}
            </p>

            {#if s.allow_tools !== null || (s.deny_tools && s.deny_tools.length)}
              <p class="hint mono break-words">
                {#if s.allow_tools !== null}allow: {s.allow_tools.join(', ') || '(none)'}{/if}
                {#if s.allow_tools !== null && s.deny_tools?.length} · {/if}
                {#if s.deny_tools?.length}deny: {s.deny_tools.join(', ')}{/if}
              </p>
            {/if}
          </div>

          <div class="flex flex-wrap items-center justify-between gap-2 border-t pt-2.5">
            <div class="flex flex-wrap gap-1.5">
              {#if !s.disabled}
                <button
                  class="btn h-8 px-2.5 text-xs"
                  type="button"
                  disabled={actionBusy === `${s.name}:probe`}
                  onclick={() => doAction(s.name, 'probe')}
                >
                  <Stethoscope size={14} /> Probe
                </button>
              {/if}
              <button
                class="btn h-8 px-2.5 text-xs"
                type="button"
                disabled={actionBusy === `${s.name}:restart`}
                onclick={() => doAction(s.name, 'restart')}
              >
                <RotateCw size={14} /> Restart
              </button>
              {#if s.connected || (s.managed && s.managed_status?.startsWith('running'))}
                <button
                  class="btn h-8 px-2.5 text-xs"
                  type="button"
                  disabled={actionBusy === `${s.name}:stop`}
                  onclick={() => doAction(s.name, 'stop')}
                >
                  <Square size={14} /> Stop
                </button>
              {/if}
              <button
                class="btn h-8 px-2.5 text-xs"
                type="button"
                disabled={actionBusy === `${s.name}:${s.disabled ? 'enable' : 'disable'}`}
                onclick={() => doAction(s.name, s.disabled ? 'enable' : 'disable')}
              >
                <Power size={14} /> {s.disabled ? 'Enable' : 'Disable'}
              </button>
            </div>
            <div class="flex flex-wrap gap-1.5">
              <button
                class="btn h-8 px-2.5 text-xs"
                type="button"
                aria-label="Edit {s.name}"
                onclick={() => (editDialog = { open: true, serverName: s.name })}
              >
                <Pencil size={14} /> Edit
              </button>
              {#if s.managed}
                <button
                  class="btn h-8 px-2.5 text-xs"
                  type="button"
                  aria-label="Log of {s.name}"
                  onclick={() => (logDialog = { open: true, server: s.name })}
                >
                  <ScrollText size={14} /> Log
                </button>
              {/if}
              <button
                class="btn h-8 px-2.5 text-xs"
                type="button"
                aria-label="Manifest of {s.name}"
                onclick={() => showManifest(s.name)}
              >
                <Eye size={14} /> Manifest
              </button>
              <button
                class="btn btn-danger h-8 px-2.5 text-xs"
                type="button"
                aria-label="Delete {s.name}"
                onclick={() => askRemove(s)}
              >
                <Trash2 size={14} /> Delete
              </button>
            </div>
          </div>

          {#if s.last_error}
            <div class="rounded-md border border-destructive/40 bg-destructive/5 p-2.5 text-xs space-y-1" role="alert">
              <div class="flex flex-wrap items-center gap-1.5 font-medium text-destructive">
                <AlertTriangle size={14} />
                Last error{s.last_error_at ? ` (${agoText(s.last_error_at)})` : ''}
              </div>
              <p class="mono break-words text-foreground">{s.last_error}</p>
            </div>
          {/if}

          {#if s.sessions && s.sessions.length}
            <Collapsible.Root>
              <Collapsible.Trigger class="hint underline hover:text-foreground">
                Show {s.sessions.length} active {s.sessions.length === 1 ? 'session' : 'sessions'}
              </Collapsible.Trigger>
              <Collapsible.Content class="mt-2">
                <ul class="divide-y rounded-md border text-xs">
                  {#each s.sessions as sess, idx (idx)}
                    <li class="flex flex-wrap items-center justify-between gap-2 px-2.5 py-1.5">
                      <span class="mono">
                        {sess.identity || 'shared'}{sess.connection ? `/${sess.connection}` : ''}{sess.chat_scoped ? ' (per chat)' : ''}
                      </span>
                      <span class="hint tabular-nums">
                        idle {sess.idle_seconds ?? 0}s{sess.active ? ` · ${sess.active} running` : ''}
                      </span>
                    </li>
                  {/each}
                </ul>
              </Collapsible.Content>
            </Collapsible.Root>
          {/if}
        </li>
      {/each}
    </ul>
  {:else if servers?.ok && allRows.length}
    <p class="hint">No servers match that filter.</p>
  {:else if servers?.ok}
    <p class="hint">No servers are configured. Use “Add server” to create one.</p>
  {/if}

  <Result result={servers && !servers.ok ? servers : null} />

  {#if manifest}
    <div class="space-y-2 border-t pt-3" aria-live="polite">
      <div class="flex items-center justify-between gap-2">
        <p class="font-medium">Manifest of {manifest.server}</p>
        <button class="btn h-7 px-2 text-xs" type="button" onclick={() => (manifest = null)}>Close</button>
      </div>
      {#if manifest.result === null}
        <p class="hint">Loading…</p>
      {:else if !manifest.result.ok}
        <Result result={manifest.result} />
      {:else if manifestText}
        <pre class="max-h-[28rem] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{manifestText}</pre>
      {:else}
        <p class="hint">{manifest.result.message || 'This server has no manifest.'}</p>
      {/if}
    </div>
  {/if}
</section>

<section class="card space-y-3" aria-labelledby="key-title">
  <div class="flex flex-wrap items-center justify-between gap-3">
    <h2 id="key-title" class="h2">Public key</h2>
    {#if key?.ok && key.data}
      <button class="btn" onclick={copyKey}><Copy size={16} /> Copy</button>
    {/if}
  </div>
  <p class="hint">What an upstream server or an edge uses to verify the router’s tokens and identity assertions. It is public.</p>
  {#if key?.ok && key.data}
    <pre class="max-h-64 overflow-auto rounded-md bg-slate-100 p-3 break-all whitespace-pre-wrap dark:bg-slate-950">{key.data}</pre>
  {/if}
  {#if copied}<p class="hint" role="status"><Check size={12} class="inline" /> {copied}</p>{/if}
  <Result result={key && !key.ok ? key : null} />
</section>

<section class="card space-y-3" aria-labelledby="revoked-title">
  <h2 id="revoked-title" class="h2">Revoked tokens</h2>
  <p class="hint">The ids of tokens that were revoked. The Tokens section shows each token with its identity and state.</p>
  {#if ids.length}
    <ul class="list">
      {#each ids as id (id)}<li class="mono p-3 break-all">{id}</li>{/each}
    </ul>
  {:else if revoked?.ok}
    <p class="hint">No token has been revoked.</p>
  {/if}
  <Result result={revoked && !revoked.ok ? revoked : null} />
</section>

<ServerDialog bind:open={editDialog.open} serverName={editDialog.serverName} {catalog} onsaved={() => loadServers()} />
<ServerLogDialog bind:open={logDialog.open} server={logDialog.server} />
<ConfirmDialog bind:open={confirm.open} title={confirm.title} body={confirm.body} confirm={confirm.label} busy={confirm.busy} onconfirm={confirmed} />
