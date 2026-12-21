<script>
  // Admin: who may use the router and with what. It needs a token issued with `--use admin`; with any other token the
  // router answers 403 and this page says how to get one. The identities tree, the profiles and the router's tool list are read
  // here once and shared with the sections that need them; each section changes the rest itself and asks for a re-read.
  import { onMount } from 'svelte';
  import Users from '@lucide/svelte/icons/users';
  import UserRound from '@lucide/svelte/icons/user-round';
  import Settings2 from '@lucide/svelte/icons/settings-2';
  import ServerIcon from '@lucide/svelte/icons/server';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import LockKeyhole from '@lucide/svelte/icons/lock-keyhole';
  import Result from '../components/Result.svelte';
  import Identities from '../components/admin/Identities.svelte';
  import Profiles from '../components/admin/Profiles.svelte';
  import Settings from '../components/admin/Settings.svelte';
  import Servers from '../components/admin/Servers.svelte';
  import { run } from '../lib/state.svelte.js';
  import { unreadServers } from '../lib/admin.js';

  const SECTIONS = [
    { id: 'identities', label: 'Identities', icon: Users },
    { id: 'profiles', label: 'Profiles', icon: UserRound },
    { id: 'settings', label: 'Lifetimes', icon: Settings2 },
    { id: 'servers', label: 'Servers and keys', icon: ServerIcon },
  ];

  let section = $state('identities');
  let treeResult = $state(null);
  let profs = $state(null);
  let cat = $state(null);
  let groupsResult = $state(null);
  let loading = $state(true);
  let reading = $state(false);

  const tree = $derived(treeResult?.ok && Array.isArray(treeResult.data) ? treeResult.data : []);
  const profiles = $derived(profs?.ok && Array.isArray(profs.data) ? profs.data : []);
  const catalog = $derived(cat?.ok && Array.isArray(cat.data) ? cat.data : []);
  const groups = $derived(groupsResult?.ok && groupsResult.data && typeof groupsResult.data === 'object' ? groupsResult.data : {});
  const unread = $derived(unreadServers(catalog));
  const notes = $derived([
    ...(treeResult?.ok && Array.isArray(treeResult.notes) ? treeResult.notes : []),
    ...(cat && !cat.ok ? ['The router did not list its tools, so the grant fields have no suggestions. Any pattern can still be typed.'] : []),
  ]);

  async function load() {
    loading = true;
    // The catalog is only a help for the grant fields: when the router has no such route the page works without it.
    [treeResult, profs, cat, groupsResult] = await Promise.all([run('admin.tree'), run('admin.profiles'), run('admin.catalog'), run('admin.groups')]);
    loading = false;
  }
  // Servers the router has not started yet are not in the catalog until it reads them; that starts them, so only on request.
  async function readServers() {
    reading = true;
    const result = await run('admin.catalog', { load: true });
    if (result.ok) cat = result;
    reading = false;
  }
  onMount(load);
</script>

<div class="space-y-6">
  <div class="flex items-center justify-between gap-3">
    <div>
      <h1 class="h1">Admin</h1>
      <p class="hint mt-1">Who may use the router, with which tokens, and for how long. This needs an admin token.</p>
    </div>
    <button class="btn" onclick={load} disabled={loading}>
      <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
    </button>
  </div>

  {#if loading && !treeResult}
    <p class="hint">Loading…</p>
  {:else if treeResult && !treeResult.ok}
    <section class="card space-y-3" aria-labelledby="gate-title">
      <h2 id="gate-title" class="h2 flex items-center gap-2"><LockKeyhole size={16} /> The router would not let this profile administer it</h2>
      <Result result={treeResult} />
      <p>
        The admin API only takes a token issued with <span class="mono">--use admin</span>. On the router’s machine run
        <span class="mono">python router.py auth token issue owner routerctl-admin --use admin --ttl 30d</span>, save it with
        <span class="mono">routerctl login --name admin --admin</span> (or on the Connection page: paste it into Sign in and tick
        “This is an admin token”), and choose that profile in the menu at the top.
      </p>
    </section>
  {:else if treeResult}
    <div class="flex flex-wrap gap-2" role="group" aria-label="Admin sections">
      {#each SECTIONS as s (s.id)}
        <button class="btn {section === s.id ? 'btn-primary' : ''}" aria-pressed={section === s.id} onclick={() => (section = s.id)}>
          <s.icon size={16} />
          {s.label}
        </button>
      {/each}
    </div>
    <Result result={profs && !profs.ok ? profs : null} />

    {#if section === 'identities'}
      <Identities {tree} {notes} {profiles} {catalog} {groups} {unread} {reading} onchanged={load} onreadservers={readServers} />
    {:else if section === 'profiles'}
      <Profiles {profiles} {catalog} {unread} {reading} onchanged={load} onreadservers={readServers} />
    {:else if section === 'settings'}
      <Settings />
    {:else}
      <Servers {catalog} />
    {/if}
  {/if}
</div>
