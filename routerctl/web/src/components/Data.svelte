<script>
  // Shows whatever a controller returned, by its shape: text as a block, a list of records as a table, a record as rows.
  import { cell, columns, isRows, label } from '../lib/format.js';

  let { data, empty = 'Nothing to show.' } = $props();

  const rows = $derived(isRows(data));
  const cols = $derived(rows ? columns(data) : []);
</script>

{#if data === null || data === undefined}
  <!-- nothing -->
{:else if typeof data === 'string'}
  {#if data === ''}
    <p class="hint">{empty}</p>
  {:else}
    <pre class="max-h-[28rem] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{data}</pre>
  {/if}
{:else if Array.isArray(data) && data.length === 0}
  <p class="hint">{empty}</p>
{:else if rows}
  <div class="table-wrap">
    <table class="tbl">
      <thead>
        <tr>
          {#each cols as col (col)}<th>{label(col)}</th>{/each}
        </tr>
      </thead>
      <tbody>
        {#each data as row, i (i)}
          <tr>
            {#each cols as col (col)}
              <td class={typeof row[col] === 'object' && row[col] !== null ? 'mono' : ''}>{cell(row[col])}</td>
            {/each}
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
{:else if Array.isArray(data)}
  <ul class="list-disc space-y-1 pl-5">
    {#each data as item, i (i)}<li class="break-words">{cell(item)}</li>{/each}
  </ul>
{:else if typeof data === 'object'}
  <dl class="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2">
    {#each Object.entries(data) as [key, value] (key)}
      <dt class="hint pt-0.5">{label(key)}</dt>
      <dd class="min-w-0 break-words {typeof value === 'object' && value !== null ? 'mono' : ''}">{cell(value)}</dd>
    {/each}
  </dl>
{:else}
  <span class="mono">{String(data)}</span>
{/if}
