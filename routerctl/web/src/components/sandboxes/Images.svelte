<script>
  // The images a backend has, with pull and remove. Only images on the server's allow-list are listed or accepted.
  import { onMount } from 'svelte';
  import Download from '@lucide/svelte/icons/download';
  import Trash from '@lucide/svelte/icons/trash';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { cell } from '../../lib/format.js';

  let { backends = [], onloaded = () => {} } = $props();

  let backend = $state(''); // '' = the server's default backend
  let images = $state(null);
  let pullName = $state('');
  let pulling = $state(false);
  let removing = $state(''); // an image whose removal waits for a second click
  let outcome = $state(null);

  const rows = $derived(images?.ok && Array.isArray(images.data) ? images.data : []);
  const refOf = (row) => (row && typeof row === 'object' ? String(row.ref ?? '') : String(row));
  const details = (row) =>
    row && typeof row === 'object'
      ? Object.entries(row)
          .filter(([key, value]) => key !== 'ref' && value !== null && value !== '')
          .map(([key, value]) => `${key.replaceAll('_', ' ')} ${cell(value)}`)
          .join(' · ')
      : '';
  const args = (extra = {}) => (backend ? { backend, ...extra } : extra);

  async function load() {
    images = await run('sandboxes.images', args());
    onloaded(images);
  }
  onMount(load);

  async function pull(event) {
    event.preventDefault();
    pulling = true;
    outcome = await run('sandboxes.pull_image', args({ image: pullName.trim() }));
    pulling = false;
    if (outcome.ok) pullName = '';
    await load();
  }

  async function remove(ref) {
    if (removing !== ref) {
      removing = ref;
      return;
    }
    removing = '';
    outcome = await run('sandboxes.remove_image', args({ image: ref }));
    await load();
  }
</script>

<section class="card space-y-3" aria-labelledby="images-title">
  <div class="flex flex-wrap items-end justify-between gap-3">
    <h2 id="images-title" class="h2">Images</h2>
    {#if backends.length > 1}
      <div class="w-full sm:w-48">
        <label class="label" for="images-backend">Backend</label>
        <select
          id="images-backend"
          class="input"
          value={backend}
          onchange={(e) => {
            backend = e.currentTarget.value;
            load();
          }}
        >
          <option value="">server default</option>
          {#each backends as b (b)}<option value={b}>{b}</option>{/each}
        </select>
      </div>
    {/if}
  </div>

  {#if !images}
    <p class="hint">Loading…</p>
  {:else if !images.ok}
    <Result result={images} />
  {:else if rows.length}
    <ul class="list">
      {#each rows as row (refOf(row))}
        <li class="list-row">
          <div class="min-w-0 space-y-1">
            <p class="mono font-medium break-all">{refOf(row)}</p>
            {#if details(row)}<p class="hint break-words">{details(row)}</p>{/if}
          </div>
          <button class="btn btn-danger max-sm:self-start" onclick={() => remove(refOf(row))}>
            <Trash size={16} />
            {removing === refOf(row) ? 'Really remove?' : 'Remove'}
          </button>
        </li>
      {/each}
    </ul>
  {:else}
    <p class="hint">No images are downloaded for this backend.</p>
  {/if}

  <form class="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end" onsubmit={pull}>
    <div>
      <label class="label" for="pull-image">Download an image</label>
      <input id="pull-image" class="input" placeholder="for example python:3.12-slim" autocomplete="off" bind:value={pullName} />
    </div>
    <button class="btn" type="submit" disabled={pulling || !pullName.trim()}><Download size={16} /> Pull</button>
  </form>
  <p class="hint">A download can take a while. An image a sandbox uses cannot be removed.</p>
  <Result result={outcome ? { ...outcome, data: null } : null} />
</section>
