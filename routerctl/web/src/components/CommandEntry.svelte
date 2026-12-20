<script>
  // One finished command on the Terminal page: what was run and where, how it ended, and what it printed.
  import RotateCcw from '@lucide/svelte/icons/rotate-ccw';
  import Result from './Result.svelte';

  let { entry, onreuse = () => {} } = $props();

  const r = $derived(entry.result);
  const out = $derived(r.ok && r.data && typeof r.data === 'object' ? r.data : null);
  const where = $derived(entry.sandbox || 'default sandbox');
</script>

<article class="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
  <div class="flex flex-wrap items-start justify-between gap-2">
    <p class="mono min-w-0 font-medium break-all">$ {entry.command}</p>
    <button class="btn max-sm:self-start" onclick={() => onreuse(entry)}><RotateCcw size={16} /> Use again</button>
  </div>
  <div class="flex flex-wrap items-center gap-2">
    {#if out}
      <span class="badge {r.exit_code === 0 ? 'badge-ok' : 'badge-bad'}">exit {r.exit_code}</span>
      {#if out.timed_out}<span class="badge badge-warn">timed out</span>{/if}
      {#if out.killed}<span class="badge badge-bad">killed</span>{/if}
      {#if out.signal_name}<span class="badge badge-bad">{out.signal_name}</span>{/if}
      {#if typeof out.duration === 'number'}<span class="badge badge-neutral">{out.duration.toFixed(2)} s</span>{/if}
    {:else}
      <span class="badge badge-bad">not run</span>
    {/if}
    <span class="hint">
      {where}{entry.session ? ` · session ${entry.session}` : ''}{entry.cwd ? ` · ${entry.cwd}` : ''} · {entry.at.toLocaleTimeString()}
    </span>
  </div>
  {#if out}
    {#if out.stdout}<pre class="max-h-[28rem] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{out.stdout}</pre>{/if}
    {#if out.stderr}<pre class="max-h-[28rem] overflow-auto rounded-md bg-red-50 p-3 break-words whitespace-pre-wrap text-red-900 dark:bg-red-950 dark:text-red-200">{out.stderr}</pre>{/if}
    {#if !out.stdout && !out.stderr}<p class="hint">No output.</p>{/if}
    {#each out.notes ?? [] as note, i (i)}<p class="hint break-words">{note}</p>{/each}
  {:else}
    <Result result={r} />
  {/if}
</article>
