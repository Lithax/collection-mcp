<script>
  // "Are you sure?" for something that cannot be undone (removing an identity, revoking a token). The words say what happens.
  import * as Dialog from '$lib/components/ui/dialog/index.js';

  let { open = $bindable(false), title = 'Are you sure?', body = '', confirm = 'Yes', danger = true, busy = false, onconfirm = () => {} } = $props();
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="sm:max-w-md">
    <Dialog.Header>
      <Dialog.Title>{title}</Dialog.Title>
      <Dialog.Description class="break-words">{body}</Dialog.Description>
    </Dialog.Header>
    <Dialog.Footer>
      <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
      <button class="btn {danger ? 'btn-danger' : 'btn-primary'}" type="button" disabled={busy} onclick={onconfirm}>{confirm}</button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
