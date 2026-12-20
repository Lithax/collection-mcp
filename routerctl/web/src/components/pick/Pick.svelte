<script>
  // One choice from a short list, drawn with the shadcn Select (a native <select> looks different in every browser and cannot
  // show a hint beside an option). options: [{ value, label, hint? }]; an option with value '' is the "none" choice.
  import * as Select from '$lib/components/ui/select/index.js';

  let { value = $bindable(''), options = [], placeholder = 'Choose…', id = undefined, disabled = false, onchange = undefined, label = undefined } = $props();

  const current = $derived(options.find((o) => o.value === value));
</script>

<Select.Root type="single" bind:value {disabled} onValueChange={(v) => onchange?.(v)}>
  <Select.Trigger {id} aria-label={label} class="w-full data-[size=default]:h-9">
    {#if current}
      <span class="truncate">{current.label}</span>
    {:else}
      <span class="truncate text-muted-foreground">{placeholder}</span>
    {/if}
  </Select.Trigger>
  <Select.Content class="max-h-72">
    {#each options as o (o.value)}
      <Select.Item value={o.value} label={o.label} disabled={o.disabled}>
        <span>{o.label}</span>
        {#if o.hint}<span class="truncate text-xs text-muted-foreground">{o.hint}</span>{/if}
      </Select.Item>
    {/each}
  </Select.Content>
</Select.Root>
