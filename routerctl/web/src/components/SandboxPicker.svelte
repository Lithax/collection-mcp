<script>
  // Chooses the sandbox a page acts in. The choice is shared (app.sandbox), so the Terminal and the Files page agree.
  // '' means "the default": the sandbox this chat handle was given as its default, or the server's own.
  import { onMount } from 'svelte';
  import { app, run } from '../lib/state.svelte.js';

  let { id = 'sandbox-pick', label = 'Sandbox' } = $props();

  let boxes = $state([]);
  let problem = $state('');

  onMount(async () => {
    const result = await run('sandboxes.list');
    if (!result.ok) {
      problem = result.message;
      return;
    }
    boxes = result.data.map((b) => ({ name: b.name, status: b.runtime_state || b.state || '?' }));
    if (app.sandbox && !boxes.some((b) => b.name === app.sandbox)) app.sandbox = '';
  });
</script>

<div>
  <label class="label" for={id}>{label}</label>
  <select {id} class="input" bind:value={app.sandbox}>
    <option value="">default sandbox</option>
    {#each boxes as b (b.name)}<option value={b.name}>{b.name} ({b.status})</option>{/each}
  </select>
  {#if problem}<p class="hint mt-1 break-words">Could not list sandboxes: {problem}</p>{/if}
</div>
