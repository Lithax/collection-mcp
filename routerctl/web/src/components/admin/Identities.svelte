<script>
  // Identities: the whole picture of who may use the router, as a tree.
  // An identity holds connection groups (auto-matched by provider or explicitly assigned),
  // connections hold tokens, and every token can be inspected for its 3-layer permissions.
  // Icons on identities, groups, and connections are hover-editable via IconPickerDialog.
  import Ban from '@lucide/svelte/icons/ban';
  import Check from '@lucide/svelte/icons/check';
  import ChevronRight from '@lucide/svelte/icons/chevron-right';
  import Eye from '@lucide/svelte/icons/eye';
  import KeyRound from '@lucide/svelte/icons/key-round';
  import Pencil from '@lucide/svelte/icons/pencil';
  import Plus from '@lucide/svelte/icons/plus';
  import Trash from '@lucide/svelte/icons/trash';
  import * as Collapsible from '$lib/components/ui/collapsible/index.js';
  import AvatarIcon from './AvatarIcon.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import ConnectionDialog from './ConnectionDialog.svelte';
  import IconPickerDialog from './IconPickerDialog.svelte';
  import IdentityDialog from './IdentityDialog.svelte';
  import TokenDialog from './TokenDialog.svelte';
  import TokenInspectDialog from './TokenInspectDialog.svelte';
  import UnreadNote from './UnreadNote.svelte';
  import Result from '../Result.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { when } from '../../lib/format.js';
  import { agoText, connectionKind, expiryText, grantOptions, identityLine, narrowing, splitTokens, tokenTone } from '../../lib/admin.js';
  import { allGroupNames, groupConnections } from '../../lib/icons.js';

  let {
    tree = [],
    notes = [],
    profiles = [],
    catalog = [],
    groups = {},
    unread = 0,
    reading = false,
    onchanged = () => {},
    onreadservers = () => {},
  } = $props();

  const options = $derived(grantOptions(catalog));
  const groupOptions = $derived(allGroupNames(tree, groups));

  let hidden = $state({}); // identity name -> true while its connections are folded away
  let groupHidden = $state({}); // 'identity::groupKey' -> true while a group is folded away
  let deadShown = $state({}); // 'identity/connection' -> true while its expired and revoked tokens are listed
  let outcome = $state(null);

  let identityDialog = $state({ open: false, identity: null });
  let connectionDialog = $state({ open: false, identity: '', connection: null });
  let tokenDialog = $state({ open: false, identity: '', connection: '' });
  let inspectDialog = $state({ open: false, token: null, connection: null, identity: null });
  let iconDialog = $state({ open: false, title: '', kind: 'connection', name: '', context: {}, currentIcon: '', target: null });
  let confirm = $state({ open: false, title: '', body: '', label: '', action: async () => null, busy: false });

  const newIdentity = () => (identityDialog = { open: true, identity: null });
  const editIdentity = (identity) => (identityDialog = { open: true, identity });
  const newConnection = (identity) => (connectionDialog = { open: true, identity: identity.name, connection: null });
  const editConnection = (identity, connection) => (connectionDialog = { open: true, identity: identity.name, connection });
  const newToken = (identity, connection) => (tokenDialog = { open: true, identity: identity.name, connection: connection.name });
  const inspectToken = (token, connection, identity) => (inspectDialog = { open: true, token, connection, identity });

  function editIdentityIcon(i) {
    iconDialog = {
      open: true,
      title: `Icon for ${i.name}`,
      kind: 'identity',
      name: i.name,
      context: {},
      currentIcon: i.icon ?? '',
      target: { type: 'identity', name: i.name },
    };
  }

  function editConnectionIcon(i, c) {
    iconDialog = {
      open: true,
      title: `Icon for ${i.name}/${c.name}`,
      kind: 'connection',
      name: c.name,
      context: { profile: c.profile, group: c.group },
      currentIcon: c.icon ?? '',
      target: { type: 'connection', identity: i.name, name: c.name },
    };
  }

  function editGroupIcon(g) {
    iconDialog = {
      open: true,
      title: `Icon for group ${g.name}`,
      kind: 'group',
      name: g.name,
      context: {},
      currentIcon: g.explicitIcon ?? '',
      target: { type: 'group', name: g.name },
    };
  }

  async function saveIcon(icon) {
    const t = iconDialog.target;
    if (!t) return { ok: true };
    let r;
    if (t.type === 'identity') {
      r = await run('admin.set_identity', { name: t.name, icon });
    } else if (t.type === 'connection') {
      r = await run('admin.set_connection', { identity: t.identity, name: t.name, icon });
    } else if (t.type === 'group') {
      r = await run('admin.set_group', { name: t.name, icon });
    } else {
      return { ok: true };
    }
    if (r.ok) await changed(r);
    return r;
  }

  function groupLine(g) {
    const n = g.connections.length;
    return `${n} ${n === 1 ? 'connection' : 'connections'} · ${g.activeTokens} active ${g.activeTokens === 1 ? 'token' : 'tokens'}`;
  }

  async function changed(result) {
    outcome = result;
    await onchanged();
  }
  async function toggleIdentity(i) {
    await changed(await run('admin.set_identity', { name: i.name, disabled: !i.disabled }));
  }
  async function toggleConnection(i, c) {
    await changed(await run('admin.set_connection', { identity: i.name, name: c.name, disabled: !c.disabled }));
  }

  function askRemove(i) {
    confirm = {
      open: true,
      title: `Remove ${i.name}?`,
      body: 'This removes the identity with its connections and revokes its tokens. It cannot be undone.',
      label: 'Remove identity',
      action: () => run('admin.remove_identity', { name: i.name }),
      busy: false,
    };
  }
  function askRevoke(t) {
    confirm = {
      open: true,
      title: `Revoke token ${t.id}?`,
      body: `${t.identity}/${t.connection} can no longer sign in with it. A revoked token cannot be brought back; issue a new one instead.`,
      label: 'Revoke token',
      action: () => run('admin.revoke_token', { token_id: t.id }),
      busy: false,
    };
  }
  async function confirmed() {
    confirm.busy = true;
    const result = await confirm.action();
    confirm.open = false;
    confirm.busy = false;
    await changed(result);
  }
</script>

{#snippet tokenRow(t, c, i)}
  <li class="flex flex-col gap-2 py-1.5 sm:flex-row sm:items-center sm:justify-between">
    <div class="min-w-0 space-y-0.5">
      <div class="flex flex-wrap items-center gap-2">
        <KeyRound size={14} class="shrink-0 text-muted-foreground" />
        <span class="mono text-xs">{t.id}</span>
        <span class="badge {tokenTone(t.state)}">{t.state}</span>
        <span class="badge badge-neutral">{t.use}</span>
        {#if t.label}<span class="badge badge-neutral">{t.label}</span>{/if}
      </div>
      <p class="hint break-words">
        {t.expires ? `${t.state === 'expired' ? 'expired' : 'expires'} ${expiryText(t.expires)} (${when(t.expires)})` : 'never expires'}
        · {t.last_used ? `last used ${agoText(t.last_used)}` : 'never used'}{t.grants?.length ? ` · only ${t.grants.join(', ')}` : ''}
      </p>
    </div>
    <div class="flex shrink-0 flex-wrap gap-2 max-sm:self-start">
      <button class="btn h-8" onclick={() => inspectToken(t, c, i)} aria-label="Inspect token {t.id}">
        <Eye size={14} /> Inspect
      </button>
      {#if t.state === 'active'}
        <button class="btn btn-danger h-8" onclick={() => askRevoke(t)} aria-label="Revoke token {t.id}">
          <Ban size={14} /> Revoke
        </button>
      {/if}
    </div>
  </li>
{/snippet}

{#snippet connectionRow(i, c)}
  {const nar = $derived(narrowing(c.grants))}
  {const split = $derived(splitTokens(c))}
  {const key = $derived(`${i.name}/${c.name}`)}
  <li class="space-y-2 py-3 first:pt-2 last:pb-1">
    <div class="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
      <div class="flex min-w-0 items-start gap-2.5">
        <AvatarIcon
          icon={c.icon}
          kind="connection"
          name={c.name}
          context={{ profile: c.profile, group: c.group }}
          size="md"
          editable={i.known}
          editLabel="Change icon for {i.name}/{c.name}"
          onedit={() => editConnectionIcon(i, c)}
        />
        <div class="min-w-0 space-y-1">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-medium">{c.name}</span>
            <span class="badge badge-neutral">{connectionKind(c)}</span>
            {#if c.profile}<span class="badge badge-neutral">profile {c.profile}</span>{/if}
            {#if c.disabled}<span class="badge badge-bad">disabled</span>{/if}
            {#if nar.kind === 'nothing'}<span class="badge badge-warn">may call nothing</span>{/if}
          </div>
          {#if nar.kind === 'only'}<p class="hint break-words">Narrowed to: {nar.text}</p>{/if}
          <p class="hint">{c.last_seen ? `Last seen ${agoText(c.last_seen)} (${when(c.last_seen)})` : 'Never seen using the router'}</p>
        </div>
      </div>
      {#if i.known}
        <div class="flex shrink-0 flex-wrap gap-2 pl-10 sm:pl-0">
          <button class="btn h-8" onclick={() => newToken(i, c)}><KeyRound size={14} /> Issue token</button>
          <button class="btn h-8" onclick={() => editConnection(i, c)}><Pencil size={14} /> Edit</button>
          <button class="btn h-8" onclick={() => toggleConnection(i, c)}>
            {#if c.disabled}<Check size={14} /> Enable{:else}<Ban size={14} /> Disable{/if}
          </button>
        </div>
      {/if}
    </div>
    {#if split.live.length || (deadShown[key] && split.dead.length)}
      <ul class="ml-4 divide-y border-l pl-3">
        {#each split.live as t (t.id)}{@render tokenRow(t, c, i)}{/each}
        {#if deadShown[key]}{#each split.dead as t (t.id)}{@render tokenRow(t, c, i)}{/each}{/if}
      </ul>
    {:else}
      <p class="hint ml-4 border-l pl-3">{split.dead.length ? 'No active tokens.' : 'No tokens.'}</p>
    {/if}
    {#if split.dead.length}
      <button class="hint ml-4 underline-offset-2 hover:underline" onclick={() => (deadShown[key] = !deadShown[key])}>
        {deadShown[key] ? 'Hide' : 'Show'} {split.dead.length} expired or revoked {split.dead.length === 1 ? 'token' : 'tokens'}
      </button>
    {/if}
  </li>
{/snippet}

<section class="card space-y-3" aria-labelledby="identities-title">
  <div class="flex flex-wrap items-start justify-between gap-3">
    <div class="min-w-0">
      <h2 id="identities-title" class="h2">Identities</h2>
      <p class="hint mt-1 max-w-prose">
        An identity is a person or a service and holds the grants that bound everything it does. Its connections are grouped by
        provider (or custom group) and can only narrow access. Hover any icon to customize it.
      </p>
    </div>
    <button class="btn btn-primary" onclick={newIdentity}><Plus size={16} /> New identity</button>
  </div>

  {#each notes as note, idx (idx)}<p class="hint break-words">{note}</p>{/each}
  <UnreadNote {unread} {reading} what="grant suggestions" onread={onreadservers} />

  {#if tree.length}
    <ul class="space-y-3">
      {#each tree as i (i.name)}
        {const connGroups = $derived(groupConnections(i.connections, groups))}
        <li class="rounded-lg border">
          <Collapsible.Root open={!hidden[i.name]} onOpenChange={(open) => (hidden[i.name] = !open)}>
            <div class="flex flex-wrap items-start justify-between gap-x-3 gap-y-2 p-3">
              <div class="flex min-w-0 flex-1 basis-64 items-start gap-2.5">
                <Collapsible.Trigger class="mt-1 rounded p-1 hover:bg-muted" aria-label="Show or hide the connections of {i.name}">
                  <ChevronRight size={16} class="transition-transform {hidden[i.name] ? '' : 'rotate-90'}" />
                </Collapsible.Trigger>
                <AvatarIcon
                  icon={i.icon}
                  kind="identity"
                  name={i.name}
                  size="md"
                  editable={i.known}
                  editLabel="Change icon for identity {i.name}"
                  onedit={() => editIdentityIcon(i)}
                />
                <div class="min-w-0 flex-1 space-y-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-medium">{i.name}</span>
                    {#if !i.known}
                      <span class="badge badge-warn">no longer an identity</span>
                    {:else if i.disabled}
                      <span class="badge badge-bad">disabled</span>
                    {:else}
                      <span class="badge badge-ok">enabled</span>
                    {/if}
                    <span class="hint">{identityLine(i)}</span>
                  </div>
                  {#if i.known}
                    <p class="hint break-words">Grants: {i.grants?.length ? i.grants.join(', ') : 'none (it may do nothing)'}</p>
                    <p class="hint break-words">Sign-in accounts: {i.accounts?.length ? i.accounts.join(', ') : 'none'}</p>
                  {:else}
                    <p class="hint">The router has no identity of this name, so these tokens do nothing.</p>
                  {/if}
                </div>
              </div>
              {#if i.known}
                <div class="flex flex-wrap gap-2 pl-8">
                  <button class="btn h-8" onclick={() => editIdentity(i)}><Pencil size={14} /> Edit</button>
                  <button class="btn h-8" onclick={() => toggleIdentity(i)}>
                    {#if i.disabled}<Check size={14} /> Enable{:else}<Ban size={14} /> Disable{/if}
                  </button>
                  <button class="btn btn-danger h-8" onclick={() => askRemove(i)}><Trash size={14} /> Remove</button>
                </div>
              {/if}
            </div>
            <Collapsible.Content>
              <div class="space-y-3 border-t bg-muted/15 p-3">
                {#if connGroups.length}
                  {#each connGroups as g (g.key)}
                    {const gKey = $derived(`${i.name}::${g.key}`)}
                    <div class="rounded-lg border bg-card">
                      <Collapsible.Root open={!groupHidden[gKey]} onOpenChange={(open) => (groupHidden[gKey] = !open)}>
                        <div class="flex items-center justify-between gap-2 px-3 py-2">
                          <div class="flex min-w-0 items-center gap-2">
                            <Collapsible.Trigger
                              class="rounded p-0.5 text-muted-foreground hover:bg-muted"
                              aria-label="Show or hide {g.name} connections for {i.name}"
                            >
                              <ChevronRight size={14} class="transition-transform {groupHidden[gKey] ? '' : 'rotate-90'}" />
                            </Collapsible.Trigger>
                            <AvatarIcon
                              icon={g.explicitIcon}
                              kind="group"
                              name={g.ungrouped ? 'Other' : g.name}
                              size="sm"
                              editable={!g.ungrouped}
                              editLabel="Change icon for group {g.name}"
                              onedit={() => editGroupIcon(g)}
                            />
                            <span class="truncate text-sm font-medium">{g.name}</span>
                            <span class="hint hidden sm:inline">{groupLine(g)}</span>
                          </div>
                          <span class="hint shrink-0 sm:hidden">{g.connections.length}</span>
                        </div>
                        <Collapsible.Content>
                          <ul class="divide-y border-t px-3">
                            {#each g.connections as c (c.name)}{@render connectionRow(i, c)}{/each}
                          </ul>
                        </Collapsible.Content>
                      </Collapsible.Root>
                    </div>
                  {/each}
                {:else}
                  <p class="hint px-1">No connections yet.</p>
                {/if}
                {#if i.known}
                  <div>
                    <button class="btn h-8" onclick={() => newConnection(i)}><Plus size={14} /> New connection</button>
                  </div>
                {/if}
              </div>
            </Collapsible.Content>
          </Collapsible.Root>
        </li>
      {/each}
    </ul>
  {:else}
    <p class="hint">The router has no identities yet. Add one to get started.</p>
  {/if}
  <Result result={outcome ? { ...outcome, data: null } : null} />
</section>

<IdentityDialog bind:open={identityDialog.open} identity={identityDialog.identity} {options} onsaved={changed} />
<ConnectionDialog
  bind:open={connectionDialog.open}
  identity={connectionDialog.identity}
  connection={connectionDialog.connection}
  {profiles}
  {options}
  {groupOptions}
  onsaved={changed}
/>
<TokenDialog
  bind:open={tokenDialog.open}
  identity={tokenDialog.identity}
  connection={tokenDialog.connection}
  {catalog}
  {options}
  onissued={() => onchanged()}
/>
<TokenInspectDialog
  bind:open={inspectDialog.open}
  token={inspectDialog.token}
  connection={inspectDialog.connection}
  identity={inspectDialog.identity}
  {catalog}
  onrevoke={askRevoke}
/>
<IconPickerDialog
  bind:open={iconDialog.open}
  title={iconDialog.title}
  kind={iconDialog.kind}
  name={iconDialog.name}
  context={iconDialog.context}
  currentIcon={iconDialog.currentIcon}
  onsave={saveIcon}
/>
<ConfirmDialog
  bind:open={confirm.open}
  title={confirm.title}
  body={confirm.body}
  confirm={confirm.label}
  busy={confirm.busy}
  onconfirm={confirmed}
/>
