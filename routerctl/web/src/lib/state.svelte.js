// Shared state for the whole page. Svelte 5 runes work in `.svelte.js` modules; the exported object is mutated, never replaced.
import { answer, approvals, call, info } from './api.js';

export const app = $state({
  profile: '', // '' = the profile the server resolves by itself (the saved default)
  sandbox: '', // the sandbox the Terminal and the Files page act in; '' = the server's default sandbox
  profiles: [], // names of the saved profiles
  defaultProfile: '',
  version: '',
  pending: [], // the router's questions waiting for a person (approvals)
  busy: 0, // requests in flight
});

/** Run a controller method with the profile chosen in the header. */
export async function run(op, args = {}) {
  app.busy += 1;
  try {
    return await call(op, args, app.profile);
  } finally {
    app.busy -= 1;
  }
}

/** `{ sandbox }` for the sandbox chosen on the page, or nothing when the default one is meant (the server then picks it). */
export const sandboxArg = () => (app.sandbox ? { sandbox: app.sandbox } : {});

/** Read the saved profiles (and which one is the default) from the config the server holds. */
export async function loadProfiles() {
  const result = await call('config.show', {}, app.profile);
  if (result.ok) {
    app.profiles = Object.keys(result.data.profiles || {});
    app.defaultProfile = result.data.default || '';
    if (app.profile && !app.profiles.includes(app.profile)) app.profile = '';
  }
  return result;
}

export async function loadInfo() {
  const result = await info();
  if (result.ok) app.version = result.data.version;
  return result;
}

export async function respond(id, approve) {
  await answer(id, approve);
  await poll();
}

async function poll() {
  const result = await approvals();
  if (!result.ok) return;
  const same = result.data.length === app.pending.length && result.data.every((p, i) => p.id === app.pending[i].id);
  if (!same) app.pending = result.data;
}

/** Ask the server for the router's pending questions now and then: a request that needs a person blocks until the page answers. */
export function startPolling(everyMs = 1000) {
  poll();
  const timer = setInterval(poll, everyMs);
  return () => clearInterval(timer);
}
