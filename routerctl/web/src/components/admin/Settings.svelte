<script>
  // Settings: the lifetimes the router lets an admin token change (tokens, and its own sign-in). Type a new value in any
  // row, then save: every change goes in one call, and either all of them apply or none does.
  import { onMount } from 'svelte';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import RotateCcw from '@lucide/svelte/icons/rotate-ccw';
  import Save from '@lucide/svelte/icons/save';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { settingChanges, settingRange } from '../../lib/admin.js';

  let settings = $state(null);
  let loading = $state(true);
  let drafts = $state({});
  let outcome = $state(null);

  const rows = $derived(settings?.ok && Array.isArray(settings.data) ? settings.data : []);
  const changes = $derived(settingChanges(rows, drafts));
  const pending = $derived(Object.keys(changes).length);

  const amount = (s, n) => (n == null ? 'the library’s own default' : `${n} ${s.unit}`);

  async function load() {
    loading = true;
    settings = await run('admin.settings');
    loading = false;
  }
  onMount(load);

  async function save(event) {
    event.preventDefault();
    if (!pending) return;
    outcome = await run('admin.set_settings', { changes });
    if (outcome.ok) {
      drafts = {};
      await load();
    }
  }
</script>

<section class="card space-y-3" aria-labelledby="settings-title">
  <div class="flex flex-wrap items-center justify-between gap-3">
    <div>
      <h2 id="settings-title" class="h2">Lifetimes</h2>
      <p class="hint mt-1">
        How long tokens and the router’s own sign-in last. Write a number in the unit shown, or a duration such as 90d or 6h
        (days must be whole). <span class="mono">default</span> goes back to the default.
      </p>
    </div>
    <button class="btn" onclick={load} disabled={loading}>
      <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
    </button>
  </div>

  {#if loading && !settings}
    <p class="hint">Loading…</p>
  {:else if rows.length}
    <form class="space-y-3" onsubmit={save}>
      <ul class="list">
        {#each rows as s (s.key)}
          <li class="list-row">
            <div class="min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="mono font-medium">{s.key}</span>
                <span class="badge {s.explicit ? 'badge-ok' : 'badge-neutral'}">{s.explicit ? 'set' : 'default'}</span>
                {#if s.restart}<span class="badge badge-warn">applies after a restart</span>{/if}
              </div>
              <p class="break-words">In effect: {amount(s, s.value)}</p>
              <p class="hint break-words">{s.about}</p>
              <p class="hint">Accepts {settingRange(s)}. Default: {amount(s, s.default)}.</p>
            </div>
            <div class="flex items-center gap-2 sm:w-64">
              <label class="sr-only" for="set-{s.key}">New value for {s.key}</label>
              <input id="set-{s.key}" class="input" bind:value={drafts[s.key]} placeholder="unchanged" autocomplete="off" />
              {#if s.explicit}
                <button
                  class="btn shrink-0"
                  type="button"
                  title="Put {s.key} back to its default"
                  aria-label="Reset {s.key} to its default"
                  onclick={() => (drafts[s.key] = 'default')}
                >
                  <RotateCcw size={16} />
                </button>
              {/if}
            </div>
          </li>
        {/each}
      </ul>
      <div class="flex flex-wrap items-center gap-3">
        <button class="btn btn-primary" type="submit" disabled={!pending}><Save size={16} /> Save {pending ? `${pending} change${pending === 1 ? '' : 's'}` : 'changes'}</button>
        {#if pending}
          <button class="btn" type="button" onclick={() => (drafts = {})}>Discard</button>
        {/if}
      </div>
    </form>
  {/if}
  <Result result={settings && !settings.ok ? settings : null} />
  <Result result={outcome ? { ...outcome, data: null } : null} />
</section>
