<script>
  // Find files by name, or search the text inside them. The folder to search is the one open in the browser unless another is typed.
  import Search from '@lucide/svelte/icons/search';
  import Folder from '@lucide/svelte/icons/folder';
  import FileText from '@lucide/svelte/icons/file-text';
  import Result from '../Result.svelte';
  import { run, sandboxArg } from '../../lib/state.svelte.js';
  import { numberOrNone } from '../../lib/format.js';
  import { parseHits } from '../../lib/files.js';

  let { dir = '', onopen, onenter } = $props();

  const uid = $props.id();

  let mode = $state('find'); // 'find' (file names) or 'grep' (text inside files)
  let pattern = $state('');
  let where = $state('');
  let glob = $state('');
  let regex = $state(false);
  let matchCase = $state(false);
  let limit = $state('');
  let problem = $state('');
  let busy = $state(false);
  let answer = $state(null);
  let found = $state(null);

  async function submit(event) {
    event.preventDefault();
    problem = '';
    if (!pattern) {
      problem = 'Type what to look for.';
      return;
    }
    const cap = numberOrNone(limit);
    if (cap !== undefined && (!Number.isInteger(cap) || cap < 1)) {
      problem = 'The result limit must be a whole number above zero.';
      return;
    }
    const args = { pattern, ...sandboxArg() };
    const folder = where.trim() || dir;
    if (folder) args.path = folder;
    if (mode === 'find') {
      if (cap) args.max_results = cap;
    } else {
      if (glob.trim()) args.file_glob = glob.trim();
      if (regex) args.regex = true;
      if (matchCase) args.case_sensitive = true;
      if (cap) args.max_matches = cap;
    }
    busy = true;
    answer = null;
    found = null;
    const asked = mode;
    const result = await run(mode === 'find' ? 'files.find' : 'files.grep', args);
    busy = false;
    answer = result;
    if (result.ok) found = { mode: asked, ...parseHits(result.data, asked) };
  }
</script>

<form class="space-y-3" onsubmit={submit}>
  <fieldset class="flex flex-wrap gap-x-6 gap-y-2">
    <legend class="label">Look in</legend>
    <label class="flex items-center gap-2"><input type="radio" value="find" bind:group={mode} /> File and folder names</label>
    <label class="flex items-center gap-2"><input type="radio" value="grep" bind:group={mode} /> Text inside files</label>
  </fieldset>
  <div class="grid gap-3 sm:grid-cols-2">
    <div>
      <label class="label" for="{uid}-pattern">{mode === 'find' ? 'Name (a part of it, or a pattern such as *.py)' : 'Text to look for'}</label>
      <input id="{uid}-pattern" class="input" autocomplete="off" spellcheck="false" bind:value={pattern} />
    </div>
    <div>
      <label class="label" for="{uid}-where">In folder</label>
      <input id="{uid}-where" class="input" autocomplete="off" spellcheck="false" placeholder={dir || 'the working folder'} bind:value={where} />
    </div>
  </div>
  {#if mode === 'grep'}
    <div class="grid gap-3 sm:grid-cols-2">
      <div>
        <label class="label" for="{uid}-glob">Only files named like</label>
        <input id="{uid}-glob" class="input" autocomplete="off" spellcheck="false" placeholder="*.py" bind:value={glob} />
      </div>
      <div class="flex flex-wrap items-end gap-x-6 gap-y-2 sm:h-full sm:pb-2">
        <label class="flex items-center gap-2"><input type="checkbox" bind:checked={regex} /> Regular expression</label>
        <label class="flex items-center gap-2"><input type="checkbox" bind:checked={matchCase} /> Match case</label>
      </div>
    </div>
  {/if}
  <div class="w-48">
    <label class="label" for="{uid}-limit">Most results</label>
    <input id="{uid}-limit" class="input" inputmode="numeric" placeholder="server default" bind:value={limit} />
  </div>
  {#if problem}<p role="alert" class="text-red-700 dark:text-red-300">{problem}</p>{/if}
  <button class="btn btn-primary" type="submit" disabled={busy}><Search size={16} /> {busy ? 'Searching…' : 'Search'}</button>
</form>

<div class="mt-4 space-y-2" aria-live="polite">
  <Result result={answer && !answer.ok ? answer : null} />
  {#if found}
    {#if found.hits.length}
      <p class="hint">{found.hits.length} result{found.hits.length === 1 ? '' : 's'}</p>
      <ul class="list" aria-label="Search results">
        {#each found.hits as hit, i (i)}
          <li class="px-3 py-2">
            <button
              type="button"
              class="-ml-2 flex min-h-9 max-w-full items-center gap-2 rounded-md px-2 text-left font-medium hover:bg-slate-200/60 dark:hover:bg-slate-800"
              onclick={() => (hit.dir ? onenter(hit.path) : onopen(hit.path))}
            >
              {#if hit.dir}<Folder size={16} class="shrink-0 text-indigo-600 dark:text-indigo-400" />{:else}<FileText size={16} class="shrink-0 text-slate-500" />{/if}
              <span class="mono break-all">{hit.path}{hit.dir ? '/' : ''}</span>
            </button>
            {#if hit.line}<p class="hint mono mt-1 break-words">line {hit.line}: {hit.text}</p>{/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="hint">Nothing found.</p>
    {/if}
    {#each found.notes as note, i (i)}<p class="hint break-words">{note}</p>{/each}
  {/if}
</div>
