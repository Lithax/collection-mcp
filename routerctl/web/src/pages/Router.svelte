<script>
  // The router as seen by this token: its servers (and a restart for each), the tools of one server with their schemas,
  // the skills it serves, and a raw call to any tool it can reach.
  import { onMount } from 'svelte';
  import Play from '@lucide/svelte/icons/play';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import RotateCw from '@lucide/svelte/icons/rotate-cw';
  import Wrench from '@lucide/svelte/icons/wrench';
  import BookOpen from '@lucide/svelte/icons/book-open';
  import Combo from '../components/pick/Combo.svelte';
  import Pick from '../components/pick/Pick.svelte';
  import Result from '../components/Result.svelte';
  import { run } from '../lib/state.svelte.js';
  import { argsUntouched, needsText, serverChoices, skeletonText, skillChoices, skillNames, toolChoices } from '../lib/router.js';

  let servers = $state(null);
  let loading = $state(true);
  let restarting = $state(''); // a server whose restart waits for a second click
  let restartResult = $state(null);

  let toolsByServer = $state({}); // server -> the router's answer to "its tools", read once and kept until that server restarts
  let picked = $state(''); // the server whose tools are listed
  let toolFilter = $state('');
  let detail = $state(null); // { name, result } for the tool whose schema is open

  let skillList = $state(null);
  let skillName = $state('');
  let skillFile = $state('');
  let skill = $state(null);

  let raw = $state({ server: '', tool: '', args: '{}' });
  let filled = $state(''); // the arguments the page wrote itself, so choosing another tool never replaces what was typed over them
  let toolHelp = $state('');
  let rawResult = $state(null);
  let rawError = $state('');

  const serverRows = $derived(servers?.ok && Array.isArray(servers.data) ? servers.data : []);
  const tools = $derived(picked ? (toolsByServer[picked] ?? null) : null);
  const toolRows = $derived.by(() => {
    const all = tools?.ok && Array.isArray(tools.data) ? tools.data : [];
    const needle = toolFilter.trim().toLowerCase();
    return needle ? all.filter((t) => `${t.name} ${t.description}`.toLowerCase().includes(needle)) : all;
  });
  const schema = $derived(detail?.result?.ok && detail.result.data && typeof detail.result.data === 'object' ? detail.result.data : null);

  const skillOptions = $derived(skillChoices(skillNames(skillList?.ok && typeof skillList.data === 'string' ? skillList.data : '')));
  const rawServerOptions = $derived(serverChoices(serverRows, 'Any server (the router finds it)'));
  const rawTools = $derived(raw.server ? (toolsByServer[raw.server] ?? null) : null);
  const rawToolOptions = $derived(rawTools?.ok && Array.isArray(rawTools.data) ? toolChoices(rawTools.data) : []);
  const rawToolEmpty = $derived(
    !raw.server
      ? 'Type the tool’s name and choose it, or choose a server first to see its tools.'
      : !rawTools
        ? 'Loading the tools…'
        : rawTools.ok
          ? 'No tool matches. Type the name to use it anyway.'
          : 'The tools could not be listed. Type the name to use it anyway.',
  );

  async function loadServers() {
    loading = true;
    servers = await run('router.servers');
    loading = false;
  }
  onMount(() => {
    loadServers();
    run('router.skills').then((r) => (skillList = r));
  });

  /** The tools of one server, asked once: a later look at the same server reuses the answer. */
  async function loadTools(name) {
    if (toolsByServer[name]?.ok) return;
    toolsByServer[name] = undefined;
    toolsByServer[name] = await run('router.tools', { server: name });
  }

  async function restart(name) {
    if (restarting !== name) {
      restarting = name;
      return;
    }
    restarting = '';
    restartResult = await run('router.restart', { server: name });
    toolsByServer[name] = undefined; // a restarted server may offer other tools
    await loadServers();
  }

  async function pick(name) {
    picked = name;
    detail = null;
    toolFilter = '';
    await loadTools(name);
  }

  async function open(tool) {
    detail = { name: tool.name, result: null };
    detail = { name: tool.name, result: await run('router.tool', { server: picked, tool: tool.name }) };
  }

  function useInCall() {
    raw.server = picked;
    raw.tool = detail.name;
    raw.args = skeletonText(schema?.inputSchema);
    filled = raw.args;
    toolHelp = needsText(schema?.inputSchema);
    rawResult = null;
    rawError = '';
    document.getElementById('raw-title')?.scrollIntoView({ behavior: 'smooth' });
  }

  // -- skills

  async function readSkill() {
    skill = await run('router.skills', { name: skillName || null, file: (skillName && skillFile.trim()) || null });
  }
  function chooseSkill(name) {
    skillName = name;
    skillFile = '';
    return readSkill();
  }

  // -- a call by hand

  function chooseRawServer(name) {
    raw.server = name;
    raw.tool = '';
    toolHelp = '';
    rawResult = null;
    rawError = '';
    if (name) loadTools(name);
  }

  /** A chosen tool: say what it needs and, if nothing was typed over the arguments, start them from its schema. */
  async function chooseRawTool(name) {
    raw.tool = name;
    toolHelp = '';
    rawResult = null;
    rawError = '';
    if (!raw.server || !name) return;
    const result = await run('router.tool', { server: raw.server, tool: name });
    if (raw.tool !== name || !result.ok || !result.data || typeof result.data !== 'object') return; // not the tool shown any more, or not one the router knows
    toolHelp = needsText(result.data.inputSchema);
    if (argsUntouched(raw.args, filled)) {
      raw.args = skeletonText(result.data.inputSchema);
      filled = raw.args;
    }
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
    <p class="hint">Instructions the router serves to its clients. Choose one to read it, or the first choice for the list.</p>
    <form
      class="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
      onsubmit={(event) => {
        event.preventDefault();
        readSkill();
      }}
    >
      <div>
        <label class="label" for="skill-name">Skill</label>
        <Pick id="skill-name" bind:value={skillName} options={skillOptions} onchange={chooseSkill} />
      </div>
      <div>
        <label class="label" for="skill-file">File of that skill (optional)</label>
        <input id="skill-file" class="input" placeholder="a file inside the skill" disabled={!skillName} bind:value={skillFile} />
      </div>
      <button class="btn" type="submit" disabled={!skillName || !skillFile.trim()}><BookOpen size={16} /> Read the file</button>
    </form>
    {#if skill}
      <Result result={skill} empty="The router returned nothing." />
    {:else if skillList}
      <Result result={skillList} empty="The router serves no skills to this token." />
    {/if}
  </section>

  <section class="card space-y-3" aria-labelledby="raw-title">
    <h2 id="raw-title" class="h2">Call a tool</h2>
    <p class="hint">
      Any tool the router lets this token reach. Choose a server, then one of its tools: the arguments start from what the tool needs.
      The answer is the tool's own text.
    </p>
    <form class="space-y-3" onsubmit={callRaw}>
      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label class="label" for="raw-server">Server</label>
          <Pick id="raw-server" bind:value={raw.server} options={rawServerOptions} onchange={chooseRawServer} />
        </div>
        <div>
          <label class="label" for="raw-tool">Tool</label>
          <Combo
            id="raw-tool"
            bind:value={raw.tool}
            options={rawToolOptions}
            placeholder={raw.server ? 'Choose a tool…' : 'Type or choose a tool…'}
            searchPlaceholder="Search, or type the tool’s name"
            empty={rawToolEmpty}
            onchange={chooseRawTool}
          />
          {#if toolHelp}<p class="hint mt-1 break-words">{toolHelp}</p>{/if}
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
