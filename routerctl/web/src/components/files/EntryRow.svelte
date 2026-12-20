<script>
  // One line of a folder listing and what can be done to it: open it, move or copy it, delete it. A change that worked is
  // reported to the page (onchanged), which reloads the listing; one that failed stays here so it can be corrected.
  import Folder from '@lucide/svelte/icons/folder';
  import FileText from '@lucide/svelte/icons/file-text';
  import Link from '@lucide/svelte/icons/link';
  import FolderInput from '@lucide/svelte/icons/folder-input';
  import Copy from '@lucide/svelte/icons/copy';
  import Trash from '@lucide/svelte/icons/trash';
  import Result from '../Result.svelte';
  import { run, sandboxArg } from '../../lib/state.svelte.js';
  import { joinPath, localTime } from '../../lib/files.js';

  let { entry, dir, onopen, onchanged } = $props();

  const uid = $props.id();
  const path = $derived(joinPath(dir, entry.name));
  const isDir = $derived(entry.kind === 'dir');
  const facts = $derived([entry.size, localTime(entry.modified)].filter(Boolean).join(' · '));

  let mode = $state(''); // '', 'move', 'copy', or 'delete' (armed: the next click deletes)
  let destination = $state('');
  let overwrite = $state(false);
  let failure = $state(null);
  let busy = $state(false);

  function begin(next) {
    mode = mode === next ? '' : next;
    failure = null;
    destination = path;
    overwrite = false;
  }

  async function transfer(event) {
    event.preventDefault();
    failure = null;
    const to = destination.trim();
    if (!to || to === path) {
      failure = { ok: false, message: `Give a different place to ${mode} it to.`, hint: '', notes: [] };
      return;
    }
    busy = true;
    const result = await run(mode === 'move' ? 'files.move' : 'files.copy', {
      source: path,
      destination: to,
      overwrite,
      ...sandboxArg(),
    });
    busy = false;
    if (!result.ok) {
      failure = result;
      return;
    }
    const was = mode;
    mode = '';
    onchanged(result, was === 'move' ? path : '');
  }

  async function remove() {
    if (mode !== 'delete') {
      begin('delete');
      return;
    }
    busy = true;
    const result = await run('files.delete', { path, recursive: isDir, ...sandboxArg() });
    busy = false;
    mode = '';
    if (result.ok) onchanged(result, path);
    else failure = result;
  }
</script>

<li>
  <div class="list-row">
    <div class="min-w-0 space-y-1">
      <button
        type="button"
        class="-ml-2 flex min-h-9 max-w-full items-center gap-2 rounded-md px-2 text-left font-medium hover:bg-slate-200/60 dark:hover:bg-slate-800"
        onclick={() => onopen(entry, path)}
      >
        {#if isDir}
          <Folder size={16} class="shrink-0 text-indigo-600 dark:text-indigo-400" />
        {:else if entry.kind === 'link'}
          <Link size={16} class="shrink-0 text-slate-500" />
        {:else}
          <FileText size={16} class="shrink-0 text-slate-500" />
        {/if}
        <span class="break-all">{entry.name}{isDir ? '/' : ''}</span>
      </button>
      {#if facts}<p class="hint">{facts}</p>{/if}
    </div>
    <div class="flex flex-wrap gap-2">
      <button class="btn" type="button" aria-label="Move {entry.name}" aria-expanded={mode === 'move'} onclick={() => begin('move')}>
        <FolderInput size={16} /> Move
      </button>
      <button class="btn" type="button" aria-label="Copy {entry.name}" aria-expanded={mode === 'copy'} onclick={() => begin('copy')}>
        <Copy size={16} /> Copy
      </button>
      <button class="btn btn-danger" type="button" aria-label="Delete {entry.name}" disabled={busy} onclick={remove}>
        <Trash size={16} />
        {mode === 'delete' ? (isDir ? 'Delete folder and contents?' : 'Really delete?') : 'Delete'}
      </button>
      {#if mode === 'delete'}
        <button class="btn" type="button" onclick={() => (mode = '')}>Cancel</button>
      {/if}
    </div>
  </div>

  {#if mode === 'move' || mode === 'copy'}
    <form class="space-y-3 px-3 pb-3" onsubmit={transfer}>
      <div>
        <label class="label" for="{uid}-to">{mode === 'move' ? 'Move' : 'Copy'} to (the full new path)</label>
        <input id="{uid}-to" class="input" autocomplete="off" spellcheck="false" bind:value={destination} />
      </div>
      <label class="flex items-center gap-2">
        <input type="checkbox" bind:checked={overwrite} /> Replace what is already there
      </label>
      <div class="flex flex-wrap gap-2">
        <button class="btn btn-primary" type="submit" disabled={busy}>{mode === 'move' ? 'Move' : 'Copy'}</button>
        <button class="btn" type="button" onclick={() => (mode = '')}>Cancel</button>
      </div>
    </form>
  {/if}
  {#if failure}
    <div class="px-3 pb-3"><Result result={failure} /></div>
  {/if}
</li>
