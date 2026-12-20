<script>
  // Terminal: run a command in a sandbox and read its answer, ask first whether the server would allow it, and look at or
  // reset the shell sessions (a session keeps its folder and exported variables between commands).
  import Play from '@lucide/svelte/icons/play';
  import ShieldCheck from '@lucide/svelte/icons/shield-check';
  import Eraser from '@lucide/svelte/icons/eraser';
  import RotateCcw from '@lucide/svelte/icons/rotate-ccw';
  import ListChecks from '@lucide/svelte/icons/list-checks';
  import Result from '../components/Result.svelte';
  import Data from '../components/Data.svelte';
  import CommandEntry from '../components/CommandEntry.svelte';
  import SandboxPicker from '../components/SandboxPicker.svelte';
  import { app, run } from '../lib/state.svelte.js';
  import { cell, numberOrNone } from '../lib/format.js';

  const KEEP = 20; // past commands kept on the page (in memory only: a reload starts clean)

  let command = $state('');
  let cwd = $state('');
  let session = $state('');
  let timeout = $state('');
  let stdin = $state('');
  let problem = $state('');
  let running = $state(false);
  let checking = $state(false);
  let history = $state([]); // newest first
  let counter = 0;
  let checkResult = $state(null);
  let shell = $state(null); // Result of commands.shell_info
  let resetOutcome = $state(null);

  const check = $derived(checkResult?.ok && checkResult.data && typeof checkResult.data === 'object' ? checkResult.data : null);
  const info = $derived(shell?.ok && shell.data && typeof shell.data === 'object' ? shell.data : null);
  const open = $derived(Array.isArray(info?.sessions?.open) ? info.sessions.open : []);

  // The sandbox changed: what we knew about the old one's sessions no longer applies.
  $effect(() => {
    app.sandbox;
    shell = null;
    resetOutcome = null;
    checkResult = null;
  });

  /** The arguments every command call shares, or '' after saying in `problem` what is wrong. */
  function basics() {
    problem = '';
    if (!command.trim()) {
      problem = 'Type a command first.';
      return null;
    }
    const args = { command };
    if (app.sandbox) args.sandbox = app.sandbox;
    if (cwd.trim()) args.cwd = cwd.trim();
    return args;
  }

  async function submit(event) {
    event.preventDefault();
    const args = basics();
    if (!args) return;
    const seconds = numberOrNone(timeout);
    if (seconds !== undefined) {
      if (!Number.isInteger(seconds) || seconds <= 0) {
        problem = 'The time limit must be a whole number of seconds above zero.';
        return;
      }
      args.timeout = seconds;
    }
    if (session.trim()) args.session = session.trim();
    if (stdin) args.stdin = stdin;
    running = true;
    checkResult = null;
    const result = await run('commands.run', args);
    running = false;
    history = [
      { id: ++counter, command, sandbox: app.sandbox, session: session.trim(), cwd: cwd.trim(), result, at: new Date() },
      ...history,
    ].slice(0, KEEP);
  }

  async function ask() {
    const args = basics();
    if (!args) return;
    checking = true;
    checkResult = await run('commands.check', args);
    checking = false;
  }

  function onKey(event) {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') submit(event);
  }

  function reuse(entry) {
    command = entry.command;
    cwd = entry.cwd;
    session = entry.session;
    document.getElementById('command')?.focus();
  }

  async function loadShell() {
    shell = await run('commands.shell_info', app.sandbox ? { sandbox: app.sandbox } : {});
  }
  async function reset(name) {
    const args = {};
    if (name) args.session = name;
    if (app.sandbox) args.sandbox = app.sandbox;
    resetOutcome = await run('commands.reset_session', args);
    await loadShell();
  }

  const verdict = (action) => (action === 'allow' ? 'badge-ok' : action === 'confirm' ? 'badge-warn' : 'badge-bad');
</script>

<div class="space-y-6">
  <div>
    <h1 class="h1">Terminal</h1>
    <p class="hint mt-1">Run a command in a sandbox. Ctrl+Enter runs it. Nothing runs without the sandbox server's own safety rules.</p>
  </div>

  <section class="card space-y-4" aria-labelledby="run-title">
    <h2 id="run-title" class="h2">Command</h2>
    <form class="space-y-3" onsubmit={submit}>
      <div>
        <label class="label" for="command">Command</label>
        <textarea id="command" class="textarea" rows="3" spellcheck="false" placeholder="ls -la" onkeydown={onKey} bind:value={command}></textarea>
      </div>
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <SandboxPicker id="term-sandbox" />
        <div>
          <label class="label" for="term-cwd">Folder</label>
          <input id="term-cwd" class="input" placeholder={info?.default_cwd || "the sandbox's working folder"} autocomplete="off" bind:value={cwd} />
        </div>
        <div>
          <label class="label" for="term-session">Shell session</label>
          <input id="term-session" class="input" placeholder="default" autocomplete="off" bind:value={session} />
        </div>
        <div>
          <label class="label" for="term-timeout">Time limit (seconds)</label>
          <input
            id="term-timeout"
            class="input"
            inputmode="numeric"
            placeholder={info?.limits ? `${info.limits.timeout_seconds}, up to ${info.limits.max_timeout_seconds}` : 'the server default'}
            bind:value={timeout}
          />
        </div>
      </div>
      <details>
        <summary class="hint cursor-pointer">Text for standard input</summary>
        <textarea id="term-stdin" class="textarea mt-2" rows="3" spellcheck="false" aria-label="Standard input" bind:value={stdin}></textarea>
      </details>
      {#if problem}<p role="alert" class="text-red-700 dark:text-red-300">{problem}</p>{/if}
      <div class="flex flex-wrap gap-2">
        <button class="btn btn-primary" type="submit" disabled={running}><Play size={16} /> {running ? 'Running…' : 'Run'}</button>
        <button class="btn" type="button" onclick={ask} disabled={checking || running}><ShieldCheck size={16} /> Check first</button>
      </div>
    </form>

    {#if checkResult}
      <div class="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800" aria-live="polite">
        {#if check}
          <div class="flex flex-wrap items-center gap-2">
            <span class="badge {verdict(check.action)}">Would {check.would ?? check.action}</span>
            {#if check.level}<span class="badge badge-neutral">risk {check.level}</span>{/if}
            {#if check.parsed_commands?.length}<span class="hint mono">{check.parsed_commands.join(' ')}</span>{/if}
          </div>
          {#if check.reasons?.length}
            <ul class="list-disc space-y-1 pl-5">
              {#each check.reasons as reason, i (i)}<li class="break-words">{reason}</li>{/each}
            </ul>
          {/if}
          {#each check.findings ?? [] as f, i (i)}
            <p class="hint break-words"><span class="font-medium">{f.rule}</span> ({f.level}): {f.message}</p>
          {/each}
          {#each [...(check.mode_violations ?? []), ...(check.notes ?? [])] as line, i (i)}
            <p class="hint break-words">{line}</p>
          {/each}
          {#if !check.reasons?.length && !check.findings?.length}<p class="hint">Nothing in it needs attention.</p>{/if}
        {:else}
          <Result result={checkResult} />
        {/if}
      </div>
    {/if}
  </section>

  <section class="card space-y-3" aria-labelledby="out-title">
    <div class="flex items-center justify-between gap-3">
      <h2 id="out-title" class="h2">Output</h2>
      {#if history.length}
        <button class="btn" onclick={() => (history = [])}><Eraser size={16} /> Clear</button>
      {/if}
    </div>
    {#if !history.length}
      <p class="hint">Nothing has run on this page yet.</p>
    {/if}
    {#each history as entry (entry.id)}
      <CommandEntry {entry} onreuse={reuse} />
    {/each}
  </section>

  <section class="card space-y-3" aria-labelledby="shell-title">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h2 id="shell-title" class="h2">Shell sessions</h2>
      <button class="btn" onclick={loadShell}><ListChecks size={16} /> {shell ? 'Refresh' : 'Show'}</button>
    </div>
    <p class="hint">A session remembers its folder and exported variables. Resetting one gives it a fresh shell; files stay.</p>
    {#if shell && !info}
      <Result result={shell} />
    {:else if info}
      <dl class="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2">
        <dt class="hint pt-0.5">sandbox</dt>
        <dd class="min-w-0 break-words">{info.target}</dd>
        <dt class="hint pt-0.5">mode</dt>
        <dd class="min-w-0 break-words">{info.mode}</dd>
        <dt class="hint pt-0.5">folder</dt>
        <dd class="mono min-w-0 break-all">{info.default_cwd}</dd>
        <dt class="hint pt-0.5">network</dt>
        <dd class="min-w-0">{cell(info.network)}</dd>
        {#if info.sessions}
          <dt class="hint pt-0.5">sessions</dt>
          <dd class="min-w-0">{cell(info.sessions.enabled)}{info.sessions.max != null ? `, up to ${info.sessions.max}` : ''}</dd>
        {/if}
      </dl>
      {#if info.limits}<Data data={info.limits} />{/if}

      {#if open.length}
        <ul class="list">
          {#each open as s (s.name)}
            <li class="list-row">
              <div class="min-w-0 space-y-1">
                <p class="font-medium break-all">{s.name}</p>
                <p class="hint break-words">
                  <span class="mono">{s.cwd}</span> · {s.commands} command{s.commands === 1 ? '' : 's'}{s.env_changed?.length ? ` · sets ${s.env_changed.join(', ')}` : ''}{s.env_unset?.length
                    ? ` · unsets ${s.env_unset.join(', ')}`
                    : ''}
                </p>
              </div>
              <button class="btn max-sm:self-start" onclick={() => reset(s.name)}><RotateCcw size={16} /> Reset</button>
            </li>
          {/each}
        </ul>
        <button class="btn" onclick={() => reset('')}>Reset all sessions of this sandbox</button>
      {:else}
        <p class="hint">No shell session is open in this sandbox.</p>
      {/if}

      {#if info.deny_list?.length || info.confirm_list?.length}
        <details>
          <summary class="hint cursor-pointer">Command rules</summary>
          <div class="mt-2 space-y-2">
            {#if info.deny_list?.length}<p class="hint break-words"><span class="font-medium">Refused:</span> <span class="mono">{info.deny_list.join(', ')}</span></p>{/if}
            {#if info.confirm_list?.length}<p class="hint break-words"><span class="font-medium">Ask a person first:</span> <span class="mono">{info.confirm_list.join(', ')}</span></p>{/if}
          </div>
        </details>
      {/if}
    {/if}
    <Result result={resetOutcome ? { ...resetOutcome, data: null } : null} />
  </section>
</div>
