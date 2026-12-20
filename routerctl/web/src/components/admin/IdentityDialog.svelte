<script>
  // One identity: who it is, who may sign in as it, and the grants that bound everything it and its connections do. Opened empty
  // for a new identity and filled for an existing one (the name then stays: a different name is a different identity).
  import { untrack } from 'svelte';
  import Save from '@lucide/svelte/icons/save';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import GrantsPicker from '../pick/GrantsPicker.svelte';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { grantScopeNote, listText, nameProblem, splitList } from '../../lib/admin.js';

  let { open = $bindable(false), identity = null, options = [], onsaved = () => {} } = $props();

  let name = $state('');
  let accounts = $state('');
  let grants = $state([]);
  let disabled = $state(false);
  let error = $state('');
  let result = $state(null);
  let saving = $state(false);

  const editing = $derived(identity !== null);

  // Fill the form each time the dialog opens, not each time the tree behind it reloads.
  $effect(() => {
    if (!open) return;
    untrack(() => {
      name = identity?.name ?? '';
      accounts = listText(identity?.accounts);
      grants = [...(identity?.grants ?? [])];
      disabled = !!identity?.disabled;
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
    saving = true;
    const r = await run('admin.set_identity', { name: name.trim(), grants, accounts: splitList(accounts), disabled });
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
      <Dialog.Title>{editing ? `Edit ${identity.name}` : 'New identity'}</Dialog.Title>
      <Dialog.Description>
        An identity is a person or a service. Its grants bound everything it and its connections can do.
      </Dialog.Description>
    </Dialog.Header>
    <form id="identity-form" class="space-y-3" onsubmit={save}>
      <div>
        <label class="label" for="identity-name">Name</label>
        <input id="identity-name" class="input" bind:value={name} placeholder="alice" autocomplete="off" disabled={editing} />
      </div>
      <div>
        <label class="label" for="identity-accounts">Sign-in accounts</label>
        <input id="identity-accounts" class="input" bind:value={accounts} placeholder="github:12345" autocomplete="off" />
        <p class="hint mt-1">Who may sign in as this identity (provider:id), separated by commas. Empty: nobody signs in; tokens still work.</p>
      </div>
      <div>
        <span class="label" id="identity-grants-label">Grants</span>
        <GrantsPicker bind:value={grants} {options} empty="No grants: this identity may do nothing." />
        <p class="hint mt-1 break-words">{grantScopeNote('all')}</p>
      </div>
      <label class="flex items-center gap-2">
        <Switch bind:checked={disabled} aria-label="Disabled" />
        Disabled (its tokens and sign-ins stop working at once)
      </label>
      {#if error}<p class="text-red-700 dark:text-red-300" role="alert">{error}</p>{/if}
      <Result result={result && !result.ok ? result : null} />
    </form>
    <Dialog.Footer>
      <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
      <button class="btn btn-primary" type="submit" form="identity-form" disabled={saving}><Save size={16} /> Save identity</button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
