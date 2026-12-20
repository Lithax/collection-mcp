<script>
  // Structured list/chip editor (args, inherit_env, allow_tools, deny_tools). No raw JSON or comma-splitting guesswork.
  import Plus from '@lucide/svelte/icons/plus';
  import X from '@lucide/svelte/icons/x';

  let {
    items = $bindable([]),
    placeholder = 'value',
    addLabel = 'Add',
    empty = 'None.',
    tone = 'badge-neutral',
    suggestions = [],
  } = $props();

  let draft = $state('');

  const availableSuggestions = $derived(
    (Array.isArray(suggestions) ? suggestions : []).filter((s) => !items.includes(s)).slice(0, 12),
  );

  function addValue(raw) {
    const val = String(raw ?? '').trim();
    if (!val) return;
    if (!items.includes(val)) items = [...items, val];
    draft = '';
  }

  function remove(index) {
    items = items.filter((_, i) => i !== index);
  }
</script>

<div class="space-y-2">
  <div class="flex min-h-9 flex-wrap items-center gap-1.5 rounded-md border border-input bg-transparent p-1.5 dark:bg-input/30">
    {#each items as item, i (`${item}:${i}`)}
      <span class="badge {tone} mono gap-1">
        {item}
        <button
          type="button"
          class="rounded-sm opacity-70 hover:opacity-100 focus-visible:ring-2 focus-visible:ring-ring"
          aria-label="Remove {item}"
          onclick={() => remove(i)}
        >
          <X size={12} />
        </button>
      </span>
    {:else}
      <span class="hint px-1.5">{empty}</span>
    {/each}
  </div>
  <div class="flex gap-2">
    <input
      class="input mono"
      {placeholder}
      bind:value={draft}
      autocomplete="off"
      onkeydown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          addValue(draft);
        }
      }}
    />
    <button class="btn shrink-0" type="button" disabled={!draft.trim()} onclick={() => addValue(draft)}>
      <Plus size={14} /> {addLabel}
    </button>
  </div>
  {#if availableSuggestions.length}
    <div class="flex flex-wrap gap-1">
      {#each availableSuggestions as s (s)}
        <button
          type="button"
          class="badge badge-neutral mono cursor-pointer hover:bg-accent"
          onclick={() => addValue(s)}
        >
          + {s}
        </button>
      {/each}
    </div>
  {/if}
</div>
