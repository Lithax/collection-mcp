<script>
  // Copy a file or folder from one sandbox to another (or to or from the host, where the server allows it). The bytes move
  // between the two on the server and never through this page. "From" starts as the sandbox chosen above and follows it until
  // it is changed here; an empty side is the default sandbox.
  import { onMount } from 'svelte';
  import ArrowRightLeft from '@lucide/svelte/icons/arrow-right-left';
  import Result from '../Result.svelte';
  import { app, run } from '../../lib/state.svelte.js';

  const uid = $props.id();

  let names = $state([]);
  let from = $state(null); // null = follow the sandbox chosen on the page
  let to = $state('');
  let source = $state('');
  let destination = $state('');
  let overwrite = $state(false);
  let problem = $state('');
  let busy = $state(false);
  let outcome = $state(null);

  const fromName = $derived(from ?? app.sandbox);

  onMount(async () => {
    const result = await run('sandboxes.list');
    if (result.ok) names = result.data.map((b) => b.name);
  });

  async function submit(event) {
    event.preventDefault();
    problem = '';
    if (!source.trim() || !destination.trim()) {
      problem = 'Give the path to copy from and the path to copy to.';
      return;
    }
    const args = { source_path: source.trim(), destination_path: destination.trim(), overwrite };
    if (fromName) args.source_sandbox = fromName;
    if (to) args.destination_sandbox = to;
    busy = true;
    outcome = await run('files.transfer', args);
    busy = false;
  }
</script>

<form class="space-y-3" onsubmit={submit}>
  <div class="grid gap-3 sm:grid-cols-2">
    <div>
      <label class="label" for="{uid}-from">From sandbox</label>
      <select id="{uid}-from" class="input" value={fromName} onchange={(e) => (from = e.currentTarget.value)}>
        <option value="">default sandbox</option>
        {#each names as n (n)}<option value={n}>{n}</option>{/each}
        <option value="host">host (this machine, if the server allows it)</option>
      </select>
    </div>
    <div>
      <label class="label" for="{uid}-to">To sandbox</label>
      <select id="{uid}-to" class="input" bind:value={to}>
        <option value="">default sandbox</option>
        {#each names as n (n)}<option value={n}>{n}</option>{/each}
        <option value="host">host (this machine, if the server allows it)</option>
      </select>
    </div>
    <div>
      <label class="label" for="{uid}-src">Path to copy from</label>
      <input id="{uid}-src" class="input" autocomplete="off" spellcheck="false" placeholder="/workspace/notes.txt" bind:value={source} />
    </div>
    <div>
      <label class="label" for="{uid}-dst">Path to copy to (the full new path)</label>
      <input id="{uid}-dst" class="input" autocomplete="off" spellcheck="false" placeholder="/workspace/notes.txt" bind:value={destination} />
    </div>
  </div>
  <label class="flex items-center gap-2"><input type="checkbox" bind:checked={overwrite} /> Replace what is already there</label>
  {#if problem}<p role="alert" class="text-red-700 dark:text-red-300">{problem}</p>{/if}
  <button class="btn btn-primary" type="submit" disabled={busy}><ArrowRightLeft size={16} /> {busy ? 'Copying…' : 'Copy across'}</button>
</form>
<div class="mt-3" aria-live="polite"><Result result={outcome} /></div>
