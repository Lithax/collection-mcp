# mcp-router

One MCP server that fronts many. Add it as your single custom connector; it reaches every
server listed in `servers.json`.

## Run
    python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
    python router.py                      # http://172.17.0.1:10443/mcp by default (ROUTER_HOST, ROUTER_PORT)
    ROUTER_TRANSPORT=stdio python router.py   # for local stdio clients

Env vars: `ROUTER_CONFIG`, `ROUTER_HOST`, `ROUTER_PORT`, and these limits (defaults in brackets):

| variable | meaning |
|---|---|
| `ROUTER_AUTH` (`off`) | `off` or `required`. When `off` on a non-loopback `ROUTER_HOST`, a startup warning is logged |
| `ROUTER_AUTH_DIR` (`~/.config/mcp-router`) | directory holding `auth.json` and Ed25519 signing keys |
| `ROUTER_TUNNEL_SECRET` | optional bridge secret for `X-Tunnel-Secret` when running behind an authenticating proxy |
| `ROUTER_BRIDGE_IDENTITY` / `ROUTER_BRIDGE_CONNECTION` | principal used when only `X-Tunnel-Secret` is supplied (`owner` / `tunnel`) |
| `ROUTER_BASE_URL` | public base URL used when enabling built-in OAuth/OIDC sign-in |
| `ROUTER_NOTICE_PORT` / `ROUTER_NOTICE_SOCKET` | optional local-only listener (`127.0.0.1` or UNIX socket) for `POST /notice` |
| `ROUTER_NOTICE_HOST` (`127.0.0.1`) | loopback host for `ROUTER_NOTICE_PORT` (non-loopback refused) |
| `ROUTER_TIMEOUT` (60) | seconds to wait for one upstream call; a call that passes `timeout_seconds` waits longer (see Timeouts) |
| `ROUTER_MAX_TIMEOUT` (900) | ceiling for the above |
| `ROUTER_KEEPALIVE` (15) | seconds between progress pings while a call is slow, 0 = off |
| `ROUTER_MAX_CHARS` (20000) | text per result; the rest is cut |
| `ROUTER_MAX_IMAGE_CHARS` (7000000) | base64 characters per image/audio block (about 5 MB); bigger ones become a text note |
| `ROUTER_SESSION_IDLE` (14400) | seconds of silence after which a chat's upstream session is closed |
| `ROUTER_MAX_SESSIONS` (16) | chat sessions kept open per server (least recently used closed first) |
| `ROUTER_CALL_LOG` (off) | turns the call log on: `on` writes `<repo>/.collab/router-calls.log` (not `calls.log`: that name is the sandbox's per-project log), a path writes that file; `off` (also `0`, `false`, `no`, `none`) or unset leaves it off (see Call log) |
| `ROUTER_CALL_LOG_MAX` (5000000) | bytes after which the log is moved to `<file>.1` and started again |
| `ROUTER_SKILLS` (on) | `off` (also `0`, `false`, `no`, `none`) stops serving the router's own skills: no `skills/list`, no `read_skill` (see Skills) |

## Add servers from the command line
Point the CLI at something that's already running; it works out the rest.

    python router.py add 127.0.0.1:9000                  # finds /mcp or /sse, detects http vs sse
    python router.py add https://host/some/path -y       # -y: never prompt, take defaults
    python router.py add --stdio -- npx -y some-pkg /dir # launches it to scan it
    python router.py list
    python router.py remove NAME

What `add` does: probes the endpoint, detects streamable HTTP vs legacy SSE, detects whether
auth is needed, connects, lists the tools, flags destructive-looking ones (using the server's
own `readOnlyHint`/`destructiveHint` annotations plus name heuristics like `delete_*`, `exec`,
`write_*`) and offers to put them in `deny_tools`. It asks only for what it can't infer: a
credential if the server returns 401, a name, a description. Then it shows the entry and asks
before saving (atomic write, previous file kept as `servers.json.bak`).

Useful flags: `--name`, `--description`, `--header 'Name: value'`, `--env KEY=VALUE` (stdio),
`--allow GLOB` / `--deny GLOB`, `--allow-all`, `--disabled`, `--force`, `--dry-run`, `--config PATH`.

**Secrets:** tokens are stored as `${ENV_VAR}` references, never plaintext (unless
`--inline-secret`), and the CLI tells you what to `export` where the router runs. Prefer the
interactive hidden prompt or an already-exported variable
(`--header 'Authorization: Bearer ${MY_TOKEN}'`) over typing a token in a command line, since
that lands in your shell history. Servers that only support OAuth (no static token) aren't
supported yet.

To try it: `python demo_upstream.py http 9000` in one terminal, then
`python router.py add 127.0.0.1:9000` in another.

## Identities, ACL tokens, and handles

With `ROUTER_AUTH=required`, every request must carry credentials: an `mcpr_...` ACL token, a
JWT signed by a configured `trusted_issuers` entry (including `X-Identity-Assertion`), a token
issued by the built-in OAuth/OIDC provider, or `X-Tunnel-Secret` when configured.

Manage the store in `~/.config/mcp-router/auth.json` via `python router.py auth ...`:

    python router.py auth key show                        # Ed25519 public key PEM for upstreams (e.g. sandbox)
    python router.py auth identity set alice --grant 'sandbox.*' --grant '-sandbox.sandbox_destroy' --account github:173831442
    python router.py auth connection set alice claude-work --profile vibecoding --grant 'sandbox.*'
    python router.py auth profile set vibecoding --expose 'sandbox.run_command' --exposable 'sandbox.*' --alias edit=sandbox.edit_file
    python router.py auth token create alice claude-work --ttl 30d --label laptop
    python router.py auth token create alice events --use events --grant 'events.read' --ttl 90d
    python router.py auth token create alice local-hook --use notice --grant 'notice.push' --ttl 90d
    python router.py auth token revoke <jti>
    python router.py auth setting set expose_hint_after 3
    python router.py auth handle list

- **Layer narrowing:** grants use `server.tool` globs (`-pattern` denies; deny wins, default deny). Effective access is `servers.json` (`allow_tools`/`deny_tools`) ∩ identity grants ∩ connection grants ∩ optional token grants.
- **Upstream sessions & assertions:** upstream sessions are pooled by `(server, identity, connection, chat_scope)`. On every upstream call the router stamps a short-lived Ed25519 JWT (`X-Router-Identity` header on HTTP, `_meta["router_identity"]` on stdio) carrying `sub` (identity), `con` (connection), `profile`, and optional `handle`.
- **Chat handles (`open()`):** the router mints `rh_...` handles bound to `(identity, connection)`, verifies ownership on calls, strips `handle` when the upstream tool schema does not accept it, and puts it into the signed identity assertion so stateless/shared connectors can keep per-chat defaults and shell sessions isolated.

## Tools
| tool | purpose |
|---|---|
| `open()` | mint a chat handle bound to your identity and connection |
| `list_servers` | visible upstreams with `advertised` vs `callable_count` |
| `describe(server, tool?)` | advertised vs callable tools on `server`, or one tool's schema and lease status |
| `call(tool, arguments?, server?, handle?)` | stateless call: resolves exact > advertised/alias > unique callable, validates JSON schema, renews matching lease |
| `expose(server, tools)` | lease `exposable` tools on `server` for this connection (~15 min idle TTL); returns `native` (`ttl_ms`) if listening, else `in-band` schemas |
| `hide(server, tools?)` | release expose leases on `server` for this connection (base profile tools remain) |
| `restart_server(server)` | drop your connection's cached upstream session(s) (or all sessions + stdio process when `auth=off`) |
| `read_skill(name?, file?)` | read shipped skills (`router`, `sandbox`, `sandbox-collab`) or opt-in hash-pinned upstream skills (`server/skill`) |
| `list_tools` / `describe_tool` / `call_tool` | classic discovery & invocation tools |
| `forward(server, tools, enable)` | legacy global forwarding (only when `ROUTER_AUTH=off`; disabled when auth is on) |

## Per-connection visibility, profiles & leases
When `ROUTER_AUTH=required`:
- A connection's native `tools/list` contains the router meta-tools plus `profile.expose` plus any active connection **leases** (filtered by the caller's grants). `ListToolsResult.ttl_ms` is set to the nearest lease expiry when active leases exist.
- Static profile aliases (`alias = {"edit": "sandbox.edit_file"}`) always resolve inside `call()`, and appear in native `tools/list` only when `alias_expose = true`. Startup refuses aliases colliding with router meta-tools.
- Connections with a live listener (WebSocket `/events` or stdio stream) receive `native` tool refreshes and `tools/list_changed`; other connections get `in-band` schemas from `expose` to invoke via `call()`.
- `expose_hint_after` (e.g. `3`) appends a one-time hint after repeated unexposed `call()` invocations; `auto_expose` (per profile, off by default) automatically leases frequently used tools only on listening connections.

## Notices, Refresh Events & Admin REST API

- **Notice / Push API (local-only):** start with `ROUTER_NOTICE_PORT=10444` (loopback only) or `ROUTER_NOTICE_SOCKET=/tmp/router-notice.sock`. External/upstream local hooks with a `use="notice"` token (`notice.push` grant) can `POST /notice` (`scope`: `connection` or `handle`, `text` <= 200 chars, `ttl_s` 1..3600, optional `key`, `source`). Notices are popped once and appended to the matching scope's next tool result. Eligible servers opt in with `"notices": true` in `servers.json`. The `notices.notify()` helper is a silent no-op when unconfigured.
- **Refresh events (`/events`):** a `use="events"` token (`events.read` grant) exchanges `POST /events/ticket` for a single-use 60 s ticket and opens `WebSocket /events?ticket=...&after=<rev>` (JSON heartbeats every 20 s; emits `tool_refresh` with `{connection}` and no tool data) or falls back to `GET /events?after=<rev>&wait=25`. Configured webhooks (`auth.json` settings `webhooks` and `revocation_push_url`) receive HMAC-SHA256 (`X-Router-Signature`) and Ed25519 (`X-Router-Signature-JWT`) signed payloads.
- **Admin REST & key discovery:** `GET /.well-known/router-public-key` serves the Ed25519 PEM. With a `use="admin"` token: `/admin/identities`, `/admin/identities/{name}`, `/admin/identities/{id}/connections/{name}`, `/admin/profiles`, `/admin/profiles/{name}`, `/admin/tokens`, `/admin/tokens/{jti}/revoke`, `/admin/revocations`, `/admin/servers`, `/admin/servers/{name}/manifest`.
- **Trusted-issuer JWTs & built-in OAuth/OIDC:** configure `trusted_issuers` in `auth.json` settings (`public_key` / `public_key_file` / `jwks_url`, `issuer`, `audience`, `account_prefix` / `account_claim`) to accept signed assertions from an authenticating reverse proxy/Worker. For direct connectors without an authenticating edge proxy, configure `ROUTER_BASE_URL` + `oauth.github` or `oauth.oidc` in `auth.json` settings to mount FastMCP's `GitHubProvider` / `OIDCProxy` inside `MultiAuth` with router account allowlisting.

Tests: `python -m pytest tests -q`, and `python tests/smoke_http.py` (starts a throwaway router over HTTP).

## Skills: the router serves its own guide
`skills/` holds lean shipped skills (`router`, `sandbox`, `sandbox-collab`) that stay in sync with the code:

- **Over MCP.** Clients speaking SEP-2640 (`skills/list`, `skills/get`) discover them automatically via `SkillsDirectoryProvider`; they are also resources (`skill://<name>/SKILL.md`).
- **`read_skill(name?, file?)`.** Works for every client. Upstream servers may expose skills only when explicitly hash-pinned in `servers.json`: `"skills": {"enable": true, "pins": {"skill-name": "sha256:..."}}`. Unpinned or mismatched upstream skills are refused.
- `ROUTER_SKILLS=off` disables both MCP skills and `read_skill`.

## Sessions, media, approvals, timeouts & call log
- Upstream HTTP sessions (`"sessions": "auto"` | `"per_client"` | `"shared"`) isolate callers by `(server, identity, connection, chat_scope)`.
- Text results cap at `ROUTER_MAX_CHARS`; images/audio pass through up to `ROUTER_MAX_IMAGE_CHARS`.
- Upstream MCP elicitations pass through to elicitation-capable clients.
- `timeout_seconds` extends the wait up to `ROUTER_MAX_TIMEOUT` (900 s), sending `ROUTER_KEEPALIVE` progress pings while waiting.
- `ROUTER_CALL_LOG=on` writes redacted one-line audit summaries (never results or secret values) to `.collab/router-calls.log`.
- `allow_tools` / `deny_tools` globs in `servers.json` remain the global ceiling across all identities; upstream outputs and notices are untrusted data.

