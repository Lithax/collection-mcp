<script>
  // Sandboxes: the ones this token owns (start, stop, extend, destroy, open in the Terminal), a form for a new one, the
  // images, what the server allows, and the defaults of the chat handle.
  import { onMount } from 'svelte';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import Play from '@lucide/svelte/icons/play';
  import Square from '@lucide/svelte/icons/square';
  import Clock from '@lucide/svelte/icons/clock';
  import Terminal from '@lucide/svelte/icons/terminal';
  import Trash from '@lucide/svelte/icons/trash';
  import Pencil from '@lucide/svelte/icons/pencil';
  import Result from '../components/Result.svelte';
  import CreateForm from '../components/sandboxes/CreateForm.svelte';
  import EditDialog from '../components/sandboxes/EditDialog.svelte';
  import Images from '../components/sandboxes/Images.svelte';
  import Limits from '../components/sandboxes/Limits.svelte';
  import ChatDefaults from '../components/sandboxes/ChatDefaults.svelte';
  import { app, run } from '../lib/state.svelte.js';
  import { cell, mib, span } from '../lib/format.js';

  const EXTENSIONS = [
    [900, '15 minutes'],
    [3600, '1 hour'],
    [14400, '4 hours'],
    [86400, '1 day'],
  ];

  let boxes = $state(null);
  let loading = $state(true);
  let limits = $state(null);
  let images = $state(null);
  let outcome = $state(null); // what the last start, stop, extend or destroy answered
  let destroying = $state(''); // a sandbox whose destruction waits for a second click
  let extending = $state(''); // the sandbox whose extension form is open
  let extendBy = $state(3600);
  let editDialog = $state({ open: false, box: null }); // the sandbox whose limits are being edited

  const rows = $derived(boxes?.ok && Array.isArray(boxes.data) ? boxes.data : []);
  const names = $derived(rows.map((b) => b.name));
  const working = $derived(
    (limits?.ok && Array.isArray(limits.data?.backends) ? limits.data.backends : []).filter((b) => b.enabled).map((b) => b.backend),
  );
  const statusOf = (b) => b.runtime_state || b.state || '?';
  const tone = (status) => (status === 'running' ? 'badge-ok' : status === 'stopped' ? 'badge-neutral' : 'badge-warn');
  const resources = (b) =>
    [
      b.cpus != null ? `${b.cpus} CPU` : '',
      b.memory_mb != null ? `${mib(b.memory_mb)} memory` : '',
      b.disk_mb != null ? `${mib(b.disk_mb)} disk` : '',
      b.pids != null ? `${b.pids} processes` : '',
    ]
      .filter(Boolean)
      .join(' · ');

  async function load() {
    loading = true;
    boxes = await run('sandboxes.list');
    loading = false;
  }
  onMount(() => {
    load();
    run('sandboxes.backends').then((r) => (limits = r));
  });

  async function act(op, args) {
    outcome = await run(op, args);
    await load();
  }
  async function destroy(name) {
    if (destroying !== name) {
      destroying = name;
      return;
    }
    destroying = '';
    await act('sandboxes.destroy', { name });
  }
  async function extend(event, name) {
    event.preventDefault();
    extending = '';
    await act('sandboxes.extend', { name, seconds: Number(extendBy) });
  }
  async function edited(r) {
    outcome = r;
    await load();
  }
  function openInTerminal(name) {
    app.sandbox = name;
    location.hash = '#terminal';
  }
</script>

<div class="space-y-6">
  <div class="flex items-center justify-between gap-3">
    <div>
      <h1 class="h1">Sandboxes</h1>
      <p class="hint mt-1">Disposable Linux machines for running commands and keeping files, and what the server allows.</p>
    </div>
    <button class="btn" onclick={load} disabled={loading}>
      <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
    </button>
  </div>

  <section class="card space-y-3" aria-labelledby="boxes-title">
    <h2 id="boxes-title" class="h2">Your sandboxes</h2>
    {#if loading && !boxes}
      <p class="hint">Loading…</p>
    {:else if rows.length}
      <ul class="list">
        {#each rows as b (b.name)}
          <li class="list-row">
            <div class="min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">{b.name}</span>
                <span class="badge {tone(statusOf(b))}">{statusOf(b)}</span>
                {#if b.backend}<span class="badge badge-neutral">{b.backend}</span>{/if}
                {#if b.network}<span class="badge badge-neutral">network {b.network}</span>{/if}
                {#if b.profile}<span class="badge badge-neutral">preset {b.profile}</span>{/if}
              </div>
              <p class="hint break-words">
                <span class="mono">{b.image}</span>{resources(b) ? ` · ${resources(b)}` : ''}{b.workdir ? ` · in ${b.workdir}` : ''}
              </p>
              <p class="hint">{b.expires_in_seconds != null ? `Expires in ${span(b.expires_in_seconds)}` : 'No expiry'}</p>
              {#if b.mounts?.length}
                <p class="hint break-words">
                  Folders: {b.mounts.map((m) => `${m.guest} (${m.mode})`).join(', ')}
                </p>
              {/if}
              {#if b.ports?.length}<p class="hint break-words">Ports: {b.ports.map(cell).join(', ')}</p>{/if}
              {#if b.env_names?.length}<p class="hint break-words">Environment: {b.env_names.join(', ')}</p>{/if}

              {#if extending === b.name}
                <form class="flex flex-wrap items-end gap-2 pt-1" onsubmit={(e) => extend(e, b.name)}>
                  <div class="w-40">
                    <label class="label" for="extend-{b.name}">Extend by</label>
                    <select id="extend-{b.name}" class="input" bind:value={extendBy}>
                      {#each EXTENSIONS as [seconds, text] (seconds)}<option value={seconds}>{text}</option>{/each}
                    </select>
                  </div>
                  <button class="btn btn-primary" type="submit">Extend</button>
                  <button class="btn" type="button" onclick={() => (extending = '')}>Cancel</button>
                </form>
              {/if}
            </div>
            <div class="flex flex-wrap gap-2">
              <button class="btn" onclick={() => openInTerminal(b.name)}><Terminal size={16} /> Terminal</button>
              {#if statusOf(b) === 'running'}
                <button class="btn" onclick={() => act('sandboxes.stop', { name: b.name })}><Square size={16} /> Stop</button>
              {:else}
                <button class="btn" onclick={() => act('sandboxes.start', { name: b.name })}><Play size={16} /> Start</button>
              {/if}
              {#if b.expires_in_seconds != null}
                <button class="btn" onclick={() => (extending = extending === b.name ? '' : b.name)} aria-expanded={extending === b.name}>
                  <Clock size={16} /> Extend
                </button>
              {/if}
              <button class="btn" onclick={() => (editDialog = { open: true, box: b })}><Pencil size={16} /> Edit</button>
              <button class="btn btn-danger" onclick={() => destroy(b.name)}>
                <Trash size={16} />
                {destroying === b.name ? 'Really destroy?' : 'Destroy'}
              </button>
            </div>
          </li>
        {/each}
      </ul>
    {:else if boxes?.ok}
      <p class="hint">No sandboxes yet. Create one below.</p>
    {/if}
    <Result result={boxes && !boxes.ok ? boxes : null} />
    <Result result={outcome ? { ...outcome, data: null } : null} />
  </section>

  <EditDialog bind:open={editDialog.open} box={editDialog.box} {limits} onsaved={edited} />
  <CreateForm {limits} {images} oncreated={load} />
  <Images backends={working} onloaded={(r) => (images = r)} />
  <Limits {limits} />
  <ChatDefaults {names} />
</div>
