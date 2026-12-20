<script>
  // What the sandbox server allows this token: which backends work, the defaults a new sandbox gets, the ceilings it may not
  // pass, the presets (profiles) and the folders a sandbox may ask to mount. `limits` is the Result of sandboxes.backends.
  import Data from '../Data.svelte';
  import Result from '../Result.svelte';

  let { limits = null } = $props();

  const d = $derived(limits?.ok && limits.data && typeof limits.data === 'object' && !Array.isArray(limits.data) ? limits.data : null);
  // A default that is not set (no lifetime limit, say) reads as "none" instead of an empty cell.
  const defaults = $derived(Object.fromEntries(Object.entries(d?.defaults ?? {}).map(([key, value]) => [key, value ?? 'none'])));
  const backendRows = $derived(Array.isArray(d?.backends) ? d.backends : []);
  const presets = $derived(Array.isArray(d?.profiles) ? d.profiles : []);
  const mappings = $derived(
    d?.requestable_folder_mappings && typeof d.requestable_folder_mappings === 'object'
      ? Object.entries(d.requestable_folder_mappings)
      : [],
  );
  const mappingsNote = $derived(typeof d?.requestable_folder_mappings === 'string' ? d.requestable_folder_mappings : '');
</script>

<section class="card space-y-4" aria-labelledby="limits-title">
  <h2 id="limits-title" class="h2">Server limits</h2>
  {#if !limits}
    <p class="hint">Loading…</p>
  {:else if !d}
    <Result result={limits} empty="The sandbox server sent no limits." />
  {:else}
    {#if backendRows.length}
      <ul class="list">
        {#each backendRows as b (b.backend)}
          <li class="list-row">
            <div class="min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">{b.backend}</span>
                {#if !b.enabled}
                  <span class="badge badge-neutral">disabled</span>
                {:else if b.available}
                  <span class="badge badge-ok">available</span>
                {:else}
                  <span class="badge badge-warn">not working</span>
                {/if}
              </div>
              {#if b.detail}<p class="hint break-words">{b.detail}</p>{/if}
              {#if b.networks?.length}<p class="hint">Network modes: {b.networks.join(', ')}</p>{/if}
              {#each b.caveats ?? [] as caveat, i (i)}<p class="hint break-words">{caveat}</p>{/each}
            </div>
          </li>
        {/each}
      </ul>
    {/if}

    <div class="grid gap-6 sm:grid-cols-2">
      <div class="min-w-0 space-y-2">
        <h3 class="font-medium">A new sandbox gets</h3>
        <Data data={defaults} />
      </div>
      <div class="min-w-0 space-y-2">
        <h3 class="font-medium">At most</h3>
        <Data data={d.ceilings ?? {}} />
      </div>
    </div>

    <div class="space-y-2">
      <h3 class="font-medium">Presets</h3>
      {#if presets.length}
        <div class="flex flex-wrap gap-2">
          {#each presets as p (p)}<span class="badge badge-neutral">{p}</span>{/each}
        </div>
      {:else}
        <p class="hint">No presets for this token.</p>
      {/if}
    </div>

    <div class="space-y-2">
      <h3 class="font-medium">Folders a sandbox may ask for</h3>
      {#if mappings.length}
        <ul class="list">
          {#each mappings as [name, m] (name)}
            <li class="list-row">
              <span class="font-medium">{name}</span>
              <span class="mono break-all">{m.guest} <span class="hint">({m.mode})</span></span>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="hint break-words">{mappingsNote || 'None.'}</p>
      {/if}
    </div>
  {/if}
</section>
