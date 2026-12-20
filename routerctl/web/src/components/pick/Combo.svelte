<script>
  // One choice from a list that can be long (the tools of a server), with a search. Unlike Pick it can also take a typed value that
  // the list does not have (`allowTyped`), for a name the router did not list. options: [{ value, label, hint?, disabled? }].
  import ChevronsUpDown from '@lucide/svelte/icons/chevrons-up-down';
  import * as Popover from '$lib/components/ui/popover/index.js';
  import * as Command from '$lib/components/ui/command/index.js';

  let {
    value = $bindable(''),
    options = [],
    placeholder = 'Choose…',
    searchPlaceholder = 'Search, or type a name',
    id = undefined,
    label = undefined,
    disabled = false,
    allowTyped = true,
    mono = true,
    empty = 'Nothing matches.',
    onchange = undefined,
  } = $props();

  let open = $state(false);
  let query = $state('');

  const current = $derived(options.find((o) => o.value === value));
  const typed = $derived(query.trim());
  const offerTyped = $derived(allowTyped && typed !== '' && !options.some((o) => o.value === typed));

  function choose(next) {
    value = next;
    query = '';
    open = false;
    onchange?.(next);
  }
</script>

<Popover.Root
  bind:open
  onOpenChange={(o) => {
    if (!o) query = '';
  }}
>
  <Popover.Trigger
    {id}
    {disabled}
    aria-label={label}
    class="input flex items-center justify-between gap-2 text-left"
  >
    {#if value}
      <span class="truncate {mono ? 'mono' : ''}">{current?.label ?? value}</span>
    {:else}
      <span class="truncate text-muted-foreground">{placeholder}</span>
    {/if}
    <ChevronsUpDown size={14} class="shrink-0 opacity-60" />
  </Popover.Trigger>
  <Popover.Content class="w-96 max-w-[calc(100vw-2rem)] gap-0 p-0" align="start">
    <Command.Root>
      <Command.Input bind:value={query} placeholder={searchPlaceholder} />
      <Command.List>
        <Command.Empty>{empty}</Command.Empty>
        {#if offerTyped}
          <Command.Group heading="Your text">
            <Command.Item value={`use ${typed}`} onSelect={() => choose(typed)}>
              Use <span class="mono">{typed}</span>
            </Command.Item>
          </Command.Group>
        {/if}
        <Command.Group>
          {#each options as o (o.value)}
            <Command.Item
              value={o.value}
              keywords={o.hint ? [o.hint] : []}
              disabled={o.disabled}
              data-checked={o.value === value}
              onSelect={() => choose(o.value)}
            >
              <span class="{mono ? 'mono' : ''} shrink-0">{o.label}</span>
              {#if o.hint}<span class="truncate text-xs text-muted-foreground">{o.hint}</span>{/if}
            </Command.Item>
          {/each}
        </Command.Group>
      </Command.List>
    </Command.Root>
  </Popover.Content>
</Popover.Root>
