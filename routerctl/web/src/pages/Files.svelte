<script>
  // Files: browse a sandbox's folders, open, edit and save its files, make, move, copy and delete things, search by name or by
  // text, and copy between sandboxes. The sandbox server answers in plain text; lib/files.js reads that text.
  import { tick, untrack } from 'svelte';
  import ArrowUp from '@lucide/svelte/icons/arrow-up';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import FilePlus from '@lucide/svelte/icons/file-plus';
  import FolderPlus from '@lucide/svelte/icons/folder-plus';
  import ListTree from '@lucide/svelte/icons/list-tree';
  import Result from '../components/Result.svelte';
  import SandboxPicker from '../components/SandboxPicker.svelte';
  import EntryRow from '../components/files/EntryRow.svelte';
  import NewItem from '../components/files/NewItem.svelte';
  import Viewer from '../components/files/Viewer.svelte';
  import Search from '../components/files/Search.svelte';
  import Transfer from '../components/files/Transfer.svelte';
  import { app, run, sandboxArg } from '../lib/state.svelte.js';
  import { crumbs, parentPath, parseListing } from '../lib/files.js';

  let listing = $state(null); // parsed folder listing: { path, count, entries, notes }
  let problem = $state(null); // a failed Result, when the folder could not be listed
  let loading = $state(false);
  let goTo = $state('');
  let making = $state(''); // '', 'file' or 'folder': which "new" form is open
  let outcome = $state(null); // what the last change answered
  let openPath = $state(''); // the file in the viewer
  let treeOn = $state(false);
  let tree = $state(null);
  let viewerBox = $state();
  let ticket = 0; // the newest listing request: an older answer arriving late is ignored

  const dir = $derived(listing?.path ?? '');
  const here = $derived(dir ? crumbs(dir) : []);

  /** Show the folder at `path` ('' = the sandbox's working folder). Returns whether it worked. */
  async function list(path, quiet = false) {
    const mine = ++ticket;
    loading = true;
    const args = { details: true, ...sandboxArg() };
    if (path) args.path = path;
    const result = await run('files.ls', args);
    if (mine !== ticket) return false;
    loading = false;
    const parsed = result.ok ? parseListing(result.data) : null;
    if (!parsed) {
      if (!quiet) {
        problem = result.ok
          ? { ok: false, message: 'The server answered with something that is not a folder listing.', hint: String(result.data ?? '').slice(0, 200), notes: [] }
          : result;
      }
      return false;
    }
    problem = null;
    listing = parsed;
    goTo = parsed.path;
    if (treeOn) loadTree(parsed.path);
    return true;
  }

  const reload = () => list(listing?.path ?? '');

  async function loadTree(path) {
    tree = await run('files.tree', { path, max_depth: 3, ...sandboxArg() });
  }
  function toggleTree() {
    treeOn = !treeOn;
    tree = null;
    if (treeOn && dir) loadTree(dir);
  }

  // The sandbox (or the profile, which remounts the page) changed: start again from its working folder.
  $effect(() => {
    app.sandbox;
    untrack(() => {
      listing = null;
      problem = null;
      outcome = null;
      making = '';
      openPath = '';
      treeOn = false;
      tree = null;
      list('');
    });
  });

  async function show(path) {
    openPath = path;
    await tick();
    viewerBox?.scrollIntoView?.({ block: 'start' });
  }

  async function openEntry(entry, path) {
    if (entry.kind === 'dir') {
      list(path);
      return;
    }
    // A link may point at a folder: try that quietly, and read it as a file when it does not.
    if (entry.kind === 'link' && (await list(path, true))) return;
    show(path);
  }

  async function changed(result, gone = '') {
    outcome = result;
    if (gone && (openPath === gone || openPath.startsWith(`${gone}/`))) openPath = '';
    await reload();
  }

  async function made(result, path) {
    const kind = making;
    outcome = result;
    making = '';
    await reload();
    if (kind === 'file') show(path); // a file just made is opened, ready to be filled in
  }

  function go(event) {
    event.preventDefault();
    list(goTo.trim());
  }
</script>

<div class="space-y-6">
  <div>
    <h1 class="h1">Files</h1>
    <p class="hint mt-1">Look through a sandbox's folders, read and edit its files, search them, and copy files between sandboxes.</p>
  </div>

  <section class="card space-y-4" aria-labelledby="browse-title">
    <h2 id="browse-title" class="h2">Folder</h2>
    <div class="grid gap-3 sm:grid-cols-[minmax(0,16rem)_1fr]">
      <SandboxPicker id="files-sandbox" />
      <form class="flex items-end gap-2" onsubmit={go}>
        <div class="min-w-0 flex-1">
          <label class="label" for="files-go">Go to folder</label>
          <input id="files-go" class="input mono" autocomplete="off" spellcheck="false" placeholder="/workspace" bind:value={goTo} />
        </div>
        <button class="btn" type="submit" disabled={loading}>Go</button>
      </form>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <button class="btn" type="button" aria-label="Up one folder" disabled={!dir || dir === '/'} onclick={() => list(parentPath(dir))}>
        <ArrowUp size={16} /> Up
      </button>
      <button class="btn" type="button" onclick={reload} disabled={loading}>
        <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
      </button>
      <button class="btn" type="button" aria-expanded={making === 'file'} disabled={!dir} onclick={() => (making = making === 'file' ? '' : 'file')}>
        <FilePlus size={16} /> New file
      </button>
      <button class="btn" type="button" aria-expanded={making === 'folder'} disabled={!dir} onclick={() => (making = making === 'folder' ? '' : 'folder')}>
        <FolderPlus size={16} /> New folder
      </button>
      <button class="btn" type="button" aria-pressed={treeOn} disabled={!dir} onclick={toggleTree}>
        <ListTree size={16} /> Tree
      </button>
    </div>

    {#if here.length || dir}
      <nav aria-label="Folder path" class="mono flex flex-wrap items-center gap-x-0.5">
        <button type="button" class="inline-flex h-9 items-center rounded-md px-2 hover:bg-slate-200/60 dark:hover:bg-slate-800" onclick={() => list('/')}>/</button>
        {#each here as part, i (part.path)}
          <button
            type="button"
            class="inline-flex h-9 items-center rounded-md px-2 hover:bg-slate-200/60 dark:hover:bg-slate-800"
            aria-current={i === here.length - 1 ? 'location' : undefined}
            onclick={() => list(part.path)}>{part.name}</button
          >{#if i < here.length - 1}<span class="text-slate-400" aria-hidden="true">/</span>{/if}
        {/each}
      </nav>
    {/if}

    {#if making}
      <NewItem kind={making} {dir} onmade={made} oncancel={() => (making = '')} />
    {/if}

    {#if loading && !listing}
      <p class="hint">Loading…</p>
    {:else if listing}
      {#if listing.entries.length}
        <ul class="list" aria-label="Contents of {listing.path}">
          {#each listing.entries as entry (entry.kind + entry.name)}
            <EntryRow {entry} {dir} onopen={openEntry} onchanged={changed} />
          {/each}
        </ul>
      {:else}
        <p class="hint">This folder is empty.</p>
      {/if}
      {#each listing.notes as note, i (i)}<p class="hint break-words">{note}</p>{/each}
    {/if}
    <Result result={problem} />
    <div aria-live="polite"><Result result={outcome ? { ...outcome, data: null } : null} /></div>

    {#if treeOn}
      <div class="space-y-2">
        <h3 class="label">Tree of {dir}</h3>
        {#if tree}<Result result={tree} />{:else}<p class="hint">Loading…</p>{/if}
      </div>
    {/if}
  </section>

  {#if openPath}
    <section class="card scroll-mt-16" aria-label="Open file" bind:this={viewerBox}>
      {#key openPath + app.sandbox}
        <Viewer path={openPath} onclose={() => (openPath = '')} onsaved={reload} />
      {/key}
    </section>
  {/if}

  <section class="card space-y-3" aria-labelledby="search-title">
    <h2 id="search-title" class="h2">Search</h2>
    <Search {dir} onopen={show} onenter={(path) => list(path)} />
  </section>

  <section class="card space-y-3" aria-labelledby="transfer-title">
    <h2 id="transfer-title" class="h2">Copy between sandboxes</h2>
    <Transfer />
  </section>
</div>
