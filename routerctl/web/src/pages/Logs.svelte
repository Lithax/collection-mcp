<script>
  // Live log view: streams recent router runtime messages and redacted tool-call logs from the admin API.
  // Polls incrementally with `after=seq` while Live is on; needs an admin token (--use admin).
  import { onDestroy, onMount, tick } from 'svelte';
  import Activity from '@lucide/svelte/icons/activity';
  import LockKeyhole from '@lucide/svelte/icons/lock-keyhole';
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  import RefreshCw from '@lucide/svelte/icons/refresh-cw';
  import Trash2 from '@lucide/svelte/icons/trash-2';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import Pick from '../components/pick/Pick.svelte';
  import Result from '../components/Result.svelte';
  import { run } from '../lib/state.svelte.js';
  import { extractLogServers, levelBadgeClass, mergeLogEntries, shortTime } from '../lib/logs.js';

  const SOURCE_OPTIONS = [
    { value: 'all', label: 'All sources' },
    { value: 'call', label: 'Tool calls' },
    { value: 'router', label: 'Router events' },
  ];
  const LEVEL_OPTIONS = [
    { value: 'all', label: 'All levels' },
    { value: 'error', label: 'Errors' },
    { value: 'warn', label: 'Warnings' },
    { value: 'info', label: 'Info' },
  ];

  let entries = $state([]);
  let knownServers = $state([]);
  let lastSeq = $state(0);
  let totalInBuffer = $state(0);
  let source = $state('all');
  let level = $state('all');
  let server = $state('');
  let query = $state('');
  let live = $state(true);
  let autoScroll = $state(true);
  let loading = $state(true);
  let errorResult = $state(null);
  let scrollEl = $state(null);

  let timer = null;
  let inFlight = false;

  const serverOptions = $derived([
    { value: '', label: 'All servers' },
    ...extractLogServers(entries, knownServers).map((name) => ({ value: name, label: name })),
  ]);

  const errorCount = $derived(entries.filter((e) => e.level === 'error').length);
  const warnCount = $derived(entries.filter((e) => e.level === 'warn').length);

  function buildArgs(after) {
    const args = { after, limit: 200 };
    if (source && source !== 'all') args.source = source;
    if (level && level !== 'all') args.level = level;
    if (server) args.server = server;
    if (query.trim()) args.q = query.trim();
    return args;
  }

  async function fetchLogs({ reset = false } = {}) {
    if (inFlight) return;
    inFlight = true;
    if (reset) loading = true;
    try {
      const r = await run('admin.logs', buildArgs(reset ? 0 : lastSeq));
      if (!r.ok) {
        errorResult = r;
        live = false;
        return;
      }
      errorResult = null;
      const incoming = Array.isArray(r.data?.entries) ? r.data.entries : [];
      const nextSeq = typeof r.data?.seq === 'number' ? r.data.seq : lastSeq;
      totalInBuffer = typeof r.data?.total === 'number' ? r.data.total : totalInBuffer;
      if (reset) entries = incoming;
      else if (incoming.length) entries = mergeLogEntries(entries, incoming);
      lastSeq = nextSeq;
      if (autoScroll && scrollEl && (reset || incoming.length)) {
        await tick();
        scrollEl.scrollTop = scrollEl.scrollHeight;
      }
    } finally {
      inFlight = false;
      loading = false;
    }
  }

  function applyFilters() {
    fetchLogs({ reset: true });
  }

  function clearView() {
    entries = [];
  }

  function toggleLive() {
    live = !live;
    if (live) fetchLogs({ reset: false });
  }

  onMount(async () => {
    const srv = await run('admin.servers');
    if (srv.ok && Array.isArray(srv.data)) {
      knownServers = srv.data.map((s) => s.name);
    }
    await fetchLogs({ reset: true });
    timer = setInterval(() => {
      if (live && !document.hidden && !errorResult) fetchLogs({ reset: false });
    }, 2000);
  });

  onDestroy(() => {
    if (timer) clearInterval(timer);
  });
</script>

<div class="space-y-6">
  <div class="flex flex-wrap items-start justify-between gap-3">
    <div>
      <h1 class="h1">Logs</h1>
      <p class="hint mt-1">Live router activity and redacted tool calls from the router’s buffer. Needs an admin token.</p>
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <button class="btn {live ? 'btn-primary' : ''}" type="button" aria-pressed={live} onclick={toggleLive} disabled={!!errorResult}>
        {#if live}<Pause size={16} /> Pause{:else}<Play size={16} /> Live{/if}
      </button>
      <button class="btn" type="button" onclick={() => fetchLogs({ reset: true })} disabled={loading}>
        <RefreshCw size={16} class={loading ? 'animate-spin' : ''} /> Refresh
      </button>
      <button class="btn" type="button" onclick={clearView} disabled={!entries.length}>
        <Trash2 size={16} /> Clear
      </button>
    </div>
  </div>

  {#if loading && !entries.length && !errorResult}
    <p class="hint">Loading…</p>
  {:else if errorResult}
    <section class="card space-y-3" aria-labelledby="logs-gate-title">
      <h2 id="logs-gate-title" class="h2 flex items-center gap-2">
        <LockKeyhole size={16} /> The router would not show its logs to this profile
      </h2>
      <Result result={errorResult} />
      <p>
        Live logs are served from the admin API, which requires a token issued with <span class="mono">--use admin</span> (or a
        router version that exposes <span class="mono">/admin/logs</span>). Choose an admin profile in the menu at the top and press Refresh.
      </p>
    </section>
  {:else}
    <section class="card space-y-3" aria-label="Log filters">
      <form
        class="grid gap-3 sm:grid-cols-2 lg:grid-cols-[10rem_9rem_10rem_1fr_auto] lg:items-end"
        onsubmit={(e) => {
          e.preventDefault();
          applyFilters();
        }}
      >
        <div>
          <label class="label" for="log-source">Source</label>
          <Pick id="log-source" bind:value={source} options={SOURCE_OPTIONS} onchange={applyFilters} />
        </div>
        <div>
          <label class="label" for="log-level">Level</label>
          <Pick id="log-level" bind:value={level} options={LEVEL_OPTIONS} onchange={applyFilters} />
        </div>
        <div>
          <label class="label" for="log-server">Server</label>
          <Pick id="log-server" bind:value={server} options={serverOptions} onchange={applyFilters} />
        </div>
        <div>
          <label class="label" for="log-search">Search</label>
          <input id="log-search" class="input" placeholder="tool, message, chat, error…" bind:value={query} />
        </div>
        <button class="btn" type="submit">Apply</button>
      </form>

      <div class="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
        <div class="flex flex-wrap items-center gap-2 text-xs text-muted-foreground" aria-live="polite">
          <span class="badge {live ? 'badge-ok' : 'badge-neutral'}">
            <Activity size={12} class="mr-1" /> {live ? 'Live' : 'Paused'}
          </span>
          <span>{entries.length} shown{totalInBuffer ? ` · ${totalInBuffer} buffered` : ''}</span>
          {#if errorCount}<span class="badge badge-bad">{errorCount} {errorCount === 1 ? 'error' : 'errors'}</span>{/if}
          {#if warnCount}<span class="badge badge-warn">{warnCount} {warnCount === 1 ? 'warning' : 'warnings'}</span>{/if}
        </div>
        <label class="flex items-center gap-2 text-xs">
          <Switch size="sm" bind:checked={autoScroll} aria-label="Auto-scroll" />
          Auto-scroll
        </label>
      </div>
    </section>

    <section class="card p-0 overflow-hidden" aria-label="Log output">
      {#if !entries.length}
        <div class="p-6 text-center space-y-1">
          <p class="font-medium">No matching log entries yet</p>
          <p class="hint">Tool calls and router events will appear here automatically while Live is on.</p>
        </div>
      {:else}
        <div bind:this={scrollEl} class="max-h-[65vh] overflow-y-auto divide-y divide-border" data-testid="log-stream">
          {#each entries as entry (`${entry.seq}:${entry.ts}:${entry.source}`)}
            <div class="flex flex-col gap-1 px-3 py-2 sm:flex-row sm:items-baseline sm:gap-3 hover:bg-muted/40">
              <div class="flex shrink-0 items-center gap-2">
                <span class="mono text-muted-foreground tabular-nums">{shortTime(entry.ts)}</span>
                <span class="badge {levelBadgeClass(entry.level)} uppercase">{entry.level}</span>
                <span class="badge badge-neutral">{entry.source}</span>
              </div>
              {#if entry.source === 'call' && entry.target}
                <div class="min-w-0 flex-1 space-y-0.5">
                  <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span class="mono font-medium break-all">{entry.target}</span>
                    {#if entry.chat}<span class="mono text-muted-foreground">{entry.chat}</span>{/if}
                    {#if entry.result}
                      <span class="mono {entry.level === 'error' ? 'text-destructive' : entry.level === 'warn' ? 'text-amber-700 dark:text-amber-300' : 'text-emerald-700 dark:text-emerald-300'} break-all">
                        {entry.result}
                      </span>
                    {/if}
                    {#if entry.ms != null}<span class="mono text-muted-foreground tabular-nums">{entry.ms}ms</span>{/if}
                  </div>
                  {#if entry.args && entry.args !== '-'}
                    <p class="mono text-muted-foreground break-words">{entry.args}</p>
                  {/if}
                </div>
              {:else}
                <p class="mono min-w-0 flex-1 break-words whitespace-pre-wrap">{entry.message}</p>
              {/if}
            </div>
          {/each}
        </div>
      {/if}
    </section>
  {/if}
</div>
