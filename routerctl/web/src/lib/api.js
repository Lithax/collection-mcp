// The only place the page talks to the server. Every call answers with the Result the controllers produced:
// { ok, kind, data, message, hint, exit_code, notes }. A failed Result is an answer, not an exception.

function failure(message, hint = '', exit_code = 4) {
  return { ok: false, kind: 'error', data: null, message, hint, exit_code, notes: [] };
}

async function send(path, init) {
  let response;
  try {
    response = await fetch(path, { credentials: 'same-origin', ...init });
  } catch {
    return failure('Cannot reach the routerctl web server.', 'Is `routerctl web` still running?');
  }
  try {
    return await response.json();
  } catch {
    if (response.status === 401) {
      return failure('The session key is missing.', 'Open the address that `routerctl web` printed: it carries the key.', 3);
    }
    return failure(`The server answered ${response.status} without a result.`);
  }
}

/** Run one controller method, e.g. call('sandboxes.list') or call('router.tools', { server: 'sandbox' }, 'admin'). */
export function call(op, args = {}, profile = null) {
  return send('/api/call', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ op, args, profile: profile || undefined }),
  });
}

export const info = () => send('/api/info');
export const approvals = () => send('/api/approvals');
export const answer = (id, approve) =>
  send(`/api/approvals/${encodeURIComponent(id)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approve }),
  });
