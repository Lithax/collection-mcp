<script>
  // Change the CPUs, memory, processes or lifetime of a sandbox that exists. What a backend can do is said before anything is
  // sent: docker applies the limits at once, qemu at the next start, lxc cannot change them; the disk, network, ports, folders
  // and image are fixed when a sandbox is created. Only fields that differ from the sandbox are sent.
  import { untrack } from 'svelte';
  import Save from '@lucide/svelte/icons/save';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import Pick from '../pick/Pick.svelte';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { span } from '../../lib/format.js';
  import { TTL_UNITS, editArgs, editForm, limitsCanChange, limitsNote } from '../../lib/sandboxes.js';

  let { open = $bindable(false), box = null, limits = null, onsaved = () => {} } = $props();

  let form = $state(editForm(null));
  let problem = $state('');
  let result = $state(null);
  let saving = $state(false);

  const ceilings = $derived(limits?.ok && limits.data && typeof limits.data === 'object' ? (limits.data.ceilings ?? {}) : {});
  const canLimits = $derived(limitsCanChange(box?.backend));
  const hasLifetime = $derived(box?.expires_in_seconds !== null && box?.expires_in_seconds !== undefined);
  const unitOptions = TTL_UNITS.map(([label, seconds]) => ({ value: String(seconds), label }));
  const lifetimeOptions = $derived([
    { value: 'keep', label: 'Leave as it is', hint: hasLifetime ? `expires in ${span(box.expires_in_seconds)}` : 'no time limit' },
    { value: 'set', label: 'Set a new lifetime from now' },
    {
      value: 'none',
      label: 'No time limit',
      disabled: !!ceilings.max_ttl_seconds,
      hint: ceilings.max_ttl_seconds ? 'the server sets a maximum' : undefined,
    },
  ]);
  const maxOf = (key) => (ceilings[key] ? `max ${ceilings[key]}` : '');

  // Fill the form each time the dialog opens, not each time the list behind it reloads.
  $effect(() => {
    if (!open) return;
    untrack(() => {
      form = editForm(box);
      problem = '';
      result = null;
    });
  });

  async function save(event) {
    event.preventDefault();
    problem = '';
    result = null;
    const built = editArgs(box, form);
    if (built.problem) {
      problem = built.problem;
      return;
    }
    saving = true;
    const r = await run('sandboxes.update', built.args);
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
      <Dialog.Title>Edit {box?.name ?? 'sandbox'}</Dialog.Title>
      <Dialog.Description>{limitsNote(box?.backend, box?.runtime_state || box?.state)}</Dialog.Description>
    </Dialog.Header>
    <form id="edit-sandbox-form" class="space-y-3" onsubmit={save}>
      <div class="grid gap-3 sm:grid-cols-3">
        <div>
          <label class="label" for="edit-cpus">CPUs</label>
          <input id="edit-cpus" class="input" inputmode="decimal" bind:value={form.cpus} disabled={!canLimits} />
          {#if maxOf('max_cpus')}<p class="hint mt-1">{maxOf('max_cpus')}</p>{/if}
        </div>
        <div>
          <label class="label" for="edit-memory">Memory (MiB)</label>
          <input id="edit-memory" class="input" inputmode="numeric" bind:value={form.memory_mb} disabled={!canLimits} />
          {#if maxOf('max_memory_mb')}<p class="hint mt-1">{maxOf('max_memory_mb')}</p>{/if}
        </div>
        <div>
          <label class="label" for="edit-pids">Processes</label>
          <input id="edit-pids" class="input" inputmode="numeric" bind:value={form.pids} disabled={!canLimits} />
          {#if maxOf('max_pids')}<p class="hint mt-1">{maxOf('max_pids')}</p>{/if}
        </div>
      </div>
      <div>
        <label class="label" for="edit-ttl">Lifetime</label>
        <Pick id="edit-ttl" bind:value={form.ttl} options={lifetimeOptions} />
        {#if form.ttl === 'set'}
          <div class="mt-2 flex gap-2">
            <input id="edit-ttl-amount" class="input" inputmode="decimal" placeholder="4" aria-label="Lifetime from now" bind:value={form.ttlAmount} />
            <div class="w-40 shrink-0"><Pick id="edit-ttl-unit" bind:value={form.ttlUnit} options={unitOptions} label="Unit" /></div>
          </div>
        {/if}
        {#if ceilings.max_ttl_seconds}
          <p class="hint mt-1">The server allows at most {span(ceilings.max_ttl_seconds)}, counted from when the sandbox was created.</p>
        {/if}
      </div>
      <p class="hint">The disk, network, ports, folders and image are fixed when a sandbox is created.</p>
      {#if problem}<p class="text-red-700 dark:text-red-300" role="alert">{problem}</p>{/if}
      <Result result={result && !result.ok ? result : null} />
    </form>
    <Dialog.Footer>
      <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
      <button class="btn btn-primary" type="submit" form="edit-sandbox-form" disabled={saving}><Save size={16} /> Save changes</button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
