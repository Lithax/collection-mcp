<script>
  // One open file: read it (a long file arrives in parts), edit and save it, add to its end, replace text in it, and look at
  // its details. Saving needs the whole file: writing a part would cut off the rest.
  import { onMount } from 'svelte';
  import X from '@lucide/svelte/icons/x';
  import Pencil from '@lucide/svelte/icons/pencil';
  import Save from '@lucide/svelte/icons/save';
  import Info from '@lucide/svelte/icons/info';
  import ChevronsDown from '@lucide/svelte/icons/chevrons-down';
  import Result from '../Result.svelte';
  import Data from '../Data.svelte';
  import { run, sandboxArg } from '../../lib/state.svelte.js';
  import { splitTruncation } from '../../lib/files.js';

  let { path, onclose, onsaved } = $props();

  const uid = $props.id();
  const name = $derived(path.split('/').filter(Boolean).pop() ?? path);

  let text = $state('');
  let next = $state(null); // the line the next part starts at; null once the whole file is here
  let why = $state('');
  let loading = $state(true);
  let failure = $state(null);
  let editing = $state(false);
  let draft = $state('');
  let saving = $state(false);
  let saved = $state('');
  let details = $state(null);
  let addition = $state('');
  let find = $state('');
  let replacement = $state('');
  let every = $state(false);
  let replaced = $state(null);
  let problem = $state('');

  const whole = $derived(next === null);
  const lines = $derived(text === '' ? 0 : text.split('\n').length - (text.endsWith('\n') ? 1 : 0));
  const info = $derived.by(() => {
    if (!details?.ok || typeof details.data !== 'string') return null;
    try {
      return JSON.parse(details.data);
    } catch {
      return null;
    }
  });

  async function load(from = 0) {
    loading = true;
    const args = { path, ...sandboxArg() };
    if (from) args.start_line = from;
    const result = await run('files.read', args);
    loading = false;
    if (!result.ok) {
      failure = result;
      return;
    }
    failure = null;
    const part = splitTruncation(result.data);
    text = from ? text + part.text : part.text;
    next = part.next;
    why = part.reason;
  }

  async function reload() {
    text = '';
    next = null;
    await load();
  }

  onMount(load);

  function edit() {
    draft = text;
    saved = '';
    editing = true;
  }

  async function save() {
    saving = true;
    const result = await run('files.write', { path, content: draft, overwrite: true, ...sandboxArg() });
    saving = false;
    if (!result.ok) {
      failure = result;
      return;
    }
    failure = null;
    text = draft;
    editing = false;
    saved = result.message || 'Saved.';
    onsaved();
  }

  async function append(event) {
    event.preventDefault();
    if (!addition) {
      problem = 'Type the text to add first.';
      return;
    }
    problem = '';
    const result = await run('files.append', { path, content: addition, ...sandboxArg() });
    if (!result.ok) {
      failure = result;
      return;
    }
    addition = '';
    saved = result.message || 'Added.';
    await reload();
    onsaved();
  }

  async function replaceText(dry) {
    if (!find) {
      problem = 'Type the text to find first.';
      return;
    }
    problem = '';
    const result = await run('files.edit', { path, old: find, new: replacement, replace_all: every, dry_run: dry, ...sandboxArg() });
    replaced = result;
    if (result.ok && !dry) {
      await reload();
      onsaved();
    }
  }

  async function inspect() {
    details = await run('files.stat', { path, include_hash: true, ...sandboxArg() });
  }
</script>

<div class="space-y-4">
  <div class="flex items-start justify-between gap-3">
    <div class="min-w-0">
      <h2 class="h2 break-all">{name}</h2>
      <p class="hint mono break-all">{path}</p>
    </div>
    <button class="btn shrink-0" type="button" onclick={onclose} aria-label="Close {name}"><X size={16} /> Close</button>
  </div>

  {#if failure}
    <Result result={failure} />
  {:else if loading && !text}
    <p class="hint">Reading…</p>
  {:else if editing}
    <div>
      <label class="label" for="{uid}-draft">Contents of {name}</label>
      <textarea id="{uid}-draft" class="textarea" rows="16" spellcheck="false" bind:value={draft}></textarea>
    </div>
    <div class="flex flex-wrap gap-2">
      <button class="btn btn-primary" type="button" onclick={save} disabled={saving}>
        <Save size={16} /> {saving ? 'Saving…' : 'Save'}
      </button>
      <button class="btn" type="button" onclick={() => (editing = false)}>Discard changes</button>
    </div>
  {:else}
    {#if text === '' && whole}
      <p class="hint">The file is empty.</p>
    {:else}
      <pre
        aria-label="Contents of {name}"
        class="max-h-[32rem] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{text}</pre>
    {/if}
    <div class="flex flex-wrap items-center gap-2">
      <button class="btn" type="button" onclick={edit} disabled={!whole}><Pencil size={16} /> Edit</button>
      {#if !whole}
        <button class="btn" type="button" onclick={() => load(next)} disabled={loading}>
          <ChevronsDown size={16} /> {loading ? 'Reading…' : `Read more (from line ${next})`}
        </button>
      {/if}
      <button class="btn" type="button" onclick={inspect}><Info size={16} /> Details</button>
      <span class="hint">{lines} line{lines === 1 ? '' : 's'}{whole ? '' : ' so far'}</span>
    </div>
    {#if !whole}
      <p class="hint">Cut at {why}. Read the rest to edit the file, or replace text in it without reading it all.</p>
    {/if}
  {/if}

  {#if saved}<p class="text-emerald-700 dark:text-emerald-300" aria-live="polite">{saved}</p>{/if}

  {#if details}
    <div class="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      {#if info}<Data data={info} />{:else}<Result result={details} />{/if}
    </div>
  {/if}

  <details>
    <summary class="hint cursor-pointer">Add to the end</summary>
    <form class="mt-2 space-y-3" onsubmit={append}>
      <div>
        <label class="label" for="{uid}-add">Text to add</label>
        <textarea id="{uid}-add" class="textarea" rows="3" spellcheck="false" bind:value={addition}></textarea>
      </div>
      <button class="btn" type="submit">Add</button>
    </form>
  </details>

  <details>
    <summary class="hint cursor-pointer">Replace text</summary>
    <form
      class="mt-2 space-y-3"
      onsubmit={(event) => {
        event.preventDefault();
        replaceText(false);
      }}
    >
      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label class="label" for="{uid}-find">Text to find (it must match exactly once, unless every match is replaced)</label>
          <textarea id="{uid}-find" class="textarea" rows="2" spellcheck="false" bind:value={find}></textarea>
        </div>
        <div>
          <label class="label" for="{uid}-with">Replace with</label>
          <textarea id="{uid}-with" class="textarea" rows="2" spellcheck="false" bind:value={replacement}></textarea>
        </div>
      </div>
      <label class="flex items-center gap-2"><input type="checkbox" bind:checked={every} /> Replace every match</label>
      <div class="flex flex-wrap gap-2">
        <button class="btn" type="button" onclick={() => replaceText(true)}>Preview</button>
        <button class="btn btn-primary" type="submit">Replace</button>
      </div>
    </form>
    {#if replaced}
      <div class="mt-3" aria-live="polite"><Result result={replaced} /></div>
    {/if}
  </details>

  {#if problem}<p role="alert" class="text-red-700 dark:text-red-300">{problem}</p>{/if}
</div>
