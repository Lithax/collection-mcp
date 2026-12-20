<script>
  // Profiles: named choices of which tools a connection sees listed (natively, on demand, under short names). A profile
  // changes what a client sees, never what it may do: that is grants. Edit fills the form with what is set.
  import Pencil from '@lucide/svelte/icons/pencil';
  import Save from '@lucide/svelte/icons/save';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { aliasText, listText, onOffOf, onOffValue, parseAliases, splitList } from '../../lib/admin.js';

  let { profiles = [], onchanged = () => {} } = $props();

  let name = $state('');
  let expose = $state('');
  let exposable = $state('');
  let aliases = $state('');
  let autoExpose = $state('');
  let aliasExpose = $state('');
  let formError = $state('');
  let outcome = $state(null);

  const flag = (value) => (value === true ? 'on' : value === false ? 'off' : '');

  function edit(p) {
    name = p.name;
    expose = listText(p.expose);
    exposable = listText(p.exposable);
    aliases = aliasText(p.alias);
    autoExpose = onOffOf(p.auto_expose);
    aliasExpose = onOffOf(p.alias_expose);
    formError = '';
    outcome = null;
    document.getElementById('pf-name')?.focus();
  }

  async function save(event) {
    event.preventDefault();
    formError = '';
    outcome = null;
    if (!name.trim()) {
      formError = 'Name the profile.';
      return;
    }
    const parsed = parseAliases(aliases);
    if (parsed.error) {
      formError = parsed.error;
      return;
    }
    const args = { name: name.trim(), expose: splitList(expose), exposable: splitList(exposable), alias: parsed.value };
    const auto = onOffValue(autoExpose);
    const viaAlias = onOffValue(aliasExpose);
    if (auto !== undefined) args.auto_expose = auto;
    if (viaAlias !== undefined) args.alias_expose = viaAlias;
    outcome = await run('admin.set_profile', args);
    if (outcome.ok) await onchanged();
  }
</script>

<section class="card space-y-3" aria-labelledby="profiles-title">
  <h2 id="profiles-title" class="h2">Profiles</h2>
  <p class="hint">
    A profile decides which tools a client sees listed. It never gives access: what a connection may call is set by grants.
  </p>
  {#if profiles.length}
    <ul class="list">
      {#each profiles as p (p.name)}
        <li class="list-row">
          <div class="min-w-0 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium">{p.name}</span>
              {#if flag(p.auto_expose)}<span class="badge badge-neutral">auto expose {flag(p.auto_expose)}</span>{/if}
              {#if flag(p.alias_expose)}<span class="badge badge-neutral">alias expose {flag(p.alias_expose)}</span>{/if}
            </div>
            <p class="hint break-words">Listed: {p.expose?.length ? p.expose.join(', ') : 'nothing natively'}</p>
            <p class="hint break-words">On demand: {p.exposable?.length ? p.exposable.join(', ') : 'nothing'}</p>
            {#if Object.keys(p.alias ?? {}).length}
              <p class="hint mono break-words whitespace-pre-wrap">{aliasText(p.alias)}</p>
            {/if}
          </div>
          <button class="btn" onclick={() => edit(p)}><Pencil size={16} /> Edit</button>
        </li>
      {/each}
    </ul>
  {:else}
    <p class="hint">The router has no profiles yet.</p>
  {/if}
</section>

<section class="card space-y-3" aria-labelledby="profile-form-title">
  <h2 id="profile-form-title" class="h2">Add or change a profile</h2>
  <form class="grid gap-3 sm:grid-cols-2" onsubmit={save}>
    <div class="sm:col-span-2">
      <label class="label" for="pf-name">Name</label>
      <input id="pf-name" class="input" bind:value={name} placeholder="claude-work" autocomplete="off" />
      <p class="hint mt-1">An existing name replaces that profile’s lists with the ones below.</p>
    </div>
    <div>
      <label class="label" for="pf-expose">Listed natively</label>
      <input id="pf-expose" class="input" bind:value={expose} placeholder="sandbox.run_command, files.*" autocomplete="off" />
    </div>
    <div>
      <label class="label" for="pf-exposable">Offered on demand</label>
      <input id="pf-exposable" class="input" bind:value={exposable} placeholder="sandbox.*" autocomplete="off" />
    </div>
    <div class="sm:col-span-2">
      <label class="label" for="pf-alias">Short names</label>
      <textarea id="pf-alias" class="textarea" rows="3" bind:value={aliases} placeholder="run=sandbox.run_command"></textarea>
      <p class="hint mt-1">One per line: SHORT=server.tool.</p>
    </div>
    <div>
      <label class="label" for="pf-auto">Expose tools automatically</label>
      <select id="pf-auto" class="input" bind:value={autoExpose}>
        <option value="">leave as it is</option>
        <option value="on">on</option>
        <option value="off">off</option>
      </select>
    </div>
    <div>
      <label class="label" for="pf-alias-expose">Expose short names natively</label>
      <select id="pf-alias-expose" class="input" bind:value={aliasExpose}>
        <option value="">leave as it is</option>
        <option value="on">on</option>
        <option value="off">off</option>
      </select>
    </div>
    <div class="sm:col-span-2 flex flex-wrap items-center gap-3">
      <button class="btn btn-primary" type="submit"><Save size={16} /> Save profile</button>
      {#if formError}<p class="text-red-700 dark:text-red-300" role="alert">{formError}</p>{/if}
    </div>
  </form>
  <Result result={outcome && !outcome.ok ? outcome : outcome ? { ...outcome, data: null } : null} />
</section>
