// Pure token permission inspection mirroring router/rauth.py's 3-layer grant model:
// identity grants -> connection grants (optional narrowing) -> token grants (optional narrowing).
// Tested without a browser in tests/tokens.test.mjs.

/** '-sandbox.delete_*' -> { deny: true, server: 'sandbox', tool: 'delete_*' }. No dot means all tools of that server. */
export function splitGrant(pattern) {
  const raw = String(pattern ?? '');
  const deny = raw.startsWith('-');
  const body = deny ? raw.slice(1) : raw;
  const dot = body.indexOf('.');
  if (dot < 0) return { deny, server: body, tool: '*' };
  return { deny, server: body.slice(0, dot), tool: body.slice(dot + 1) };
}

/** Case-sensitive glob matcher matching Python's fnmatch.fnmatchcase for *, ?, and [...] classes. */
export function globToRegExp(glob) {
  const s = String(glob ?? '');
  let out = '^';
  let i = 0;
  while (i < s.length) {
    const ch = s[i++];
    if (ch === '*') {
      out += '.*';
    } else if (ch === '?') {
      out += '.';
    } else if (ch === '[') {
      let j = i;
      if (j < s.length && s[j] === '!') j += 1;
      if (j < s.length && s[j] === ']') j += 1;
      while (j < s.length && s[j] !== ']') j += 1;
      if (j >= s.length) {
        out += '\\[';
      } else {
        let stuff = s.slice(i, j).replace(/\\/g, '\\\\');
        if (stuff.startsWith('!')) stuff = `^${stuff.slice(1)}`;
        else if (stuff.startsWith('^')) stuff = `\\${stuff}`;
        out += `[${stuff}]`;
        i = j + 1;
      }
    } else {
      out += ch.replace(/[.+^${}()|[\]\\]/g, '\\$&');
    }
  }
  out += '$';
  return new RegExp(out);
}

export function globMatches(pattern, text) {
  return globToRegExp(pattern).test(String(text ?? ''));
}

export function matchAny(patterns, server, tool) {
  if (!Array.isArray(patterns)) return false;
  for (const p of patterns) {
    const { deny, server: s, tool: t } = splitGrant(p);
    if (!deny && s && t && globMatches(s, server) && globMatches(t, tool)) return true;
  }
  return false;
}

/** Exact mirror of router/rauth.py layer_allows: deny wins, nothing matching = denied. */
export function layerAllows(layer, server, tool) {
  if (!Array.isArray(layer)) return false;
  for (const p of layer) {
    const { deny, server: s, tool: t } = splitGrant(p);
    if (deny && s && t && globMatches(s, server) && globMatches(t, tool)) return false;
  }
  return matchAny(layer, server, tool);
}

/** Exact mirror of router/rauth.py layer_sees: could this layer allow any tool of `server`? */
export function layerSees(layer, server) {
  if (!Array.isArray(layer)) return false;
  for (const p of layer) {
    const { deny, server: s, tool: t } = splitGrant(p);
    if (deny && t === '*' && globMatches(s, server)) return false;
  }
  for (const p of layer) {
    const { deny, server: s } = splitGrant(p);
    if (!deny && globMatches(s, server)) return true;
  }
  return false;
}

function describeLayerGrants(kind, grants) {
  if (kind === 'identity') {
    const list = Array.isArray(grants) ? grants : [];
    if (!list.length) return { mode: 'empty', grants: [], summary: 'None (blocks everything)' };
    if (list.length === 1 && list[0] === '*') return { mode: 'all', grants: list, summary: 'Everything (*)' };
    return { mode: 'scoped', grants: list, summary: `${list.length} ${list.length === 1 ? 'rule' : 'rules'}` };
  }
  if (!Array.isArray(grants)) {
    return { mode: 'inherit', grants: null, summary: 'No narrowing (inherits above)' };
  }
  if (!grants.length) {
    return { mode: 'empty', grants: [], summary: 'Empty list (blocks everything)' };
  }
  if (grants.length === 1 && grants[0] === '*') {
    return { mode: 'inherit', grants: ['*'], summary: 'All allowed above (*)' };
  }
  return { mode: 'scoped', grants, summary: `Narrowed (${grants.length} ${grants.length === 1 ? 'rule' : 'rules'})` };
}

/** Compute the full 3-layer permission breakdown and effective access summary for one token. */
export function inspectToken(token, connection = null, identity = null, catalog = []) {
  const use = String(token?.use || 'mcp');
  const identKnown = identity ? identity.known !== false : true;
  const identDisabled = Boolean(identity?.disabled);
  const connDisabled = Boolean(connection?.disabled);
  const tokenState = String(token?.state || (token?.revoked ? 'revoked' : 'active'));

  const identGrants = identKnown && Array.isArray(identity?.grants) ? identity.grants : [];
  const connGrants = Array.isArray(connection?.grants) ? connection.grants : null;
  const tokenGrants = Array.isArray(token?.grants) && token.grants.length ? token.grants : null;

  const activeLayers = [identGrants];
  if (connGrants !== null) activeLayers.push(connGrants);
  if (tokenGrants !== null) activeLayers.push(tokenGrants);

  const allows = (server, tool) => identKnown && !identDisabled && !connDisabled && activeLayers.every((l) => layerAllows(l, server, tool));
  const sees = (server) => identKnown && !identDisabled && !connDisabled && activeLayers.every((l) => layerSees(l, server));

  // Ignore lifecycle for "what would the grants allow" preview on expired/revoked tokens,
  // while still clearly flagging why the token cannot currently authenticate.
  const grantsAllow = (server, tool) => identKnown && activeLayers.every((l) => layerAllows(l, server, tool));
  const grantsSee = (server) => identKnown && activeLayers.every((l) => layerSees(l, server));

  const blockers = [];
  if (tokenState === 'revoked') blockers.push('This token has been revoked and cannot sign in.');
  else if (tokenState === 'expired') blockers.push('This token has expired and cannot sign in.');
  if (!identKnown) blockers.push('Its identity no longer exists on the router.');
  else if (identDisabled) blockers.push(`Identity “${identity?.name ?? token?.identity}” is currently disabled.`);
  if (connDisabled) blockers.push(`Connection “${connection?.name ?? token?.connection}” is currently disabled.`);

  const layers = [
    {
      key: 'identity',
      label: `Identity: ${identity?.name ?? token?.identity ?? '(unknown)'}`,
      disabled: identDisabled || !identKnown,
      ...describeLayerGrants('identity', identKnown ? identGrants : []),
    },
    {
      key: 'connection',
      label: `Connection: ${connection?.name ?? token?.connection ?? '(unknown)'}`,
      disabled: connDisabled,
      ...describeLayerGrants('connection', connGrants),
    },
    {
      key: 'token',
      label: `Token: ${token?.id ?? ''}`,
      disabled: tokenState !== 'active',
      ...describeLayerGrants('token', tokenGrants),
    },
  ];

  const base = {
    use,
    tokenState,
    effectiveActive: blockers.length === 0,
    blockers,
    layers,
    allows,
    admin: null,
    servers: [],
    summary: { allowedTools: 0, totalTools: 0, allowedServers: 0, totalServers: 0, unreadServers: 0 },
  };

  if (use === 'admin') {
    const read = grantsAllow('admin', 'read');
    const write = grantsAllow('admin', 'write');
    base.admin = { read, write };
    base.note = 'Admin tokens call /admin/* routes only. Upstream server grants do not apply.';
    return base;
  }

  if (use === 'events') {
    base.note = 'Event tokens subscribe to router event streams only and cannot call MCP tools or admin APIs.';
    return base;
  }

  if (use === 'notice') {
    base.note = 'Notice tokens push upstream server notices only and cannot call MCP tools or admin APIs.';
    return base;
  }

  // MCP token: evaluate every server and tool in the router catalog
  const servers = [];
  let allowedTools = 0;
  let totalTools = 0;
  let allowedServers = 0;
  let unreadServers = 0;

  for (const srv of Array.isArray(catalog) ? catalog : []) {
    if (!srv?.name) continue;
    const tools = Array.isArray(srv.tools) ? srv.tools : [];
    const loaded = Boolean(srv.loaded);
    const couldSee = grantsSee(srv.name);

    if (!loaded) {
      if (couldSee) unreadServers += 1;
      servers.push({
        name: srv.name,
        loaded: false,
        disabled: Boolean(srv.disabled),
        toolCount: 0,
        allowedTools: [],
        deniedTools: [],
        status: couldSee ? 'unloaded_allowed' : 'unloaded_blocked',
      });
      continue;
    }

    const ok = [];
    const no = [];
    for (const tool of tools) {
      const tName = typeof tool === 'string' ? tool : tool?.name;
      if (!tName) continue;
      if (grantsAllow(srv.name, tName)) ok.push(tName);
      else no.push(tName);
    }
    totalTools += ok.length + no.length;
    allowedTools += ok.length;
    if (ok.length > 0 || (ok.length === 0 && no.length === 0 && couldSee)) allowedServers += 1;

    let status = 'none';
    if (ok.length > 0 && no.length === 0) status = 'all';
    else if (ok.length > 0) status = 'partial';
    else if (tools.length === 0 && couldSee) status = 'all';

    servers.push({
      name: srv.name,
      loaded: true,
      disabled: Boolean(srv.disabled),
      toolCount: ok.length + no.length,
      allowedTools: ok,
      deniedTools: no,
      status,
    });
  }

  base.servers = servers;
  base.summary = {
    allowedTools,
    totalTools,
    allowedServers,
    totalServers: servers.length,
    unreadServers,
  };
  base.note = 'Router meta-tools (servers, describe, call, expose, hide, skill) are always available to MCP tokens and scoped by the upstream grants above.';
  return base;
}
