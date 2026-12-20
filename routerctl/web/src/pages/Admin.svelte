<script>
  // Admin: who may use the router and with what. It needs a token issued with `--use admin`; with any other token the
  // router answers 403 and this page says how to get one. Identities and profiles are read here once and shared with the
  // sections that need them; each section reads and changes the rest itself.
  import { onMount } from 'svelte';
  import KeyRound from '@lucide/svelte/icons/key-round';
  import Users from '@lucide/svelte/icons/users';
  import UserRound from '@lucide/svelte/icons/user-round';
  import Settings2 from '@lucide/svelte/icons/settings-2';
  import ServerIcon from '@lucide/svelte/icons/server';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import LockKeyhole from '@lucide/svelte/icons/lock-keyhole';
  import Result from '../components/Result.svelte';
  import Tokens from '../components/admin/Tokens.svelte';
  import People from '../components/admin/People.svelte';
  import Profiles from '../components/admin/Profiles.svelte';
  import Settings from '../components/admin/Settings.svelte';
  import Servers from '../components/admin/Servers.svelte';
  import { run } from '../lib/state.svelte.js';

  const SECTIONS = [
    { id: 'tokens', label: 'Tokens', icon: KeyRound },
    { id: 'people', label: 'People', icon: Users },
    { id: 'profiles', label: 'Profiles', icon: UserRound },
    { id: 'settings', label: 'Lifetimes', icon: Settings2 },
    { id: 'servers', label: 'Servers and keys', icon: ServerIcon },
  ];

  let section = $state('tokens');
  let ids = $state(null);
  let profs = $state(null);
  let loading = $state(true);

  const identities = $derived(ids?.ok && Array.isArray(ids.data) ? ids.data : []);
  const profiles = $derived(profs?.ok && Array.isArray(profs.data) ? profs.data : []);

  async function load() {
    loading = true;
    [ids, profs] = await Promise.all([run('admin.identities'), run('admin.profiles')]);
    loading = false;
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

  {#if loading && !ids}
    <p class="hint">Loading…</p>
  {:else if ids && !ids.ok}
    <section class="card space-y-3" aria-labelledby="gate-title">
      <h2 id="gate-title" class="h2 flex items-center gap-2"><LockKeyhole size={16} /> The router would not let this profile administer it</h2>
      <Result result={ids} />
      <p>
        The admin API only takes a token issued with <span class="mono">--use admin</span>. On the router’s machine run
        <span class="mono">python router.py auth token issue owner routerctl-admin --use admin --ttl 30d</span>, save it with
        <span class="mono">routerctl login --name admin --admin</span> (or on the Connection page: paste it into Sign in and tick
        “This is an admin token”), and choose that profile in the menu at the top.
      </p>
    </section>
  {:else if ids}
    <div class="flex flex-wrap gap-2" role="group" aria-label="Admin sections">
      {#each SECTIONS as s (s.id)}
        <button class="btn {section === s.id ? 'btn-primary' : ''}" aria-pressed={section === s.id} onclick={() => (section = s.id)}>
          <s.icon size={16} />
          {s.label}
        </button>
      {/each}
    </div>
    <Result result={profs && !profs.ok ? profs : null} />

    {#if section === 'tokens'}
      <Tokens {identities} />
    {:else if section === 'people'}
      <People {identities} {profiles} onchanged={load} />
    {:else if section === 'profiles'}
      <Profiles {profiles} onchanged={load} />
    {:else if section === 'settings'}
      <Settings />
    {:else}
      <Servers />
    {/if}
  {/if}
</div>
