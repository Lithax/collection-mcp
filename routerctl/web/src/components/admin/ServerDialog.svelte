<script>
  // Structured servers.json editor dialog. Every router server field has a typed control, switch, picker, or row editor —
  // never a raw JSON textarea. Secret headers/env values arrive masked and stay intact unless replaced.
  import { untrack } from 'svelte';
  import Save from '@lucide/svelte/icons/save';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import Pick from '../pick/Pick.svelte';
  import Result from '../Result.svelte';
  import KvEditor from './KvEditor.svelte';
  import ListEditor from './ListEditor.svelte';
  import { run } from '../../lib/state.svelte.js';
  import { configToDraft, defaultServerDraft, draftToConfig, validateServerDraft } from '../../lib/servers.js';

  let { open = $bindable(false), serverName = '', catalog = [], onsaved = () => {} } = $props();

  const MODES = [
    { value: 'http', label: 'Remote HTTP / SSE' },
    { value: 'stdio', label: 'Stdio command' },
    { value: 'managed', label: 'Managed local' },
  ];
  const TRANSPORTS = [
    { value: 'http', label: 'Streamable HTTP' },
    { value: 'sse', label: 'SSE' },
  ];
  const SESSION_MODES = [
    { value: 'auto', label: 'Auto (per client)' },
    { value: 'per_client', label: 'Per client' },
    { value: 'shared', label: 'Shared single session' },
  ];
  const ASSERTION_MODES = [
    { value: '', label: 'Follow router default' },
    { value: 'on', label: 'Always send signed assertion' },
    { value: 'off', label: 'Never send signed assertion' },
  ];
  const ENTRY_KINDS = [
    { value: 'entry', label: 'Python script (entry)' },
    { value: 'module', label: 'Python module (module)' },
  ];

  let draft = $state(defaultServerDraft());
  let loading = $state(false);
  let saving = $state(false);
  let error = $state('');
  let result = $state(null);

  const editing = $derived(Boolean(serverName));
  const toolSuggestions = $derived(
    (Array.isArray(catalog) ? catalog : [])
      .find((s) => s.name === (editing ? serverName : draft.name))
      ?.tools?.map((t) => t.name) ?? [],
  );

  async function init() {
    error = '';
    result = null;
    if (!serverName) {
      draft = defaultServerDraft();
      loading = false;
      return;
    }
    loading = true;
    const r = await run('admin.server_config', { server: serverName });
    loading = false;
    if (!r.ok) {
      result = r;
      return;
    }
    draft = configToDraft(r.data.name || serverName, r.data.config, {
      maskedHeaders: r.data.masked_headers || [],
      maskedEnv: r.data.masked_env || [],
    });
  }

  $effect(() => {
    if (!open) return;
    untrack(() => init());
  });

  async function save(event) {
    event.preventDefault();
    error = '';
    result = null;
    const problem = validateServerDraft(draft, { isNew: !editing });
    if (problem) {
      error = problem;
      return;
    }
    const targetName = editing ? serverName : draft.name.trim();
    const config = draftToConfig(draft);
    saving = true;
    const r = await run('admin.set_server', { server: targetName, config });
    saving = false;
    if (r.ok) {
      open = false;
      await onsaved(r);
    } else {
      result = r;
    }
  }
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="flex max-h-[88vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
    <Dialog.Header class="shrink-0 border-b px-6 pt-5 pb-4">
      <Dialog.Title>{editing ? `Edit server ${serverName}` : 'Add server'}</Dialog.Title>
      <Dialog.Description>
        Writes directly to <span class="mono">servers.json</span> (with a backup). Existing masked secrets stay unchanged unless replaced.
      </Dialog.Description>
    </Dialog.Header>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
    {#if loading}
      <p class="hint py-4">Loading server configuration…</p>
    {:else}
      <form id="server-form" class="space-y-4" onsubmit={save}>
        <div class="grid gap-3 sm:grid-cols-[12rem_1fr]">
          <div>
            <label class="label" for="srv-name">Server name</label>
            <input
              id="srv-name"
              class="input mono"
              bind:value={draft.name}
              placeholder="sandbox"
              autocomplete="off"
              disabled={editing}
            />
          </div>
          <div>
            <span class="label">Server type</span>
            <div class="flex flex-wrap gap-1.5" role="group" aria-label="Server type">
              {#each MODES as m (m.value)}
                <button
                  type="button"
                  class="btn h-9 whitespace-nowrap px-3 text-xs {draft.mode === m.value ? 'btn-primary' : ''}"
                  aria-pressed={draft.mode === m.value}
                  onclick={() => (draft.mode = m.value)}
                >
                  {m.label}
                </button>
              {/each}
            </div>
          </div>
        </div>

        <div>
          <label class="label" for="srv-desc">Description</label>
          <input
            id="srv-desc"
            class="input"
            bind:value={draft.description}
            placeholder="What this server provides"
            autocomplete="off"
          />
        </div>

        {#if draft.mode === 'http'}
          <fieldset class="space-y-3 rounded-lg border p-3">
            <legend class="px-1 text-xs font-medium text-muted-foreground">HTTP / SSE connection</legend>
            <div>
              <label class="label" for="srv-url">Endpoint URL</label>
              <input id="srv-url" class="input mono" bind:value={draft.url} placeholder="http://127.0.0.1:9000/mcp" autocomplete="off" />
            </div>
            <div class="grid gap-3 sm:grid-cols-2">
              <div>
                <label class="label" for="srv-transport">Transport</label>
                <Pick id="srv-transport" bind:value={draft.transport} options={TRANSPORTS} />
              </div>
              <div>
                <label class="label" for="srv-sessions">Upstream sessions</label>
                <Pick id="srv-sessions" bind:value={draft.sessions} options={SESSION_MODES} />
              </div>
            </div>
            <div>
              <label class="label" for="srv-manifest">Manifest URL (optional)</label>
              <input id="srv-manifest" class="input mono" bind:value={draft.manifestUrl} placeholder="https://host/.well-known/mcp-manifest.json" autocomplete="off" />
            </div>
            <div>
              <span class="label">Headers</span>
              <KvEditor
                bind:rows={draft.headers}
                keyPlaceholder="Header-Name"
                valuePlaceholder="Bearer ${'{'}ENV_VAR{'}'}"
                addLabel="Add header"
                empty="No custom headers."
              />
            </div>
          </fieldset>
        {:else if draft.mode === 'stdio'}
          <fieldset class="space-y-3 rounded-lg border p-3">
            <legend class="px-1 text-xs font-medium text-muted-foreground">Stdio process</legend>
            <div class="grid gap-3 sm:grid-cols-2">
              <div>
                <label class="label" for="srv-cmd">Command</label>
                <input id="srv-cmd" class="input mono" bind:value={draft.command} placeholder="npx" autocomplete="off" />
              </div>
              <div>
                <label class="label" for="srv-cwd">Working directory (optional)</label>
                <input id="srv-cwd" class="input mono" bind:value={draft.cwd} placeholder="/path/to/project" autocomplete="off" />
              </div>
            </div>
            <div>
              <span class="label">Arguments</span>
              <ListEditor bind:items={draft.args} placeholder="--flag" addLabel="Add arg" empty="No arguments." />
            </div>
            <div>
              <span class="label">Environment variables</span>
              <KvEditor
                bind:rows={draft.env}
                keyPlaceholder="VAR_NAME"
                valuePlaceholder="${'{'}HOST_VAR{'}'}"
                addLabel="Add env var"
                empty="No extra environment variables."
              />
            </div>
          </fieldset>
        {:else}
          <fieldset class="space-y-3 rounded-lg border p-3">
            <legend class="px-1 text-xs font-medium text-muted-foreground">Managed local Python server</legend>
            <div>
              <label class="label" for="srv-path">Project path</label>
              <input id="srv-path" class="input mono" bind:value={draft.path} placeholder="~/mcp/my-server" autocomplete="off" />
            </div>
            <div class="grid gap-3 sm:grid-cols-2">
              <div>
                <label class="label" for="srv-entry-kind">Launch target</label>
                <Pick id="srv-entry-kind" bind:value={draft.entryKind} options={ENTRY_KINDS} />
              </div>
              <div>
                {#if draft.entryKind === 'module'}
                  <label class="label" for="srv-module">Python module</label>
                  <input id="srv-module" class="input mono" bind:value={draft.module} placeholder="pkg.server" autocomplete="off" />
                {:else}
                  <label class="label" for="srv-entry">Entry script</label>
                  <input id="srv-entry" class="input mono" bind:value={draft.entry} placeholder="server.py" autocomplete="off" />
                {/if}
              </div>
            </div>
            <div class="grid gap-3 sm:grid-cols-[1fr_9rem]">
              <div>
                <label class="label" for="srv-m-url">Loopback URL (optional — omit for stdio)</label>
                <input id="srv-m-url" class="input mono" bind:value={draft.url} placeholder="http://127.0.0.1:9100/mcp" autocomplete="off" />
              </div>
              <div>
                <label class="label" for="srv-timeout">Start timeout (s)</label>
                <input id="srv-timeout" class="input mono" type="number" min="1" max="120" bind:value={draft.startTimeout} />
              </div>
            </div>
            <div>
              <span class="label">Arguments</span>
              <ListEditor bind:items={draft.args} placeholder="--port" addLabel="Add arg" empty="No arguments." />
            </div>
            <div>
              <span class="label">Inherit env vars from router</span>
              <ListEditor bind:items={draft.inheritEnv} placeholder="API_KEY" addLabel="Add var" empty="None inherited." />
            </div>
            <div>
              <span class="label">Extra environment variables</span>
              <KvEditor
                bind:rows={draft.env}
                keyPlaceholder="VAR_NAME"
                valuePlaceholder="${'{'}HOST_VAR{'}'}"
                addLabel="Add env var"
                empty="No extra environment variables."
              />
            </div>
            <label class="flex items-center gap-2">
              <Switch bind:checked={draft.autostart} aria-label="Autostart with router" />
              Start automatically when the router boots
            </label>
          </fieldset>
        {/if}

        <fieldset class="space-y-3 rounded-lg border p-3">
          <legend class="px-1 text-xs font-medium text-muted-foreground">Tool ceiling (global across all identities)</legend>
          <div>
            <span class="label">Allow tools (empty = allow all except denied)</span>
            <ListEditor
              bind:items={draft.allowTools}
              placeholder="read_*"
              addLabel="Add pattern"
              empty="All tools allowed."
              suggestions={toolSuggestions}
            />
          </div>
          <div>
            <span class="label">Deny tools (always blocked)</span>
            <ListEditor
              bind:items={draft.denyTools}
              placeholder="delete_*"
              addLabel="Add deny"
              empty="Nothing blocked."
              tone="badge-bad"
              suggestions={toolSuggestions}
            />
          </div>
        </fieldset>

        <fieldset class="space-y-3 rounded-lg border p-3">
          <legend class="px-1 text-xs font-medium text-muted-foreground">Behavior &amp; skills</legend>
          <div class="grid gap-3 sm:grid-cols-2">
            <div>
              <label class="label" for="srv-assert">Signed identity assertion</label>
              <Pick id="srv-assert" bind:value={draft.identityAssertion} options={ASSERTION_MODES} />
            </div>
            <div class="flex flex-col justify-end gap-2 pb-1">
              <label class="flex items-center gap-2">
                <Switch bind:checked={draft.disabled} aria-label="Disabled" />
                Disabled
              </label>
              <label class="flex items-center gap-2">
                <Switch bind:checked={draft.notices} aria-label="Allow notices" />
                Allow notices
              </label>
            </div>
          </div>
          <label class="flex items-center gap-2">
            <Switch bind:checked={draft.skillsEnabled} aria-label="Enable upstream skills" />
            Allow hash-pinned upstream skills
          </label>
          {#if draft.skillsEnabled}
            <div>
              <span class="label">Skill pins (skill name → sha256:…)</span>
              <KvEditor
                bind:rows={draft.skillPins}
                keyPlaceholder="skill-name"
                valuePlaceholder="sha256:..."
                addLabel="Add pin"
                empty="No pinned upstream skills."
              />
            </div>
          {/if}
        </fieldset>

        {#if error}<p class="text-destructive" role="alert">{error}</p>{/if}
        <Result result={result && !result.ok ? result : null} />
      </form>
    {/if}
    </div>

    <Dialog.Footer class="shrink-0 border-t px-6 py-4">
      <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
      <button class="btn btn-primary" type="submit" form="server-form" disabled={saving || loading}>
        <Save size={16} /> {editing ? 'Save server' : 'Add server'}
      </button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
