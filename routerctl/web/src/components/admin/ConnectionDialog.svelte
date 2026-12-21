<script>
  // One connection of an identity: a client such as Claude, routerctl or a script. It can only narrow what its identity may do,
  // and its tool profile only changes what it sees listed. Connections that merely signed in have no settings until saved here.
  import { untrack } from 'svelte';
  import Save from '@lucide/svelte/icons/save';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import GrantsPicker from '../pick/GrantsPicker.svelte';
  import Pick from '../pick/Pick.svelte';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { grantScopeNote, nameProblem, narrowing } from '../../lib/admin.js';
  import { PROVIDER_GROUPS } from '../../lib/icons.js';

  let { open = $bindable(false), identity = '', connection = null, profiles = [], options = [], groupOptions = PROVIDER_GROUPS, onsaved = () => {} } = $props();

  const CUSTOM_GROUP = '__custom__';
  let name = $state('');
  let profile = $state('');
  let groupChoice = $state(''); // '' = auto, 'none' = ungrouped, CUSTOM_GROUP = custom input, else group name
  let customGroup = $state('');
  let mode = $state('keep'); // keep | only | nothing | lift
  let grants = $state([]);
  let disabled = $state(false);
  let error = $state('');
  let result = $state(null);
  let saving = $state(false);

  const editing = $derived(connection !== null);
  const current = $derived(narrowing(connection?.grants));
  const profileOptions = $derived([
    { value: '', label: 'None', hint: 'nothing is listed for it natively' },
    ...profiles.map((p) => ({ value: p.name, label: p.name })),
  ]);
  const groupSelectOptions = $derived([
    { value: '', label: 'Auto (match by name)', hint: 'groups Anthropic, OpenAI, Google, Z.AI, Qwen, DeepSeek' },
    ...groupOptions.map((g) => ({ value: g, label: g })),
    { value: 'none', label: 'Other (ungrouped)' },
    { value: CUSTOM_GROUP, label: 'Custom group…' },
  ]);
  // The router cannot take a narrowing away, only replace it: "remove" is a list that allows everything the identity may.
  const modeOptions = $derived([
    {
      value: 'keep',
      label: current.kind === 'none' ? 'No narrowing: the identity’s grants apply' : 'Keep what is set now',
    },
    { value: 'only', label: 'Only these grants' },
    { value: 'nothing', label: 'Nothing: it may call no tool' },
    ...(current.kind === 'none' ? [] : [{ value: 'lift', label: 'Remove the narrowing', hint: 'saves * (all the identity may do)' }]),
  ]);

  $effect(() => {
    if (!open) return;
    untrack(() => {
      name = connection?.name ?? '';
      profile = connection?.profile ?? '';
      const g = typeof connection?.group === 'string' ? connection.group.trim() : '';
      if (!g) {
        groupChoice = '';
        customGroup = '';
      } else if (g.toLowerCase() === 'none') {
        groupChoice = 'none';
        customGroup = '';
      } else if (groupOptions.includes(g)) {
        groupChoice = g;
        customGroup = '';
      } else {
        groupChoice = CUSTOM_GROUP;
        customGroup = g;
      }
      mode = 'keep';
      grants = [...(connection?.grants ?? [])];
      disabled = !!connection?.disabled;
      error = '';
      result = null;
    });
  });

  async function save(event) {
    event.preventDefault();
    error = '';
    result = null;
    const problem = editing ? '' : nameProblem(name);
    if (problem) {
      error = problem;
      return;
    }
    let group = groupChoice;
    if (groupChoice === CUSTOM_GROUP) {
      group = customGroup.trim();
      if (!group) {
        error = 'Enter a group name, or choose Auto.';
        return;
      }
      if (group.length > 40 || group.includes('/')) {
        error = 'Group name must be at most 40 characters and contain no slashes.';
        return;
      }
    }
    const args = { identity, name: name.trim(), profile, group, disabled };
    if (mode === 'only') {
      if (!grants.length) {
        error = 'Add at least one grant, or choose “Nothing”.';
        return;
      }
      args.grants = grants;
    } else if (mode === 'nothing') args.grants = [];
    else if (mode === 'lift') args.grants = ['*'];
    saving = true;
    const r = await run('admin.set_connection', args);
    saving = false;
    if (r.ok) {
      open = false;
      await onsaved(r);
    } else result = r;
  }
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="sm:max-w-lg">
    <Dialog.Header>
      <Dialog.Title>{editing ? `Edit ${identity}/${connection.name}` : `New connection of ${identity}`}</Dialog.Title>
      <Dialog.Description>
        {#if editing && !connection.stored}
          This connection only signed in, so it has no settings yet. Saving creates them.
        {:else}
          A connection can only narrow what {identity} may do; it never adds to it.
        {/if}
      </Dialog.Description>
    </Dialog.Header>
    <form id="connection-form" class="space-y-3" onsubmit={save}>
      <div>
        <label class="label" for="connection-name">Name</label>
        <input id="connection-name" class="input" bind:value={name} placeholder="claude" autocomplete="off" disabled={editing} />
        <p class="hint mt-1">The name the client signs in with, for example claude, chatgpt or laptop.</p>
      </div>
      <div>
        <label class="label" for="connection-profile">Tool profile</label>
        <Pick id="connection-profile" bind:value={profile} options={profileOptions} />
        <p class="hint mt-1">Which tools it sees listed. It never grants anything.</p>
      </div>
      <div class="space-y-2">
        <div>
          <label class="label" for="connection-group">Group</label>
          <Pick id="connection-group" bind:value={groupChoice} options={groupSelectOptions} />
        </div>
        {#if groupChoice === CUSTOM_GROUP}
          <input
            class="input"
            aria-label="Custom group name"
            bind:value={customGroup}
            placeholder="e.g. Local Tools"
            maxlength="40"
            autocomplete="off"
          />
        {/if}
      </div>
      <div>
        <label class="label" for="connection-mode">What it may do</label>
        <Pick id="connection-mode" bind:value={mode} options={modeOptions} />
        {#if current.kind === 'only'}
          <p class="hint mt-1 break-words">Now narrowed to: {current.text}</p>
        {:else if current.kind === 'nothing'}
          <p class="hint mt-1">Now it may call no tool at all.</p>
        {/if}
      </div>
      {#if mode === 'only'}
        <div>
          <span class="label">Only these grants</span>
          <GrantsPicker bind:value={grants} {options} empty="Add the grants this connection may use." />
          <p class="hint mt-1 break-words">{grantScopeNote('all')}</p>
        </div>
      {/if}
      <label class="flex items-center gap-2">
        <Switch bind:checked={disabled} aria-label="Disabled" />
        Disabled
      </label>
      {#if error}<p class="text-red-700 dark:text-red-300" role="alert">{error}</p>{/if}
      <Result result={result && !result.ok ? result : null} />
    </form>
    <Dialog.Footer>
      <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
      <button class="btn btn-primary" type="submit" form="connection-form" disabled={saving}><Save size={16} /> Save connection</button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
