<script>
  // A list of grants (`sandbox.*`, `-github.delete_*`) with a search over what the router really has, instead of a text field
  // that wants commas. Anything that is a valid pattern can also be typed. A `-` in front takes the tool away.
  import Plus from '@lucide/svelte/icons/plus';
  import X from '@lucide/svelte/icons/x';
  import * as Popover from '$lib/components/ui/popover/index.js';
  import * as Command from '$lib/components/ui/command/index.js';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import { grantProblem, isDeny } from '../../lib/admin.js';

  let { value = $bindable([]), options = [], id = undefined, empty = 'Nothing added.', disabled = false, deny = true } = $props();

  let open = $state(false);
  let query = $state('');
  let asDeny = $state(false);

  const groups = $derived.by(() => {
    const byGroup = new Map();
    for (const o of options) {
      if (!byGroup.has(o.group)) byGroup.set(o.group, []);
      byGroup.get(o.group).push(o);
    }
    return [...byGroup];
  });
  const withSign = (grant) => (deny && asDeny && !isDeny(grant) ? `-${grant}` : grant);
  const typed = $derived(withSign(query.trim()));
  const typedProblem = $derived(
    !query.trim() ? '' : !deny && isDeny(typed) ? 'This list only adds tools: write server.tool, for example sandbox.*.' : grantProblem(typed),
  );
  // The typed text is offered as its own entry only when it is a valid pattern that the list does not already show.
  const offerTyped = $derived(
    query.trim() !== '' && !typedProblem && !value.includes(typed) && !options.some((o) => withSign(o.value) === typed),
  );

  function add(grant) {
    if (!value.includes(grant)) value = [...value, grant];
    query = '';
  }
  const remove = (grant) => (value = value.filter((g) => g !== grant));
</script>

<div class="flex min-h-9 flex-wrap items-center gap-1.5 rounded-md border border-input bg-transparent p-1.5 dark:bg-input/30">
  {#each value as g (g)}
    <span class="badge {isDeny(g) ? 'badge-bad' : 'badge-neutral'} mono gap-1">
      {g}
      <button type="button" class="rounded-sm opacity-70 hover:opacity-100 focus-visible:ring-2 focus-visible:ring-ring" aria-label="Remove {g}" {disabled} onclick={() => remove(g)}>
        <X size={12} />
      </button>
    </span>
  {:else}
    <span class="hint px-1.5">{empty}</span>
  {/each}

  <Popover.Root bind:open>
    <Popover.Trigger {id} {disabled} class="btn ml-auto h-7 px-2 text-xs"><Plus size={14} /> Add</Popover.Trigger>
    <Popover.Content class="w-96 max-w-[calc(100vw-2rem)] gap-0 p-0" align="end">
      <div class="flex items-center justify-between gap-3 border-b px-3 py-2">
        {#if deny}
          <label class="flex items-center gap-2 text-xs">
            <Switch size="sm" bind:checked={asDeny} />
            Deny instead of allow
          </label>
        {/if}
        <span class="hint">Patterns such as sandbox.* work.</span>
      </div>
      <Command.Root>
        <Command.Input bind:value={query} placeholder="Search, or type a pattern" />
        <Command.List>
          <Command.Empty>
            {typedProblem || 'Nothing matches. Type a pattern such as sandbox.* and choose it here.'}
          </Command.Empty>
          {#if offerTyped}
            <Command.Group heading="Your pattern">
              <Command.Item value={`add ${typed}`} onSelect={() => add(typed)}>
                Add <span class="mono">{typed}</span>
              </Command.Item>
            </Command.Group>
          {/if}
          {#each groups as [group, items] (group)}
            <Command.Group heading={group}>
              {#each items as o (o.value)}
                <Command.Item value={o.value} keywords={o.hint ? [o.hint] : []} onSelect={() => add(withSign(o.value))}>
                  <span class="mono shrink-0">{withSign(o.value)}</span>
                  {#if o.hint}<span class="truncate text-xs text-muted-foreground">{o.hint}</span>{/if}
                </Command.Item>
              {/each}
            </Command.Group>
          {/each}
        </Command.List>
      </Command.Root>
    </Popover.Content>
  </Popover.Root>
</div>
