<script>
  // People: the identities the router knows (who may sign in, what they may do) and the connections each one has (one per
  // client). Edit fills the form below with what is set; saving sends what the form shows.
  import Ban from '@lucide/svelte/icons/ban';
  import Check from '@lucide/svelte/icons/check';
  import Pencil from '@lucide/svelte/icons/pencil';
  import Plus from '@lucide/svelte/icons/plus';
  import Save from '@lucide/svelte/icons/save';
  import Trash from '@lucide/svelte/icons/trash';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { listText, splitList } from '../../lib/admin.js';

  let { identities = [], profiles = [], onchanged = () => {} } = $props();

  let idName = $state('');
  let idGrants = $state('');
  let idAccounts = $state('');
  let idDisabled = $state(false);
  let cnIdentity = $state('');
  let cnName = $state('');
  let cnProfile = $state('');
  let cnGrants = $state('');
  let cnNothing = $state(false);
  let cnDisabled = $state(false);

  let removing = $state(''); // an identity whose removal waits for a second click
  let outcome = $state(null);
  let idResult = $state(null);
  let cnResult = $state(null);
  let formError = $state('');

  async function done(result) {
    if (result.ok) await onchanged();
    return result;
  }

  function editIdentity(i) {
    idName = i.name;
    idGrants = listText(i.grants);
    idAccounts = listText(i.accounts);
    idDisabled = !!i.disabled;
    idResult = null;
    document.getElementById('id-name')?.focus();
  }
  function editConnection(identity, c) {
    cnIdentity = identity.name;
    cnName = c.name;
    cnProfile = c.profile || '';
    cnGrants = listText(c.grants);
    cnNothing = false;
    cnDisabled = !!c.disabled;
    cnResult = null;
    formError = '';
    document.getElementById('cn-name')?.focus();
  }

  async function saveIdentity(event) {
    event.preventDefault();
    idResult = null;
    if (!idName.trim()) {
      idResult = { ok: false, message: 'Name the identity.', hint: '', notes: [] };
      return;
    }
    idResult = await done(
      await run('admin.set_identity', {
        name: idName.trim(),
        grants: splitList(idGrants),
        accounts: splitList(idAccounts),
        disabled: idDisabled,
      }),
    );
  }

  async function saveConnection(event) {
    event.preventDefault();
    cnResult = null;
    formError = '';
    if (!cnIdentity || !cnName.trim()) {
      formError = 'Choose the identity and name the connection.';
      return;
    }
    const args = { identity: cnIdentity, name: cnName.trim(), profile: cnProfile, disabled: cnDisabled };
    const wanted = splitList(cnGrants);
    if (cnNothing) args.grants = [];
    else if (wanted.length) args.grants = wanted;
    cnResult = await done(await run('admin.set_connection', args));
  }

  async function toggleIdentity(i) {
    outcome = await done(await run('admin.set_identity', { name: i.name, disabled: !i.disabled }));
  }
  async function toggleConnection(identity, c) {
    outcome = await done(await run('admin.set_connection', { identity: identity.name, name: c.name, disabled: !c.disabled }));
  }
  async function remove(i) {
    if (removing !== i.name) {
      removing = i.name;
      return;
    }
    removing = '';
    outcome = await done(await run('admin.remove_identity', { name: i.name }));
  }
</script>

<section class="card space-y-3" aria-labelledby="people-title">
  <h2 id="people-title" class="h2">Identities and connections</h2>
  <p class="hint">
    An identity is a person or a service and holds the grants that bound everything it does. A connection is one client of
    it (Claude, routerctl, a script) and can only narrow what the identity may do.
  </p>
  {#if identities.length}
    <ul class="list">
      {#each identities as i (i.name)}
        <li class="space-y-3 p-3">
          <div class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div class="min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">{i.name}</span>
                {#if i.disabled}<span class="badge badge-bad">disabled</span>{:else}<span class="badge badge-ok">enabled</span>{/if}
              </div>
              <p class="hint break-words">Grants: {i.grants?.length ? i.grants.join(', ') : 'none (it may do nothing)'}</p>
              <p class="hint break-words">Sign-in accounts: {i.accounts?.length ? i.accounts.join(', ') : 'none'}</p>
            </div>
            <div class="flex flex-wrap gap-2">
              <button class="btn" onclick={() => editIdentity(i)}><Pencil size={16} /> Edit</button>
              <button class="btn" onclick={() => toggleIdentity(i)}>
                {#if i.disabled}<Check size={16} /> Enable{:else}<Ban size={16} /> Disable{/if}
              </button>
              <button class="btn btn-danger" onclick={() => remove(i)}>
                <Trash size={16} />
                {removing === i.name ? 'Really remove, and revoke its tokens?' : 'Remove'}
              </button>
            </div>
          </div>
          {#if i.connections?.length}
            <ul class="list">
              {#each i.connections as c (c.name)}
                <li class="list-row">
                  <div class="min-w-0 space-y-1">
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="font-medium">{c.name}</span>
                      {#if c.disabled}<span class="badge badge-bad">disabled</span>{/if}
                      {#if c.profile}<span class="badge badge-neutral">profile {c.profile}</span>{/if}
                    </div>
                    {#if c.grants?.length}<p class="hint break-words">Narrowed to: {c.grants.join(', ')}</p>{/if}
                  </div>
                  <div class="flex flex-wrap gap-2">
                    <button class="btn" onclick={() => editConnection(i, c)}><Pencil size={16} /> Edit</button>
                    <button class="btn" onclick={() => toggleConnection(i, c)}>
                      {#if c.disabled}<Check size={16} /> Enable{:else}<Ban size={16} /> Disable{/if}
                    </button>
                  </div>
                </li>
              {/each}
            </ul>
          {:else}
            <p class="hint">No connections yet.</p>
          {/if}
        </li>
      {/each}
    </ul>
  {:else}
    <p class="hint">The router has no identities yet. Add one below.</p>
  {/if}
  <Result result={outcome ? { ...outcome, data: null } : null} />
</section>

<section class="card space-y-3" aria-labelledby="identity-form-title">
  <h2 id="identity-form-title" class="h2">Add or change an identity</h2>
  <form class="grid gap-3 sm:grid-cols-2" onsubmit={saveIdentity}>
    <div>
      <label class="label" for="id-name">Name</label>
      <input id="id-name" class="input" bind:value={idName} placeholder="alice" autocomplete="off" />
      <p class="hint mt-1">An existing name changes that identity.</p>
    </div>
    <div>
      <label class="label" for="id-accounts">Sign-in accounts</label>
      <input id="id-accounts" class="input" bind:value={idAccounts} placeholder="github:12345" autocomplete="off" />
      <p class="hint mt-1">Who may sign in as this identity, separated by commas.</p>
    </div>
    <div class="sm:col-span-2">
      <label class="label" for="id-grants">Grants</label>
      <input id="id-grants" class="input" bind:value={idGrants} placeholder="sandbox.*, files.read" autocomplete="off" />
      <p class="hint mt-1">What the identity may do. Empty allows nothing.</p>
    </div>
    <label class="flex h-9 items-center gap-2">
      <input type="checkbox" bind:checked={idDisabled} />
      Disabled
    </label>
    <div class="flex items-center sm:justify-end">
      <button class="btn btn-primary" type="submit"><Save size={16} /> Save identity</button>
    </div>
  </form>
  <Result result={idResult && !idResult.ok ? idResult : idResult ? { ...idResult, data: null } : null} />
</section>

<section class="card space-y-3" aria-labelledby="connection-form-title">
  <h2 id="connection-form-title" class="h2">Add or change a connection</h2>
  <form class="grid gap-3 sm:grid-cols-2" onsubmit={saveConnection}>
    <div>
      <label class="label" for="cn-identity">Identity</label>
      <select id="cn-identity" class="input" bind:value={cnIdentity}>
        <option value="">choose…</option>
        {#each identities as i (i.name)}<option value={i.name}>{i.name}</option>{/each}
      </select>
    </div>
    <div>
      <label class="label" for="cn-name">Connection name</label>
      <input id="cn-name" class="input" bind:value={cnName} placeholder="claude" autocomplete="off" />
    </div>
    <div>
      <label class="label" for="cn-profile">Tool profile</label>
      <select id="cn-profile" class="input" bind:value={cnProfile}>
        <option value="">none</option>
        {#each profiles as p (p.name)}<option value={p.name}>{p.name}</option>{/each}
      </select>
      <p class="hint mt-1">What this client sees listed. It never grants anything.</p>
    </div>
    <div>
      <label class="label" for="cn-grants">Narrow to these grants</label>
      <input id="cn-grants" class="input" bind:value={cnGrants} placeholder="leave as it is" autocomplete="off" disabled={cnNothing} />
      <label class="mt-1 flex items-center gap-2 text-xs">
        <input type="checkbox" bind:checked={cnNothing} />
        Allow nothing on this connection
      </label>
    </div>
    <label class="flex h-9 items-center gap-2">
      <input type="checkbox" bind:checked={cnDisabled} />
      Disabled
    </label>
    <div class="flex flex-wrap items-center gap-3 sm:justify-end">
      {#if formError}<p class="text-red-700 dark:text-red-300" role="alert">{formError}</p>{/if}
      <button class="btn btn-primary" type="submit"><Plus size={16} /> Save connection</button>
    </div>
  </form>
  <Result result={cnResult && !cnResult.ok ? cnResult : cnResult ? { ...cnResult, data: null } : null} />
</section>
