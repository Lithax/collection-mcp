<script>
  // Read-only inspector for any token (active, expired, or revoked).
  // Shows metadata, the 3-layer permission stack (Identity -> Connection -> Token),
  // and computed effective access across the router catalog or admin API.
  import Ban from '@lucide/svelte/icons/ban';
  import Check from '@lucide/svelte/icons/check';
  import ChevronRight from '@lucide/svelte/icons/chevron-right';
  import X from '@lucide/svelte/icons/x';
  import * as Collapsible from '$lib/components/ui/collapsible/index.js';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import AvatarIcon from './AvatarIcon.svelte';
  import { expiryText, isDeny, tokenTone } from '../../lib/admin.js';
  import { when } from '../../lib/format.js';
  import { inspectToken } from '../../lib/tokens.js';

  let {
    open = $bindable(false),
    token = null,
    connection = null,
    identity = null,
    catalog = [],
    onrevoke = null,
  } = $props();

  let expandedServers = $state({});

  const report = $derived(token ? inspectToken(token, connection, identity, catalog) : null);

  function layerTone(mode, disabled) {
    if (disabled || mode === 'empty') return 'badge-bad';
    if (mode === 'all') return 'badge-ok';
    if (mode === 'scoped') return 'badge-warn';
    return 'badge-neutral';
  }

  function serverTone(status) {
    if (status === 'all') return 'badge-ok';
    if (status === 'partial' || status === 'unloaded_allowed') return 'badge-warn';
    return 'badge-bad';
  }

  function serverLabel(s) {
    if (!s.loaded) return s.status === 'unloaded_allowed' ? 'allowed (not loaded)' : 'blocked (not loaded)';
    if (s.toolCount === 0) return s.status === 'all' ? 'allowed (no tools listed)' : 'blocked';
    if (s.status === 'all') return `all ${s.toolCount} tools`;
    if (s.status === 'partial') return `${s.allowedTools.length} / ${s.toolCount} tools`;
    return `0 / ${s.toolCount} tools`;
  }
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="flex max-h-[88vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
    {#if token && report}
      <Dialog.Header class="border-b px-5 py-4">
        <div class="flex items-start gap-3">
          <AvatarIcon
            icon={connection?.icon}
            kind="connection"
            name={connection?.name ?? token.connection}
            context={{ profile: connection?.profile, group: connection?.group }}
            size="lg"
          />
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <Dialog.Title class="mono text-base font-semibold">{token.id}</Dialog.Title>
              <span class="badge {tokenTone(report.tokenState)}">{report.tokenState}</span>
              <span class="badge badge-neutral">{report.use}</span>
              {#if token.label}<span class="badge badge-neutral">{token.label}</span>{/if}
            </div>
            <Dialog.Description class="mt-0">
              {token.identity}/{token.connection}
              {#if connection?.profile}· profile {connection.profile}{/if}
            </Dialog.Description>
          </div>
        </div>
      </Dialog.Header>

      <div class="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
        {#if report.blockers.length}
          <div class="rounded-lg border border-red-300/70 bg-red-50/70 p-3 text-xs text-red-900 dark:border-red-500/30 dark:bg-red-950/35 dark:text-red-200">
            <p class="font-medium">Cannot authenticate right now</p>
            <ul class="mt-1 list-disc space-y-0.5 pl-4">
              {#each report.blockers as b, idx (idx)}<li>{b}</li>{/each}
            </ul>
            <p class="mt-1.5 opacity-80">Effective access below shows what its grant layers allow.</p>
          </div>
        {/if}

        <dl class="grid grid-cols-2 gap-x-4 gap-y-2 rounded-lg border bg-muted/30 p-3 text-xs sm:grid-cols-3">
          <div>
            <dt class="text-muted-foreground">Identity</dt>
            <dd class="mt-0.5 font-medium break-words">{token.identity || '(none)'}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Connection</dt>
            <dd class="mt-0.5 font-medium break-words">{token.connection || '(none)'}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Use</dt>
            <dd class="mt-0.5 font-medium">{report.use}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Issued</dt>
            <dd class="mt-0.5 break-words">{token.created ? when(token.created) : 'Unknown'}</dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Expires</dt>
            <dd class="mt-0.5">
              {#if token.expires}
                <span class="font-medium">{expiryText(token.expires)}</span>
                <span class="block text-[11px] text-muted-foreground">{when(token.expires)}</span>
              {:else}
                Never
              {/if}
            </dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Last used</dt>
            <dd class="mt-0.5 break-words">{token.last_used ? when(token.last_used) : 'Never'}</dd>
          </div>
        </dl>

        <section class="space-y-2">
          <h3 class="text-sm font-semibold">Permission layers</h3>
          <p class="hint">Every layer must allow a call. Narrower layers can only restrict what sits above them.</p>
          <ol class="space-y-2">
            {#each report.layers as layer (layer.key)}
              <li class="rounded-lg border p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="text-xs font-medium break-words">{layer.label}</span>
                  <div class="flex flex-wrap items-center gap-1.5">
                    {#if layer.disabled}
                      <span class="badge badge-bad">inactive</span>
                    {/if}
                    <span class="badge {layerTone(layer.mode, layer.disabled)}">{layer.summary}</span>
                  </div>
                </div>
                {#if layer.grants && layer.grants.length}
                  <div class="mt-2 flex flex-wrap gap-1.5">
                    {#each layer.grants as g, idx (`${g}-${idx}`)}
                      <span
                        class="mono inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] {isDeny(g)
                          ? 'border-red-300 bg-red-50 text-red-800 dark:border-red-500/35 dark:bg-red-950/40 dark:text-red-200'
                          : 'border-border bg-muted/60 text-foreground'}"
                      >
                        {g}
                      </span>
                    {/each}
                  </div>
                {/if}
              </li>
            {/each}
          </ol>
        </section>

        <section class="space-y-2">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h3 class="text-sm font-semibold">Effective access</h3>
            {#if report.use === 'mcp' && report.servers.length}
              <span class="hint">
                {report.summary.allowedTools} / {report.summary.totalTools} loaded tools across
                {report.summary.allowedServers} / {report.summary.totalServers} servers
              </span>
            {/if}
          </div>

          {#if report.use === 'admin' && report.admin}
            <div class="grid gap-2 sm:grid-cols-2">
              <div class="flex items-center justify-between rounded-lg border px-3 py-2 text-xs">
                <span class="mono font-medium">admin.read</span>
                {#if report.admin.read}
                  <span class="badge badge-ok inline-flex items-center gap-1"><Check size={12} /> allowed</span>
                {:else}
                  <span class="badge badge-bad inline-flex items-center gap-1"><X size={12} /> denied</span>
                {/if}
              </div>
              <div class="flex items-center justify-between rounded-lg border px-3 py-2 text-xs">
                <span class="mono font-medium">admin.write</span>
                {#if report.admin.write}
                  <span class="badge badge-ok inline-flex items-center gap-1"><Check size={12} /> allowed</span>
                {:else}
                  <span class="badge badge-bad inline-flex items-center gap-1"><X size={12} /> denied</span>
                {/if}
              </div>
            </div>
          {:else if report.use === 'mcp'}
            {#if report.servers.length}
              <ul class="space-y-1.5">
                {#each report.servers as s (s.name)}
                  <li class="rounded-lg border">
                    {#if s.loaded && s.toolCount > 0}
                      <Collapsible.Root
                        open={!!expandedServers[s.name]}
                        onOpenChange={(isOpen) => (expandedServers[s.name] = isOpen)}
                      >
                        <div class="flex items-center justify-between gap-2 px-3 py-2">
                          <Collapsible.Trigger class="flex min-w-0 flex-1 items-center gap-1.5 text-left text-xs font-medium">
                            <ChevronRight
                              size={14}
                              class="shrink-0 text-muted-foreground transition-transform {expandedServers[s.name] ? 'rotate-90' : ''}"
                            />
                            <span class="mono truncate">{s.name}</span>
                            {#if s.disabled}<span class="badge badge-neutral">disabled</span>{/if}
                          </Collapsible.Trigger>
                          <span class="badge shrink-0 {serverTone(s.status)}">{serverLabel(s)}</span>
                        </div>
                        <Collapsible.Content>
                          <div class="space-y-2 border-t px-3 py-2 text-[11px]">
                            {#if s.allowedTools.length}
                              <div class="flex flex-wrap gap-1">
                                {#each s.allowedTools as t (t)}
                                  <span class="mono inline-flex items-center gap-1 rounded border border-emerald-300/70 bg-emerald-50/70 px-1.5 py-0.5 text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-950/35 dark:text-emerald-200">
                                    <Check size={10} /> {t}
                                  </span>
                                {/each}
                              </div>
                            {/if}
                            {#if s.deniedTools.length}
                              <div class="flex flex-wrap gap-1">
                                {#each s.deniedTools as t (t)}
                                  <span class="mono inline-flex items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 text-muted-foreground line-through">
                                    <X size={10} /> {t}
                                  </span>
                                {/each}
                              </div>
                            {/if}
                          </div>
                        </Collapsible.Content>
                      </Collapsible.Root>
                    {:else}
                      <div class="flex items-center justify-between gap-2 px-3 py-2 text-xs">
                        <div class="flex min-w-0 items-center gap-2">
                          <span class="mono truncate font-medium">{s.name}</span>
                          {#if s.disabled}<span class="badge badge-neutral">disabled</span>{/if}
                        </div>
                        <span class="badge shrink-0 {serverTone(s.status)}">{serverLabel(s)}</span>
                      </div>
                    {/if}
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="hint">No server catalog loaded yet. Effective access still follows the grant layers above.</p>
            {/if}
          {/if}

          {#if report.note}
            <p class="hint rounded-lg border border-dashed bg-muted/20 px-3 py-2">{report.note}</p>
          {/if}
        </section>
      </div>

      <Dialog.Footer class="border-t px-5 py-3">
        {#if report.tokenState === 'active' && onrevoke}
          <button
            class="btn btn-danger mr-auto"
            type="button"
            onclick={() => {
              const target = token;
              open = false;
              onrevoke(target);
            }}
          >
            <Ban size={15} /> Revoke token
          </button>
        {/if}
        <button class="btn" type="button" onclick={() => (open = false)}>Close</button>
      </Dialog.Footer>
    {/if}
  </Dialog.Content>
</Dialog.Root>
