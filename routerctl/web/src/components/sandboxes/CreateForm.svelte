<script>
  // The form that creates a sandbox. Every field is optional: an empty one takes the server's default. Network access,
  // published ports and extra folders may need a person to approve (a dialog opens); the request waits for the answer.
  import Plus from '@lucide/svelte/icons/plus';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { numberOrNone } from '../../lib/format.js';

  let { limits = null, images = null, oncreated = () => {} } = $props();

  const blank = () => ({
    name: '', image: '', backend: '', profile: '', network: '', cpus: '', memory_mb: '', disk_mb: '', pids: '',
    ttl_seconds: '', workdir: '', ports: '', env: '', start: true,
  });
  const NUMBERS = [
    ['cpus', 'CPUs', false],
    ['memory_mb', 'Memory', true],
    ['disk_mb', 'Disk', true],
    ['pids', 'Processes', true],
    ['ttl_seconds', 'Lifetime', true],
  ];

  let form = $state(blank());
  let mounts = $state([]); // names of the folders to attach
  let open = $state(false);
  let creating = $state(false);
  let problem = $state('');
  let result = $state(null);

  // A success shows its message only: the new sandbox is in the list above.
  const shown = $derived(result?.ok ? { ...result, data: null } : result);
  const d = $derived(limits?.ok && limits.data && typeof limits.data === 'object' ? limits.data : null);
  const working = $derived((Array.isArray(d?.backends) ? d.backends : []).filter((b) => b.enabled));
  const networks = $derived.by(() => {
    const seen = [];
    for (const b of working) for (const n of b.networks ?? []) if (!seen.includes(n)) seen.push(n);
    return seen.length ? seen : ['none', 'local', 'outbound'];
  });
  const presets = $derived(Array.isArray(d?.profiles) ? d.profiles : []);
  const folders = $derived(
    d?.requestable_folder_mappings && typeof d.requestable_folder_mappings === 'object'
      ? Object.entries(d.requestable_folder_mappings)
      : [],
  );
  const refs = $derived((images?.ok && Array.isArray(images.data) ? images.data : []).map((i) => i?.ref).filter(Boolean));
  const hintFor = (key, ceiling) => {
    const def = d?.defaults?.[key];
    const max = d?.ceilings?.[ceiling];
    const parts = [];
    if (def !== undefined && def !== null) parts.push(`default ${def}`);
    if (max !== undefined && max !== null) parts.push(`max ${max}`);
    return parts.join(', ');
  };

  async function submit(event) {
    event.preventDefault();
    problem = '';
    result = null;
    const args = {};
    for (const key of ['name', 'image', 'backend', 'profile', 'network', 'workdir']) {
      if (form[key].trim()) args[key] = form[key].trim();
    }
    for (const [key, name, whole] of NUMBERS) {
      const n = numberOrNone(form[key]);
      if (n === undefined) continue;
      if (!Number.isFinite(n) || n <= 0 || (whole && !Number.isInteger(n))) {
        problem = `${name} must be a ${whole ? 'whole ' : ''}number above zero.`;
        return;
      }
      args[key] = n;
    }
    const ports = form.ports.split(/[\s,]+/).filter(Boolean);
    if (ports.length) args.ports = ports;
    const env = form.env.split('\n').map((line) => line.trim()).filter(Boolean);
    if (env.length) args.env = env;
    if (mounts.length) args.mounts = [...mounts];
    if (!form.start) args.start = false;

    creating = true;
    result = await run('sandboxes.create', args);
    creating = false;
    if (result.ok) {
      form = blank();
      mounts = [];
      open = false;
      oncreated();
    }
  }
</script>

<section class="card space-y-3" aria-labelledby="create-title">
  <details bind:open>
    <summary class="flex cursor-pointer items-center justify-between gap-3">
      <h2 id="create-title" class="h2">New sandbox</h2>
      <span class="hint">{open ? 'Hide the form' : 'Show the form'}</span>
    </summary>

    <form class="mt-4 space-y-4" onsubmit={submit}>
      <p class="hint">
        Leave a field empty to take the server's default. Network access, published ports and extra folders may ask for your
        approval in a dialog.
      </p>

      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <label class="label" for="new-name">Name</label>
          <input id="new-name" class="input" placeholder="chosen for you" autocomplete="off" bind:value={form.name} />
        </div>
        <div>
          <label class="label" for="new-image">Image</label>
          <input id="new-image" class="input" list="new-images" placeholder="for example python:3.12-slim" autocomplete="off" bind:value={form.image} />
          <datalist id="new-images">
            {#each refs as ref (ref)}<option value={ref}></option>{/each}
          </datalist>
        </div>
        <div>
          <label class="label" for="new-backend">Backend</label>
          <select id="new-backend" class="input" bind:value={form.backend}>
            <option value="">server default{d?.defaults?.backend ? ` (${d.defaults.backend})` : ''}</option>
            {#each working as b (b.backend)}<option value={b.backend}>{b.backend}</option>{/each}
          </select>
        </div>
        <div>
          <label class="label" for="new-network">Network</label>
          <select id="new-network" class="input" bind:value={form.network}>
            <option value="">server default{d?.defaults?.network ? ` (${d.defaults.network})` : ''}</option>
            {#each networks as n (n)}<option value={n}>{n}</option>{/each}
          </select>
        </div>
        <div>
          <label class="label" for="new-profile">Preset</label>
          <select id="new-profile" class="input" bind:value={form.profile}>
            <option value="">none</option>
            {#each presets as p (p)}<option value={p}>{p}</option>{/each}
          </select>
        </div>
        <div>
          <label class="label" for="new-workdir">Working folder</label>
          <input id="new-workdir" class="input" placeholder={d?.defaults?.workdir || '/workspace'} autocomplete="off" bind:value={form.workdir} />
        </div>
        <div>
          <label class="label" for="new-cpus">CPUs</label>
          <input id="new-cpus" class="input" inputmode="decimal" placeholder={hintFor('cpus', 'max_cpus')} bind:value={form.cpus} />
        </div>
        <div>
          <label class="label" for="new-memory">Memory (MiB)</label>
          <input id="new-memory" class="input" inputmode="numeric" placeholder={hintFor('memory_mb', 'max_memory_mb')} bind:value={form.memory_mb} />
        </div>
        <div>
          <label class="label" for="new-disk">Disk (MiB)</label>
          <input id="new-disk" class="input" inputmode="numeric" placeholder={hintFor('disk_mb', 'max_disk_mb')} bind:value={form.disk_mb} />
        </div>
        <div>
          <label class="label" for="new-pids">Processes</label>
          <input id="new-pids" class="input" inputmode="numeric" placeholder={hintFor('pids', 'max_pids')} bind:value={form.pids} />
        </div>
        <div>
          <label class="label" for="new-ttl">Lifetime (seconds)</label>
          <input id="new-ttl" class="input" inputmode="numeric" placeholder={hintFor('ttl_seconds', 'max_ttl_seconds') || 'until destroyed'} bind:value={form.ttl_seconds} />
        </div>
        <div>
          <label class="label" for="new-ports">Published ports</label>
          <input id="new-ports" class="input" placeholder="8080:80, 5432" autocomplete="off" bind:value={form.ports} />
        </div>
      </div>

      <div>
        <label class="label" for="new-env">Environment (one NAME=value per line)</label>
        <textarea id="new-env" class="textarea" rows="3" spellcheck="false" placeholder="TZ=Europe/Vienna" bind:value={form.env}></textarea>
        <p class="hint mt-1">Do not put real secrets here: the names are listed with the sandbox.</p>
      </div>

      {#if folders.length}
        <fieldset class="space-y-2">
          <legend class="label">Extra folders</legend>
          {#each folders as [name, m] (name)}
            <label class="flex items-center gap-2">
              <input type="checkbox" value={name} bind:group={mounts} />
              <span class="font-medium">{name}</span>
              <span class="mono break-all">{m.guest} <span class="hint">({m.mode})</span></span>
            </label>
          {/each}
        </fieldset>
      {/if}

      <label class="flex items-center gap-2">
        <input type="checkbox" bind:checked={form.start} />
        Start it right away
      </label>

      {#if problem}<p role="alert" class="text-red-700 dark:text-red-300">{problem}</p>{/if}
      <button class="btn btn-primary" type="submit" disabled={creating}><Plus size={16} /> Create sandbox</button>
    </form>
  </details>
  <Result result={shown} />
</section>
