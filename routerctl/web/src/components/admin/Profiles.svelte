<script>
  // Profiles: named choices of which tools a connection sees listed (natively, on demand, under short names). A profile
  // changes what a client sees, never what it may do: that is grants. Edit fills the form with what is set. The tool fields
  // suggest what the router really has (the catalog); anything that is a valid pattern can still be typed.
  import Pencil from '@lucide/svelte/icons/pencil';
  import Save from '@lucide/svelte/icons/save';
  import AliasEditor from '../pick/AliasEditor.svelte';
  import GrantsPicker from '../pick/GrantsPicker.svelte';
  import Pick from '../pick/Pick.svelte';
  import Result from '../Result.svelte';
  import AvatarIcon from './AvatarIcon.svelte';
  import IconPickerDialog from './IconPickerDialog.svelte';
  import UnreadNote from './UnreadNote.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { aliasObject, aliasRows, aliasText, exposeOptions, onOffOf, onOffValue, nameProblem, toolTargets } from '../../lib/admin.js';

  let { profiles = [], catalog = [], unread = 0, reading = false, onchanged = () => {}, onreadservers = () => {} } = $props();

  const ON_OFF = [
    { value: '', label: 'Leave as it is' },
    { value: 'on', label: 'On' },
    { value: 'off', label: 'Off' },
  ];
  const listOptions = $derived(exposeOptions(catalog));
  const targets = $derived(toolTargets(catalog));

  let name = $state('');
  let expose = $state([]);
  let exposable = $state([]);
  let rows = $state([]);
  let autoExpose = $state('');
  let aliasExpose = $state('');
  let formError = $state('');
  let outcome = $state(null);
  let iconDialog = $state({ open: false, profile: null });

  const editProfileIcon = (p) => (iconDialog = { open: true, profile: p });
  async function saveProfileIcon(icon) {
    const target = iconDialog.profile;
    if (!target) return { ok: true };
    const r = await run('admin.set_profile', { name: target.name, icon });
    if (r.ok) {
      outcome = r;
      await onchanged();
    }
    return r;
  }

  const flag = (value) => (value === true ? 'on' : value === false ? 'off' : '');

  function edit(p) {
    name = p.name;
    expose = [...(p.expose ?? [])];
    exposable = [...(p.exposable ?? [])];
    rows = aliasRows(p.alias);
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
    const problem = nameProblem(name);
    if (problem) {
      formError = problem === 'Give it a name.' ? 'Name the profile.' : problem;
      return;
    }
    const parsed = aliasObject(rows);
    if (parsed.error) {
      formError = parsed.error;
      return;
    }
    const args = { name: name.trim(), expose: [...expose], exposable: [...exposable], alias: parsed.value };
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
          <div class="flex min-w-0 items-start gap-3">
            <AvatarIcon
              icon={p.icon}
              kind="profile"
              name={p.name}
              size="md"
              editable={true}
              editLabel="Change icon for profile {p.name}"
              onedit={() => editProfileIcon(p)}
            />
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
  <UnreadNote {unread} {reading} what="suggestions" onread={onreadservers} />
  <form class="grid gap-3 sm:grid-cols-2" onsubmit={save}>
    <div class="sm:col-span-2">
      <label class="label" for="pf-name">Name</label>
      <input id="pf-name" class="input" bind:value={name} placeholder="claude-work" autocomplete="off" />
      <p class="hint mt-1">An existing name replaces that profile’s lists with the ones below.</p>
    </div>
    <div>
      <label class="label" for="pf-expose">Listed natively</label>
      <GrantsPicker id="pf-expose" bind:value={expose} options={listOptions} deny={false} empty="No tool is listed natively." />
    </div>
    <div>
      <label class="label" for="pf-exposable">Offered on demand</label>
      <GrantsPicker id="pf-exposable" bind:value={exposable} options={listOptions} deny={false} empty="No tool is offered on demand." />
    </div>
    <div class="sm:col-span-2">
      <span class="label">Short names</span>
      <AliasEditor bind:rows options={targets} idPrefix="pf-alias" />
    </div>
    <div>
      <label class="label" for="pf-auto">Expose tools automatically</label>
      <Pick id="pf-auto" bind:value={autoExpose} options={ON_OFF} />
    </div>
    <div>
      <label class="label" for="pf-alias-expose">Expose short names natively</label>
      <Pick id="pf-alias-expose" bind:value={aliasExpose} options={ON_OFF} />
    </div>
    <div class="sm:col-span-2 flex flex-wrap items-center gap-3">
      <button class="btn btn-primary" type="submit"><Save size={16} /> Save profile</button>
      {#if formError}<p class="text-red-700 dark:text-red-300" role="alert">{formError}</p>{/if}
    </div>
  </form>
  <Result result={outcome && !outcome.ok ? outcome : outcome ? { ...outcome, data: null } : null} />
</section>

<IconPickerDialog
  bind:open={iconDialog.open}
  title={iconDialog.profile ? `Icon for ${iconDialog.profile.name}` : 'Choose profile icon'}
  kind="profile"
  name={iconDialog.profile?.name ?? ''}
  currentIcon={iconDialog.profile?.icon ?? ''}
  onsave={saveProfileIcon}
/>
