<script>
  // Servers and keys: the servers as servers.json configures them (and each one's manifest), the key clients and upstream
  // servers use to verify the router's tokens, and the ids of revoked tokens. Everything here is read only.
  import { onMount } from 'svelte';
  import Check from '@lucide/svelte/icons/check';
  import Copy from '@lucide/svelte/icons/copy';
  import Eye from '@lucide/svelte/icons/eye';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';

  let servers = $state(null);
  let key = $state(null);
  let revoked = $state(null);
  let manifest = $state(null); // { server, result } for the one shown
  let copied = $state('');

  const rows = $derived(servers?.ok && Array.isArray(servers.data) ? servers.data : []);
  const ids = $derived(revoked?.ok && Array.isArray(revoked.data) ? revoked.data : []);
  const manifestText = $derived(
    manifest?.result?.ok && manifest.result.data != null ? JSON.stringify(manifest.result.data, null, 2) : '',
  );

  onMount(async () => {
    servers = await run('admin.servers');
    key = await run('admin.public_key');
    revoked = await run('admin.revocations');
  });

  async function showManifest(server) {
    manifest = { server, result: null };
    manifest = { server, result: await run('admin.manifest', { server }) };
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

<section class="card space-y-3" aria-labelledby="servers-title">
  <h2 id="servers-title" class="h2">Servers</h2>
  <p class="hint">The servers the router fronts, as its configuration describes them. The Router page shows what one caller may reach.</p>
  {#if rows.length}
    <ul class="list">
      {#each rows as s (s.name)}
        <li class="list-row">
          <div class="min-w-0 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium">{s.name}</span>
              {#if s.transport}<span class="badge badge-neutral">{s.transport}</span>{/if}
              {#if s.disabled}<span class="badge badge-bad">disabled</span>{/if}
              {#if s.notices}<span class="badge badge-neutral">notices</span>{/if}
              {#if s.skills}<span class="badge badge-neutral">skills</span>{/if}
            </div>
            {#if s.description}<p class="hint break-words">{s.description}</p>{/if}
          </div>
          <button class="btn" onclick={() => showManifest(s.name)}><Eye size={16} /> Manifest</button>
        </li>
      {/each}
    </ul>
  {:else if servers?.ok}
    <p class="hint">No servers are configured.</p>
  {/if}
  <Result result={servers && !servers.ok ? servers : null} />
  {#if manifest}
    <div class="space-y-2" aria-live="polite">
      <p class="font-medium">Manifest of {manifest.server}</p>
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
