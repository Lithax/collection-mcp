<script>
  // A line above a picker when the router has not read every server yet: the tools of those servers are not in the suggestions
  // (reading them starts the servers, so it only happens on request). Anything can still be typed.
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';

  let { unread = 0, reading = false, what = 'suggestions', onread = () => {} } = $props();
</script>

{#if unread > 0}
  <div class="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2">
    <p class="hint">
      {unread} {unread === 1 ? 'server has' : 'servers have'} not been read by the router yet, so their tools are missing from the {what}.
      You can still type any pattern.
    </p>
    <button class="btn h-8" type="button" onclick={onread} disabled={reading}>
      <RefreshCw size={14} class={reading ? 'animate-spin' : ''} /> Read them now
    </button>
  </div>
{/if}
