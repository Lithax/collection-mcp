<script>
  // One controller Result: a failure with its hint, or the message, the data and the notes that came with it.
  import CircleAlert from '@lucide/svelte/icons/circle-alert';
  import Data from './Data.svelte';

  let { result = null, empty = 'Nothing to show.' } = $props();
</script>

{#if result}
  {#if !result.ok}
    <div
      role="alert"
      class="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 p-3 text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
    >
      <CircleAlert size={16} class="mt-0.5 shrink-0" />
      <div class="min-w-0">
        <p class="font-medium break-words">{result.message}</p>
        {#if result.hint}<p class="mt-1 text-xs break-words opacity-80">{result.hint}</p>{/if}
      </div>
    </div>
  {:else}
    {#if result.message}<p class="break-words">{result.message}</p>{/if}
    {#if result.data !== null && result.data !== undefined}<Data data={result.data} {empty} />{/if}
  {/if}
  {#each result.notes ?? [] as note, i (i)}
    <p class="hint mt-2 break-words">{note}</p>
  {/each}
{/if}
