<script>
  // The router sometimes asks a person before it runs something risky. The request waits on the server until this
  // dialog is answered (or ten minutes pass); nothing on this page ever answers by itself.
  import ShieldAlert from '@lucide/svelte/icons/shield-alert';
  import { app, respond } from '../lib/state.svelte.js';

  const item = $derived(app.pending[0]);
  const others = $derived(app.pending.length - 1);
  let answering = $state(false);

  async function choose(approve) {
    answering = true;
    try {
      await respond(item.id, approve);
    } finally {
      answering = false;
    }
  }
</script>

{#if item}
  <div class="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
    <div
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="approval-title"
      class="card w-full max-w-lg shadow-xl"
    >
      <div class="flex items-start gap-3">
        <ShieldAlert size={20} class="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" />
        <div class="min-w-0 flex-1">
          <h2 id="approval-title" class="h2">The router asks for approval</h2>
          <p class="hint mt-0.5">while running <span class="mono">{item.operation}</span></p>
          <pre class="mt-3 max-h-64 overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{item.message}</pre>
          {#if others > 0}<p class="hint mt-2">{others} more waiting after this one.</p>{/if}
        </div>
      </div>
      <div class="mt-4 flex justify-end gap-2">
        <button class="btn" disabled={answering} onclick={() => choose(false)}>Decline</button>
        <button class="btn btn-primary" disabled={answering} onclick={() => choose(true)}>Approve</button>
      </div>
    </div>
  </div>
{/if}
