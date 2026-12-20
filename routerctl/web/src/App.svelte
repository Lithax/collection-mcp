<script>
  import { onMount } from 'svelte';
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Approvals from './components/Approvals.svelte';
  import { pages } from './pages/index.js';
  import { app, loadInfo, loadProfiles, startPolling } from './lib/state.svelte.js';

  const fromHash = () => (pages.some((p) => p.id === location.hash.slice(1)) ? location.hash.slice(1) : pages[0].id);

  let current = $state(fromHash());
  const page = $derived(pages.find((p) => p.id === current) ?? pages[0]);

  onMount(() => {
    loadInfo();
    loadProfiles();
    const stopPolling = startPolling();
    const onHash = () => (current = fromHash());
    window.addEventListener('hashchange', onHash);
    return () => {
      stopPolling();
      window.removeEventListener('hashchange', onHash);
    };
  });
</script>

<div class="flex min-h-screen flex-col">
  <header
    class="sticky top-0 z-40 flex items-center gap-3 border-b border-slate-200 bg-white/90 px-4 py-2 backdrop-blur dark:border-slate-800 dark:bg-slate-900/90"
  >
    <span class="text-base font-semibold tracking-tight">routerctl</span>
    {#if app.version}<span class="hint">{app.version}</span>{/if}
    {#if app.busy > 0}<LoaderCircle size={16} class="animate-spin text-slate-400" aria-label="working" />{/if}
    <div class="ml-auto flex items-center gap-2">
      <label class="hint" for="profile">Profile</label>
      <select id="profile" class="input w-44" bind:value={app.profile}>
        <option value="">{app.defaultProfile ? `default (${app.defaultProfile})` : 'default'}</option>
        {#each app.profiles as name (name)}<option value={name}>{name}</option>{/each}
      </select>
    </div>
  </header>

  <div class="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 px-4 py-6 md:flex-row">
    <nav class="flex flex-wrap gap-1 md:w-48 md:shrink-0 md:flex-col md:flex-nowrap" aria-label="Pages">
      {#each pages as item (item.id)}
        <a
          href={`#${item.id}`}
          aria-current={item.id === page.id ? 'page' : undefined}
          class="flex h-9 items-center gap-2 rounded-md px-3 font-medium text-slate-600 hover:bg-slate-200/60 aria-[current=page]:bg-indigo-50 aria-[current=page]:text-indigo-700 dark:text-slate-300 dark:hover:bg-slate-800 dark:aria-[current=page]:bg-indigo-950 dark:aria-[current=page]:text-indigo-300"
        >
          <item.icon size={16} />
          {item.label}
        </a>
      {/each}
    </nav>

    <main class="min-w-0 flex-1">
      {#key app.profile}
        <page.component />
      {/key}
    </main>
  </div>
</div>

<Approvals />
