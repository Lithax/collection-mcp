<script>
  // Issue a token for one connection of one identity. The token is shown once, in this dialog, and is gone when it is dismissed:
  // the router keeps only its record. While it is on screen the dialog ignores clicks outside and Escape, so it is not lost by accident.
  import { untrack } from 'svelte';
  import Check from '@lucide/svelte/icons/check';
  import Copy from '@lucide/svelte/icons/copy';
  import KeyRound from '@lucide/svelte/icons/key-round';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import GrantsPicker from '../pick/GrantsPicker.svelte';
  import Pick from '../pick/Pick.svelte';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { LIFETIMES, grantMismatches, grantOptions, grantScopeNote, parseDuration } from '../../lib/admin.js';

  let { open = $bindable(false), identity = '', connection = '', catalog = null, options = [], onissued = () => {} } = $props();

  const USES = [
    { value: 'mcp', label: 'mcp', hint: 'the router’s tools: sandboxes, files, servers' },
    { value: 'admin', label: 'admin', hint: 'the admin API only: keep it out of chats and logs' },
    { value: 'events', label: 'events', hint: 'the router’s event stream' },
    { value: 'notice', label: 'notice', hint: 'pushing notices to the router' },
  ];
  const LIFETIME_OPTIONS = [
    ...LIFETIMES,
    { value: '', label: 'The router’s default' },
    { value: 'custom', label: 'Another length…' },
  ];

  let lifetime = $state('30d');
  let custom = $state('');
  let use = $state('mcp');
  let grants = $state([]);
  let label = $state('');
  let error = $state('');
  let result = $state(null);
  let issuing = $state(false);
  let issued = $state(null); // { token, record, notes }: lives only in this component
  let copied = $state('');
  const scopedOptions = $derived(catalog !== null ? grantOptions(catalog, { scope: use }) : options);
  const scopeNote = $derived(grantScopeNote(use));
  const mismatched = $derived(grantMismatches(grants, use));

  $effect(() => {
    if (!open) return;
    untrack(() => {
      lifetime = '30d';
      custom = '';
      use = 'mcp';
      grants = [];
      label = '';
      error = '';
      result = null;
      issued = null;
      copied = '';
    });
  });

  async function issue(event) {
    event.preventDefault();
    error = '';
    result = null;
    const args = { identity, connection, use, label: label.trim() };
    const text = lifetime === 'custom' ? custom : lifetime;
    if (text.trim()) {
      const seconds = parseDuration(text);
      if (seconds === null) {
        error = 'That length is not one. Write 90 (seconds), 15m, 2h, 30d or 1h30m.';
        return;
      }
      args.ttl_seconds = seconds;
    }
    if (grants.length) args.grants = grants;
    issuing = true;
    const r = await run('admin.issue_token', args);
    issuing = false;
    if (r.ok) {
      issued = { token: r.data.token, record: r.data.record, notes: r.notes };
      await onissued(r);
    } else result = r;
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(issued.token);
      copied = 'Copied.';
    } catch {
      copied = 'Could not copy: select the text and copy it.';
    }
  }
</script>

<Dialog.Root bind:open>
  <Dialog.Content
    class="sm:max-w-lg"
    showCloseButton={!issued}
    interactOutsideBehavior={issued ? 'ignore' : 'close'}
    escapeKeydownBehavior={issued ? 'ignore' : 'close'}
  >
    <Dialog.Header>
      <Dialog.Title>{issued ? 'Copy the token now' : `New token for ${identity}/${connection}`}</Dialog.Title>
      <Dialog.Description>
        {issued ? 'It is not shown again.' : 'A token is what this client signs in with.'}
      </Dialog.Description>
    </Dialog.Header>

    {#if issued}
      <div class="space-y-3" role="status">
        <p class="break-words">
          Token <span class="mono">{issued.record.id}</span> for {issued.record.identity}/{issued.record.connection}.
        </p>
        <input class="input mono" readonly aria-label="The new token" value={issued.token} onfocus={(e) => e.currentTarget.select()} />
        <div class="flex flex-wrap items-center gap-2">
          <button class="btn" type="button" onclick={copy}><Copy size={16} /> Copy</button>
          {#if copied}<span class="hint" role="status">{copied}</span>{/if}
        </div>
        {#each issued.notes as note, i (i)}<p class="hint break-words">{note}</p>{/each}
      </div>
      <Dialog.Footer>
        <button class="btn btn-primary" type="button" onclick={() => (open = false)}><Check size={16} /> I have saved it</button>
      </Dialog.Footer>
    {:else}
      <form id="token-form" class="space-y-3" onsubmit={issue}>
        <div class="grid gap-3 sm:grid-cols-2">
          <div>
            <label class="label" for="token-lifetime">Lasts</label>
            <Pick id="token-lifetime" bind:value={lifetime} options={LIFETIME_OPTIONS} />
            {#if lifetime === 'custom'}
              <input class="input mt-2" aria-label="Another length" bind:value={custom} placeholder="90, 15m, 2h, 30d, 1h30m" autocomplete="off" />
            {/if}
          </div>
          <div>
            <label class="label" for="token-use">Use</label>
            <Pick id="token-use" bind:value={use} options={USES} />
          </div>
        </div>
        <div>
          <span class="label">Only these grants</span>
          <GrantsPicker bind:value={grants} options={scopedOptions} empty="No limit beyond what the identity and connection allow." />
          <p class="hint mt-1 break-words">{scopeNote}</p>
          {#if mismatched.length}
            <p class="mt-1 text-xs text-amber-700 dark:text-amber-300 break-words" role="status">
              Heads up: {mismatched.join(', ')} {mismatched.length === 1 ? 'does' : 'do'} not match use “{use}” and will have no effect.
            </p>
          {/if}
        </div>
        <div>
          <label class="label" for="token-label">Label</label>
          <input id="token-label" class="input" bind:value={label} placeholder="laptop" autocomplete="off" />
        </div>
        {#if error}<p class="text-red-700 dark:text-red-300" role="alert">{error}</p>{/if}
        <Result result={result && !result.ok ? result : null} />
      </form>
      <Dialog.Footer>
        <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
        <button class="btn btn-primary" type="submit" form="token-form" disabled={issuing}><KeyRound size={16} /> Issue token</button>
      </Dialog.Footer>
    {/if}
  </Dialog.Content>
</Dialog.Root>
