<script>
  // Tokens: the router's records (state, expiry, last use), revoking, and a form that issues a new one. A new token is
  // shown once, here, and goes away when it is dismissed or the page is left: the router keeps only its record.
  import { onMount } from 'svelte';
  import Ban from '@lucide/svelte/icons/ban';
  import Check from '@lucide/svelte/icons/check';
  import Copy from '@lucide/svelte/icons/copy';
  import KeyRound from '@lucide/svelte/icons/key-round';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { when } from '../../lib/format.js';
  import { expiryText, parseDuration, splitList, tokenTone } from '../../lib/admin.js';

  let { identities = [] } = $props();

  const USES = {
    mcp: 'The router’s tools: what Claude and routerctl use for sandboxes, files and servers.',
    admin: 'The admin API only: it can change identities and issue more tokens, so keep it out of chats and logs.',
    events: 'The router’s event stream.',
    notice: 'Pushing notices to the router.',
  };

  let tokens = $state(null);
  let loading = $state(true);
  let filter = $state('active');
  let revoking = $state(''); // a token whose revocation waits for a second click
  let outcome = $state(null);

  let identity = $state('');
  let connection = $state('');
  let lifetime = $state('30d');
  let use = $state('mcp');
  let grants = $state('');
  let label = $state('');
  let formError = $state('');
  let issueResult = $state(null);
  let issued = $state(null); // { token, record, notes }: lives only in this component
  let copied = $state('');

  const rows = $derived(tokens?.ok && Array.isArray(tokens.data) ? tokens.data : []);
  const shown = $derived(rows.filter((t) => filter === 'all' || t.state === filter));
  const connectionNames = $derived(identities.find((i) => i.name === identity)?.connections?.map((c) => c.name) ?? []);

  async function load() {
    loading = true;
    tokens = await run('admin.tokens');
    loading = false;
  }
  onMount(load);

  async function revoke(id) {
    if (revoking !== id) {
      revoking = id;
      return;
    }
    revoking = '';
    outcome = await run('admin.revoke_token', { token_id: id });
    await load();
  }

  async function issue(event) {
    event.preventDefault();
    formError = '';
    issueResult = null;
    if (!identity.trim() || !connection.trim()) {
      formError = 'Choose an identity and name the connection the token is for.';
      return;
    }
    const args = { identity: identity.trim(), connection: connection.trim(), use, label: label.trim() };
    if (lifetime.trim()) {
      const seconds = parseDuration(lifetime);
      if (seconds === null) {
        formError = 'That lifetime is not one. Write 90 (seconds), 15m, 2h, 30d or 1h30m, or leave it empty for the router’s default.';
        return;
      }
      args.ttl_seconds = seconds;
    }
    const wanted = splitList(grants);
    if (wanted.length) args.grants = wanted;
    issueResult = await run('admin.issue_token', args);
    if (issueResult.ok) {
      issued = { token: issueResult.data.token, record: issueResult.data.record, notes: issueResult.notes };
      copied = '';
      label = '';
      await load();
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(issued.token);
      copied = 'Copied.';
    } catch {
      copied = 'Could not copy: select the text and copy it.';
    }
  }
  function dismiss() {
    issued = null;
    copied = '';
  }
</script>

<section class="card space-y-3" aria-labelledby="issue-title">
  <h2 id="issue-title" class="h2">Issue a token</h2>
  <p class="hint">A token is what a client signs in with. It belongs to one connection of one identity.</p>

  {#if issued}
    <div class="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 dark:border-amber-900 dark:bg-amber-950" role="status">
      <p class="font-medium">
        Token {issued.record.id} for {issued.record.identity}/{issued.record.connection}: copy it now, it is not shown again.
      </p>
      <div class="flex flex-wrap items-center gap-2">
        <input
          class="input mono min-w-0 flex-1"
          readonly
          aria-label="The new token"
          value={issued.token}
          onfocus={(e) => e.currentTarget.select()}
        />
        <button class="btn" type="button" onclick={copy}><Copy size={16} /> Copy</button>
        <button class="btn btn-primary" type="button" onclick={dismiss}><Check size={16} /> I have saved it</button>
      </div>
      {#if copied}<p class="hint" role="status">{copied}</p>{/if}
      {#each issued.notes as note, i (i)}<p class="hint break-words">{note}</p>{/each}
    </div>
  {/if}

  <form class="grid gap-3 sm:grid-cols-2" onsubmit={issue}>
    <div>
      <label class="label" for="issue-identity">Identity</label>
      <select id="issue-identity" class="input" bind:value={identity}>
        <option value="">choose…</option>
        {#each identities as i (i.name)}<option value={i.name}>{i.name}{i.disabled ? ' (disabled)' : ''}</option>{/each}
      </select>
    </div>
    <div>
      <label class="label" for="issue-connection">Connection</label>
      <input id="issue-connection" class="input" list="issue-connections" bind:value={connection} placeholder="claude" autocomplete="off" />
      <datalist id="issue-connections">
        {#each connectionNames as name (name)}<option value={name}></option>{/each}
      </datalist>
    </div>
    <div>
      <label class="label" for="issue-lifetime">Lifetime</label>
      <input id="issue-lifetime" class="input" bind:value={lifetime} placeholder="30d" autocomplete="off" />
      <p class="hint mt-1">90 (seconds), 15m, 2h, 30d, 1h30m. Empty: the router’s default.</p>
    </div>
    <div>
      <label class="label" for="issue-use">Use</label>
      <select id="issue-use" class="input" bind:value={use}>
        {#each Object.keys(USES) as u (u)}<option value={u}>{u}</option>{/each}
      </select>
      <p class="hint mt-1 break-words">{USES[use]}</p>
    </div>
    <div>
      <label class="label" for="issue-grants">Only these grants</label>
      <input id="issue-grants" class="input" bind:value={grants} placeholder="everything the identity may do" autocomplete="off" />
      <p class="hint mt-1">Patterns such as sandbox.*, separated by commas. Empty: no limit beyond the identity’s.</p>
    </div>
    <div>
      <label class="label" for="issue-label">Label</label>
      <input id="issue-label" class="input" bind:value={label} placeholder="laptop" autocomplete="off" />
    </div>
    <div class="sm:col-span-2 flex flex-wrap items-center gap-3">
      <button class="btn btn-primary" type="submit"><KeyRound size={16} /> Issue token</button>
      {#if formError}<p class="text-red-700 dark:text-red-300" role="alert">{formError}</p>{/if}
    </div>
  </form>
  <Result result={issueResult && !issueResult.ok ? issueResult : null} />
</section>

<section class="card space-y-3" aria-labelledby="tokens-title">
  <div class="flex flex-wrap items-center justify-between gap-3">
    <h2 id="tokens-title" class="h2">Tokens</h2>
    <div class="flex items-center gap-2">
      <label class="label mb-0" for="token-filter">Show</label>
      <select id="token-filter" class="input w-36" bind:value={filter}>
        <option value="active">active</option>
        <option value="expired">expired</option>
        <option value="revoked">revoked</option>
        <option value="all">all</option>
      </select>
      <button class="btn" onclick={load} disabled={loading}>
        <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
      </button>
    </div>
  </div>
  {#if loading && !tokens}
    <p class="hint">Loading…</p>
  {:else if shown.length}
    <ul class="list">
      {#each shown as t (t.id)}
        <li class="list-row">
          <div class="min-w-0 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium">{t.identity}/{t.connection}</span>
              <span class="badge {tokenTone(t.state)}">{t.state}</span>
              <span class="badge badge-neutral">{t.use}</span>
              {#if t.label}<span class="badge badge-neutral">{t.label}</span>{/if}
            </div>
            <p class="hint break-words">
              <span class="mono">{t.id}</span> ·
              {t.expires ? `${t.state === 'expired' ? 'expired' : 'expires'} ${expiryText(t.expires)} (${when(t.expires)})` : 'never expires'}
              · {t.last_used ? `last used ${when(t.last_used)}` : 'never used'}
            </p>
            {#if t.grants?.length}<p class="hint break-words">Only: {t.grants.join(', ')}</p>{/if}
          </div>
          {#if t.state === 'active'}
            <button class="btn btn-danger" onclick={() => revoke(t.id)}>
              <Ban size={16} />
              {revoking === t.id ? 'Really revoke?' : 'Revoke'}
            </button>
          {/if}
        </li>
      {/each}
    </ul>
  {:else if tokens?.ok}
    <p class="hint">{rows.length ? `No ${filter} tokens.` : 'The router has no tokens yet.'}</p>
  {/if}
  <Result result={tokens && !tokens.ok ? tokens : null} />
  <Result result={outcome ? { ...outcome, data: null } : null} />
</section>
