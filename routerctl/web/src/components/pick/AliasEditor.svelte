<script>
  // The short names of a profile: a short name on the left, the one tool it stands for on the right (chosen from what the router
  // has, or typed). `rows` is [{ short, target }]; the page turns it into the object the router takes (aliasObject).
  import Plus from '@lucide/svelte/icons/plus';
  import X from '@lucide/svelte/icons/x';
  import Combo from './Combo.svelte';

  let { rows = $bindable([]), options = [], idPrefix = 'alias', disabled = false } = $props();

  const add = () => (rows = [...rows, { short: '', target: '' }]);
  const remove = (i) => (rows = rows.filter((_, at) => at !== i));
</script>

<div class="space-y-2">
  {#each rows as row, i (i)}
    <div class="grid grid-cols-[1fr_auto] items-center gap-2 sm:grid-cols-[10rem_1fr_auto]">
      <input
        id="{idPrefix}-{i}-short"
        class="input mono"
        aria-label="Short name {i + 1}"
        placeholder="run"
        autocomplete="off"
        spellcheck="false"
        {disabled}
        bind:value={row.short}
      />
      <button type="button" class="btn h-9 w-9 px-0 sm:order-3" aria-label="Remove short name {i + 1}" {disabled} onclick={() => remove(i)}>
        <X size={14} />
      </button>
      <div class="col-span-2 sm:col-span-1 sm:order-2">
        <Combo
          id="{idPrefix}-{i}-target"
          label="Tool for short name {i + 1}"
          bind:value={row.target}
          {options}
          {disabled}
          placeholder="Choose the tool…"
          searchPlaceholder="Search, or type server.tool"
        />
      </div>
    </div>
  {:else}
    <p class="hint">No short names.</p>
  {/each}
  <button type="button" class="btn h-8 px-2 text-xs" {disabled} onclick={add}><Plus size={14} /> Add a short name</button>
</div>
