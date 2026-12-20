<script>
  import { onMount } from 'svelte';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import LogIn from '@lucide/svelte/icons/log-in';
  import Result from '../components/Result.svelte';
  import { app, loadProfiles, run } from '../lib/state.svelte.js';

  let status = $state(null); // Result of router.status: has data even when the router cannot be reached
  let config = $state(null); // Result of config.show
  let loading = $state(true);
  let handleResult = $state(null);
  let profileResult = $state(null);
  let loginResult = $state(null);
  let removing = $state(''); // a profile whose removal waits for a second click
  let useFile = $state(false);
  let form = $state({ name: 'default', url: '', token: '', token_file: '', make_default: false, verify: true, admin: false });

  const s = $derived(status?.data ?? null);
  const profiles = $derived(Object.entries(config?.data?.profiles ?? {}));

  async function refresh() {
    loading = true;
    [status, config] = await Promise.all([run('router.status'), loadProfiles()]);
    loading = false;
  }
  onMount(refresh);

  async function openHandle() {
    handleResult = await run('router.open_handle');
    await refresh();
  }
  async function forgetHandle() {
    handleResult = await run('web.forget_handle');
    await refresh();
  }
  async function makeDefault(name) {
    profileResult = await run('config.use', { name });
    await refresh();
  }
  async function remove(name) {
    if (removing !== name) {
      removing = name;
      return;
    }
    removing = '';
    profileResult = await run('config.logout', { name });
    if (app.profile === name) app.profile = '';
    await refresh();
  }

  async function signIn(event) {
    event.preventDefault();
    const name = form.name.trim() || 'default';
    const args = { name, make_default: form.make_default, verify: form.verify };
    if (form.url.trim()) args.url = form.url.trim();
    if (useFile) args.token_file = form.token_file.trim();
    else args.token = form.token;
    if (form.admin) args.admin = true;
    loginResult = await run('config.login', args);
    if (loginResult.ok) {
      form.token = '';
      form.admin = false;
      app.profile = name;
      await refresh();
    }
  }
</script>

<div class="space-y-6">
  <div class="flex items-center justify-between gap-3">
    <div>
      <h1 class="h1">Connection</h1>
      <p class="hint mt-1">The router this page talks to, and the profile that holds its address and token.</p>
    </div>
    <button class="btn" onclick={refresh} disabled={loading}>
      <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
    </button>
  </div>

  <section class="card space-y-4" aria-labelledby="status-title">
    <div class="flex items-center gap-2">
      <h2 id="status-title" class="h2">Router</h2>
      {#if loading && !status}
        <span class="badge badge-neutral">checking…</span>
      {:else if status}
        <span class="badge {status.ok ? 'badge-ok' : 'badge-bad'}">{status.ok ? 'reachable' : 'not reachable'}</span>
      {/if}
    </div>

    {#if status && !status.ok}<Result result={{ ...status, data: null }} />{/if}

    {#if s}
      <dl class="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2">
        <dt class="hint pt-0.5">address</dt>
        <dd class="mono break-all">{s.url}</dd>
        <dt class="hint pt-0.5">profile</dt>
        <dd>{s.profile}</dd>
        <dt class="hint pt-0.5">token</dt>
        <dd>
          {#if s.token}<span class="mono">{s.token}</span> <span class="hint">from {s.token_source}</span>
          {:else}<span class="hint">none: sign in below</span>{/if}
        </dd>
        {#if s.admin_only}
          <dt class="hint pt-0.5">token use</dt>
          <dd>
            admin token: <span class="hint">it opens the Admin page. Router, Sandboxes, Terminal and Files need a profile with a
            normal token.</span>
          </dd>
        {/if}
        {#if s.server}
          <dt class="hint pt-0.5">server</dt>
          <dd>
            {s.server.name ?? 'router'}
            {#if s.server.version}<span class="hint">{s.server.version}</span>{/if}
            {#if s.protocol}<span class="hint">· protocol {s.protocol}</span>{/if}
          </dd>
        {/if}
        {#if s.servers}
          <dt class="hint pt-0.5">servers</dt>
          <dd>{s.servers.length} visible to this token</dd>
        {/if}
        {#if s.admin !== null}
          <dt class="hint pt-0.5">administration</dt>
          <dd>
            <span class="badge {s.admin ? 'badge-ok' : 'badge-neutral'}">{s.admin ? 'allowed' : 'not allowed'}</span>
          </dd>
        {/if}
        {#if s.sandbox_server}
          <dt class="hint pt-0.5">sandbox server</dt>
          <dd class="mono">{s.sandbox_server}</dd>
        {/if}
      </dl>
    {/if}
  </section>

  <section class="card space-y-3" aria-labelledby="handle-title">
    <h2 id="handle-title" class="h2">Chat handle</h2>
    <p class="hint">
      A handle keeps this page's sandbox shells and defaults apart from other chats on the same connection. One is kept
      for each profile until you forget it or stop <span class="mono">routerctl web</span>.
    </p>
    <div class="flex flex-wrap items-center gap-3">
      {#if s?.handle}<span class="mono break-all">{s.handle}</span>
      {:else}<span class="hint">no handle yet</span>{/if}
      <div class="ml-auto flex gap-2">
        <button class="btn" onclick={openHandle} disabled={loading}>Open a new handle</button>
        <button class="btn" onclick={forgetHandle} disabled={loading || !s?.handle}>Forget</button>
      </div>
    </div>
    <Result result={handleResult?.kind === 'handle' ? null : handleResult} />
  </section>

  <section class="card space-y-3" aria-labelledby="profiles-title">
    <h2 id="profiles-title" class="h2">Saved profiles</h2>
    {#if profiles.length}
      <ul class="list">
        {#each profiles as [name, entry] (name)}
          <li class="list-row">
            <div class="min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">{name}</span>
                {#if config.data.default === name}<span class="badge badge-neutral">default</span>{/if}
                {#if config.data.selected === name}<span class="badge badge-ok">in use</span>{/if}
              </div>
              <p class="mono break-all">{entry.url ?? ''}</p>
              <p class="hint break-words">
                token <span class="mono">{entry.token ?? (entry.token_file ? `file ${entry.token_file}` : 'none')}</span>
              </p>
            </div>
            <div class="flex flex-wrap gap-2">
              <button class="btn" disabled={app.profile === name} onclick={() => (app.profile = name)}>Use here</button>
              <button class="btn" disabled={config.data.default === name} onclick={() => makeDefault(name)}>Make default</button>
              <button class="btn btn-danger" onclick={() => remove(name)}>
                {removing === name ? 'Really remove?' : 'Remove'}
              </button>
            </div>
          </li>
        {/each}
      </ul>
    {:else if config?.ok}
      <p class="hint">No saved profile yet. Sign in below to save one.</p>
    {/if}
    {#if config?.ok}<p class="hint break-all">Config file: <span class="mono">{config.data.path}</span></p>{/if}
    <Result result={config && !config.ok ? config : null} />
    {#each config?.notes ?? [] as note, i (i)}<p class="hint">{note}</p>{/each}
    <Result result={profileResult} />
  </section>

  <section class="card" aria-labelledby="login-title">
    <h2 id="login-title" class="h2">Sign in</h2>
    <p class="hint mt-1">
      Saves a profile. The token goes to <span class="mono">routerctl web</span> on this machine and is stored in the
      config file; this page never gets it back.
    </p>
    <form class="mt-4 grid gap-4 sm:grid-cols-2" onsubmit={signIn}>
      <div>
        <label class="label" for="login-name">Profile name</label>
        <input id="login-name" class="input" bind:value={form.name} autocomplete="off" />
      </div>
      <div>
        <label class="label" for="login-url">Router address</label>
        <input id="login-url" class="input" bind:value={form.url} placeholder={s?.url ?? 'http://127.0.0.1:10443/mcp'} autocomplete="off" />
      </div>
      <div class="sm:col-span-2">
        <div class="mb-1 flex items-center justify-between">
          <label class="label mb-0" for="login-token">{useFile ? 'Token file' : 'Token'}</label>
          <button type="button" class="hint underline" onclick={() => (useFile = !useFile)}>
            {useFile ? 'type the token instead' : 'use a token file instead'}
          </button>
        </div>
        {#if useFile}
          <input id="login-token" class="input" bind:value={form.token_file} placeholder="/path/to/token" autocomplete="off" />
        {:else}
          <input id="login-token" class="input" type="password" bind:value={form.token} autocomplete="new-password" />
        {/if}
      </div>
      <label class="flex items-center gap-2">
        <input type="checkbox" bind:checked={form.verify} /> Ask the router to accept the token first
      </label>
      <label class="flex items-center gap-2">
        <input type="checkbox" bind:checked={form.make_default} /> Make it the default profile
      </label>
      <div class="sm:col-span-2">
        <label class="flex items-center gap-2">
          <input id="login-admin" type="checkbox" bind:checked={form.admin} /> This is an admin token
        </label>
        <p class="hint mt-1">
          For a token issued with <span class="mono">--use admin</span>. The router takes it on its admin API only, so it is
          checked there, and the Admin page needs a profile like this.
        </p>
        {#if loginResult && !loginResult.ok && !form.admin && /admin token/.test(loginResult.message ?? '')}
          <p class="hint mt-1" id="login-admin-hint">That looks like an admin token: tick “This is an admin token” and save again.</p>
        {/if}
      </div>
      <div class="sm:col-span-2 flex items-center gap-3">
        <button class="btn btn-primary" type="submit" disabled={useFile ? !form.token_file.trim() : !form.token}>
          <LogIn size={16} /> Save profile
        </button>
      </div>
    </form>
    <div class="mt-3"><Result result={loginResult} /></div>
  </section>
</div>
