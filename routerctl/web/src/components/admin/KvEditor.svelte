<script>
  // Structured key/value row editor (headers, env vars, skill pins). Supports masked secret sentinels:
  // leaving a masked value untouched preserves the existing secret on the router.
  import Lock from '@lucide/svelte/icons/lock';
  import Plus from '@lucide/svelte/icons/plus';
  import X from '@lucide/svelte/icons/x';

  let {
    rows = $bindable([]),
    keyPlaceholder = 'KEY',
    valuePlaceholder = 'value',
    addLabel = 'Add entry',
    empty = 'None configured.',
  } = $props();

  function addRow() {
    rows = [...rows, { key: '', value: '', masked: false }];
  }

  function removeRow(index) {
    rows = rows.filter((_, i) => i !== index);
  }

  function updateValue(index, value) {
    rows = rows.map((row, i) => (i === index ? { ...row, value, masked: false } : row));
  }
</script>

<div class="space-y-2">
  {#if rows.length}
    <div class="space-y-2">
      {#each rows as row, i (i)}
        <div class="grid grid-cols-[1fr_1.4fr_auto] items-center gap-2">
          <input
            class="input mono"
            aria-label="{keyPlaceholder} {i + 1}"
            placeholder={keyPlaceholder}
            value={row.key}
            oninput={(e) => {
              const key = e.currentTarget.value;
              rows = rows.map((r, idx) => (idx === i ? { ...r, key } : r));
            }}
            autocomplete="off"
          />
          <div class="relative">
            <input
              class="input mono {row.masked ? 'pr-7' : ''}"
              aria-label="{valuePlaceholder} {i + 1}"
              placeholder={valuePlaceholder}
              value={row.value}
              oninput={(e) => updateValue(i, e.currentTarget.value)}
              autocomplete="off"
            />
            {#if row.masked}
              <Lock size={12} class="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            {/if}
          </div>
          <button
            class="btn px-2"
            type="button"
            aria-label="Remove {row.key || `row ${i + 1}`}"
            onclick={() => removeRow(i)}
          >
            <X size={14} />
          </button>
        </div>
      {/each}
    </div>
  {:else}
    <p class="hint">{empty}</p>
  {/if}
  <button class="btn h-8 text-xs" type="button" onclick={addRow}>
    <Plus size={14} /> {addLabel}
  </button>
</div>
