<script>
  // A new file (with its first contents) or a new folder, named relative to the folder being browsed. A file never replaces
  // one that is already there: that is an error the person sees, not a silent overwrite.
  import FilePlus from '@lucide/svelte/icons/file-plus';
  import FolderPlus from '@lucide/svelte/icons/folder-plus';
  import Result from '../Result.svelte';
  import { run, sandboxArg } from '../../lib/state.svelte.js';
  import { joinPath } from '../../lib/files.js';

  let { kind, dir, onmade, oncancel } = $props(); // kind: 'file' or 'folder'

  const uid = $props.id();

  let name = $state('');
  let content = $state('');
  let problem = $state('');
  let failure = $state(null);
  let busy = $state(false);

  async function submit(event) {
    event.preventDefault();
    problem = '';
    failure = null;
    const given = name.trim();
    if (!given) {
      problem = kind === 'file' ? 'Give the file a name.' : 'Give the folder a name.';
      return;
    }
    const path = joinPath(dir, given);
    busy = true;
    const result =
      kind === 'file'
        ? await run('files.write', { path, content, overwrite: false, ...sandboxArg() })
        : await run('files.mkdir', { path, ...sandboxArg() });
    busy = false;
    if (result.ok) onmade(result, path);
    else failure = result;
  }
</script>

<form class="space-y-3 rounded-lg border border-slate-200 p-3 dark:border-slate-800" onsubmit={submit}>
  <div>
    <label class="label" for="{uid}-name">{kind === 'file' ? 'New file' : 'New folder'}: name, inside {dir || 'the working folder'}</label>
    <input
      id="{uid}-name"
      class="input"
      autocomplete="off"
      spellcheck="false"
      placeholder={kind === 'file' ? 'notes.txt or sub/notes.txt' : 'reports'}
      bind:value={name}
    />
  </div>
  {#if kind === 'file'}
    <div>
      <label class="label" for="{uid}-content">First contents (may be empty)</label>
      <textarea id="{uid}-content" class="textarea" rows="4" spellcheck="false" bind:value={content}></textarea>
    </div>
  {/if}
  {#if problem}<p role="alert" class="text-red-700 dark:text-red-300">{problem}</p>{/if}
  <Result result={failure} />
  <div class="flex flex-wrap gap-2">
    <button class="btn btn-primary" type="submit" disabled={busy}>
      {#if kind === 'file'}<FilePlus size={16} />{:else}<FolderPlus size={16} />{/if}
      Create
    </button>
    <button class="btn" type="button" onclick={oncancel}>Cancel</button>
  </div>
</form>
