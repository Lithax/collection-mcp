<script>
  // Defaults that belong to the chat handle on the Connection page: the sandbox commands and files use when a page does not
  // name one, and whether the sandbox server trims its answers. Without a handle the router refuses to store anything.
  import { onMount } from 'svelte';
  import Save from '@lucide/svelte/icons/save';
  import Eye from '@lucide/svelte/icons/eye';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';

  let { names = [] } = $props();

  let handle = $state(undefined); // undefined while unknown, '' when there is none
  let sandbox = $state('');
  let lean = $state(false);
  let shown = $state(null);
  let outcome = $state(null);

  onMount(async () => {
    const status = await run('router.status');
    handle = status.data?.handle || '';
  });

  async function show() {
    shown = await run('sandboxes.show_defaults');
  }
  async function save(event) {
    event.preventDefault();
    outcome = await run('sandboxes.set_defaults', { sandbox: sandbox || null, lean });
    if (outcome.ok) await show();
  }
</script>

<section class="card space-y-3" aria-labelledby="defaults-title">
  <h2 id="defaults-title" class="h2">This chat's defaults</h2>
  {#if handle === undefined}
    <p class="hint">Loading…</p>
  {:else if !handle}
    <p>
      No chat handle is open, and defaults belong to one.
      <a class="text-indigo-700 underline dark:text-indigo-300" href="#connection">Open one on the Connection page</a>
      first.
    </p>
  {:else}
    <p class="hint">Handle <span class="mono">{handle}</span>. These apply to this page and to anything else using the handle.</p>
    <form class="grid gap-3 sm:grid-cols-[1fr_auto_auto] sm:items-end" onsubmit={save}>
      <div>
        <label class="label" for="default-sandbox">Default sandbox</label>
        <select id="default-sandbox" class="input" bind:value={sandbox}>
          <option value="">leave as it is</option>
          {#each names as n (n)}<option value={n}>{n}</option>{/each}
        </select>
      </div>
      <label class="flex h-9 items-center gap-2">
        <input type="checkbox" bind:checked={lean} />
        Shorter command output
      </label>
      <button class="btn btn-primary" type="submit" disabled={!sandbox && !lean}><Save size={16} /> Set</button>
    </form>
    <Result result={outcome && !outcome.ok ? outcome : null} />
    <div class="flex flex-wrap items-center gap-3">
      <button class="btn" onclick={show}><Eye size={16} /> Show what is set</button>
    </div>
    {#if shown?.ok}
      <pre class="max-h-[28rem] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{shown.message}</pre>
    {:else}
      <Result result={shown} />
    {/if}
  {/if}
</section>
