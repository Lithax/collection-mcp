<script>
  // The router as seen by this token: its servers (and a restart for each), the tools of one server with their schemas,
  // the skills it serves, and a raw call to any tool it can reach.
  import { onMount } from 'svelte';
  import Play from '@lucide/svelte/icons/play';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import RotateCw from '@lucide/svelte/icons/rotate-cw';
  import Wrench from '@lucide/svelte/icons/wrench';
  import BookOpen from '@lucide/svelte/icons/book-open';
  import Result from '../components/Result.svelte';
  import { run } from '../lib/state.svelte.js';

  let servers = $state(null);
  let loading = $state(true);
  let restarting = $state(''); // a server whose restart waits for a second click
  let restartResult = $state(null);

  let picked = $state(''); // the server whose tools are listed
  let tools = $state(null);
  let toolFilter = $state('');
  let detail = $state(null); // { name, result } for the tool whose schema is open

  let skillList = $state(null);
  let skillName = $state('');
  let skillFile = $state('');
  let skill = $state(null);

  let raw = $state({ server: '', tool: '', args: '{}' });
  let rawResult = $state(null);
  let rawError = $state('');

  const serverRows = $derived(servers?.ok && Array.isArray(servers.data) ? servers.data : []);
  const toolRows = $derived.by(() => {
    const all = tools?.ok && Array.isArray(tools.data) ? tools.data : [];
    const needle = toolFilter.trim().toLowerCase();
    return needle ? all.filter((t) => `${t.name} ${t.description}`.toLowerCase().includes(needle)) : all;
  });
  const schema = $derived(detail?.result?.ok && detail.result.data && typeof detail.result.data === 'object' ? detail.result.data : null);
  // Names that the skills listing seems to start its lines with: only suggestions for the name field.
  const skillNames = $derived.by(() => {
    const text = skillList?.ok && typeof skillList.data === 'string' ? skillList.data : '';
    const out = [];
    for (const line of text.split('\n')) {
      const first = (line.trim().replace(/^[-*•]\s+/, '').split(/\s+/)[0] ?? '').replace(/[:,]$/, '');
      if (/^[A-Za-z0-9][A-Za-z0-9_./-]{0,63}$/.test(first) && !out.includes(first)) out.push(first);
    }
    return out;
  });

  async function loadServers() {
    loading = true;
    servers = await run('router.servers');
    loading = false;
  }
  onMount(() => {
    loadServers();
    run('router.skills').then((r) => (skillList = r));
  });

  async function restart(name) {
    if (restarting !== name) {
      restarting = name;
      return;
    }
    restarting = '';
    restartResult = await run('router.restart', { server: name });
    await loadServers();
  }

  async function pick(name) {
    picked = name;
    tools = null;
    detail = null;
    toolFilter = '';
    tools = await run('router.tools', { server: name });
  }

  async function open(tool) {
    detail = { name: tool.name, result: null };
    detail = { name: tool.name, result: await run('router.tool', { server: picked, tool: tool.name }) };
  }

  /** A starting point for the arguments: every required property with an empty value of its type. */
  function skeleton(inputSchema) {
    const out = {};
    const props = inputSchema?.properties ?? {};
    for (const key of inputSchema?.required ?? []) {
      const p = props[key] ?? {};
      if ('default' in p) out[key] = p.default;
      else if (p.type === 'integer' || p.type === 'number') out[key] = 0;
      else if (p.type === 'boolean') out[key] = false;
      else if (p.type === 'array') out[key] = [];
      else if (p.type === 'object') out[key] = {};
      else out[key] = '';
    }
    return out;
  }

  function useInCall() {
    raw.server = picked;
    raw.tool = detail.name;
    raw.args = JSON.stringify(skeleton(schema?.inputSchema), null, 2);
    rawResult = null;
    rawError = '';
    document.getElementById('raw-title')?.scrollIntoView({ behavior: 'smooth' });
  }

  async function readSkill(event) {
    event.preventDefault();
    skill = await run('router.skills', { name: skillName.trim() || null, file: skillFile.trim() || null });
  }

  async function callRaw(event) {
    event.preventDefault();
    rawError = '';
    rawResult = null;
    let args = {};
    if (raw.args.trim()) {
      try {
        args = JSON.parse(raw.args);
      } catch (e) {
        rawError = `The arguments are not valid JSON: ${e.message}`;
        return;
      }
      if (args === null || typeof args !== 'object' || Array.isArray(args)) {
        rawError = 'The arguments must be a JSON object, for example {"name": "work"}.';
        return;
      }
    }
    const body = { tool: raw.tool.trim(), arguments: args };
    if (raw.server) body.server = raw.server;
    rawResult = await run('router.call', body);
  }
</script>

<div class="space-y-6">
  <div class="flex items-center justify-between gap-3">
    <div>
      <h1 class="h1">Router</h1>
      <p class="hint mt-1">What this token can reach through the router: servers, their tools, skills, and any tool by hand.</p>
    </div>
    <button class="btn" onclick={loadServers} disabled={loading}>
      <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
    </button>
  </div>

  <section class="card space-y-3" aria-labelledby="servers-title">
    <h2 id="servers-title" class="h2">Servers</h2>
    {#if loading && !servers}
      <p class="hint">Loading…</p>
    {:else if serverRows.length}
      <ul class="list">
        {#each serverRows as s (s.name)}
          <li class="list-row">
            <div class="min-w-0 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-medium">{s.name}</span>
                {#if s.disabled}
                  <span class="badge badge-warn">disabled</span>
                {:else if s.connected}
                  <span class="badge badge-ok">connected</span>
                {:else}
                  <span class="badge badge-neutral">not connected</span>
                {/if}
                {#if s.transport}<span class="badge badge-neutral">{s.transport}</span>{/if}
              </div>
              {#if s.description}<p class="break-words">{s.description}</p>{/if}
              <p class="hint">
                {s.advertised?.length ?? 0} in your tool list{s.callable_count != null ? ` · ${s.callable_count} callable` : ''}{s.sessions
                  ? ` · sessions ${s.sessions}`
                  : ''}{s.managed ? ` · ${s.managed}` : ''}
              </p>
            </div>
            <div class="flex flex-wrap gap-2">
              <button class="btn" onclick={() => pick(s.name)} aria-pressed={picked === s.name}>
                <Wrench size={16} /> Tools
              </button>
              <button class="btn" onclick={() => restart(s.name)}>
                <RotateCw size={16} />
                {restarting === s.name ? 'Really restart?' : 'Restart'}
              </button>
            </div>
          </li>
        {/each}
      </ul>
    {/if}
    <Result result={servers && !servers.ok ? servers : null} />
    {#if servers?.ok && !serverRows.length}<p class="hint">This token sees no servers.</p>{/if}
    {#if restartResult}<Result result={restartResult} />{/if}
  </section>

  {#if picked}
    <section class="card space-y-3" aria-labelledby="tools-title">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 id="tools-title" class="h2">Tools of {picked}</h2>
        <div class="w-full sm:w-64">
          <label class="label" for="tool-filter">Filter</label>
          <input id="tool-filter" class="input" placeholder="name or words" bind:value={toolFilter} />
        </div>
      </div>
      {#if !tools}
        <p class="hint">Loading…</p>
      {:else if tools.ok}
        {#if toolRows.length}
          <ul class="list">
            {#each toolRows as t (t.name)}
              <li class="list-row">
                <div class="min-w-0 space-y-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="mono font-medium break-all">{t.name}</span>
                    {#if t.advertised}<span class="badge badge-ok">in your tool list</span>{/if}
                  </div>
                  {#if t.description}<p class="hint break-words">{t.description}</p>{/if}
                </div>
                <button class="btn max-sm:self-start" onclick={() => open(t)} aria-pressed={detail?.name === t.name}>Schema</button>
              </li>
            {/each}
          </ul>
        {:else}
          <p class="hint">{toolFilter ? 'No tool matches the filter.' : 'This server has no tools for this token.'}</p>
        {/if}
      {:else}
        <Result result={tools} />
      {/if}

      {#if detail}
        <div class="space-y-3 rounded-lg border border-slate-200 p-3 dark:border-slate-800" aria-live="polite">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <h3 class="mono font-medium break-all">{picked}.{detail.name}</h3>
            {#if schema}
              <button class="btn btn-primary" onclick={useInCall}><Play size={16} /> Use in a call</button>
            {/if}
          </div>
          {#if !detail.result}
            <p class="hint">Loading…</p>
          {:else if !detail.result.ok}
            <Result result={detail.result} />
          {:else if schema}
            {#if schema.description}<p class="break-words whitespace-pre-wrap">{schema.description}</p>{/if}
            <pre class="max-h-[28rem] overflow-auto rounded-md bg-slate-100 p-3 break-words whitespace-pre-wrap dark:bg-slate-950">{JSON.stringify(schema.inputSchema ?? schema, null, 2)}</pre>
          {:else}
            <Result result={detail.result} />
          {/if}
        </div>
      {/if}
    </section>
  {/if}

  <section class="card space-y-3" aria-labelledby="skills-title">
    <h2 id="skills-title" class="h2">Skills</h2>
    <p class="hint">Instructions the router serves to its clients. Leave the name empty to list them.</p>
    <form class="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end" onsubmit={readSkill}>
      <div>
        <label class="label" for="skill-name">Skill</label>
        <input id="skill-name" class="input" list="skill-names" placeholder="for example router" bind:value={skillName} />
        <datalist id="skill-names">
          {#each skillNames as n (n)}<option value={n}></option>{/each}
        </datalist>
      </div>
      <div>
        <label class="label" for="skill-file">File (optional)</label>
        <input id="skill-file" class="input" placeholder="a file inside the skill" bind:value={skillFile} />
      </div>
      <button class="btn" type="submit"><BookOpen size={16} /> Read</button>
    </form>
    {#if skill}
      <Result result={skill} empty="The router returned nothing." />
    {:else if skillList}
      <Result result={skillList} empty="The router serves no skills to this token." />
    {/if}
  </section>

  <section class="card space-y-3" aria-labelledby="raw-title">
    <h2 id="raw-title" class="h2">Call a tool</h2>
    <p class="hint">Any tool the router lets this token reach. The answer is the tool's own text.</p>
    <form class="space-y-3" onsubmit={callRaw}>
      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label class="label" for="raw-server">Server (optional)</label>
          <select id="raw-server" class="input" bind:value={raw.server}>
            <option value="">any (the router finds it)</option>
            {#each serverRows as s (s.name)}<option value={s.name}>{s.name}</option>{/each}
          </select>
        </div>
        <div>
          <label class="label" for="raw-tool">Tool</label>
          <input id="raw-tool" class="input" placeholder="for example sandbox_list" required bind:value={raw.tool} />
        </div>
      </div>
      <div>
        <label class="label" for="raw-args">Arguments (JSON object)</label>
        <textarea id="raw-args" class="textarea" rows="5" spellcheck="false" bind:value={raw.args}></textarea>
      </div>
      <button class="btn btn-primary" type="submit" disabled={!raw.tool.trim()}><Play size={16} /> Call</button>
    </form>
    {#if rawError}<p role="alert" class="text-red-700 dark:text-red-300">{rawError}</p>{/if}
    <Result result={rawResult} empty="The tool answered with nothing." />
  </section>
</div>
