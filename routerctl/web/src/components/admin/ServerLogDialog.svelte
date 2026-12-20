<script>
  // Tail a managed server's private stdout/stderr log file to diagnose startup crashes and runtime errors.
  import { untrack } from 'svelte';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';

  let { open = $bindable(false), server = '' } = $props();
  let loading = $state(false);
  let result = $state(null);

  const data = $derived(result?.ok ? result.data : null);
  const lines = $derived(Array.isArray(data?.lines) ? data.lines : []);

  async function load() {
    if (!server) return;
    loading = true;
    result = await run('admin.server_log', { server, lines: 250 });
    loading = false;
  }

  $effect(() => {
    if (!open || !server) return;
    untrack(() => load());
  });
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="sm:max-w-3xl">
    <Dialog.Header>
      <Dialog.Title>Log of {server}</Dialog.Title>
      <Dialog.Description>
        Recent output from the router’s private log file for this managed server.
      </Dialog.Description>
    </Dialog.Header>

    <div class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="hint">
          {#if data?.exists}
            Showing {lines.length} {lines.length === 1 ? 'line' : 'lines'}{data.truncated ? ' (tail of larger file)' : ''}
          {:else if data && !data.exists}
            No log file recorded yet.
          {/if}
        </span>
        <button class="btn h-8 text-xs" type="button" onclick={load} disabled={loading}>
          <RefreshCw size={14} class={loading ? 'animate-spin' : ''} /> Refresh
        </button>
      </div>

      {#if loading && !result}
        <p class="hint">Loading…</p>
      {:else if result && !result.ok}
        <Result result={result} />
      {:else if data?.error}
        <p class="text-destructive" role="alert">{data.error}</p>
      {:else if !data?.exists || !lines.length}
        <p class="hint rounded-md border p-4 text-center">No log output is available for {server} yet.</p>
      {:else}
        <pre class="max-h-[60vh] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{lines.join('\n')}</pre>
      {/if}
    </div>

    <Dialog.Footer>
      <button class="btn" type="button" onclick={() => (open = false)}>Close</button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
