# rshim (`r`)

A single-file, zero-dependency Python 3.8+ CLI shim for calling an MCP router from shell-only cloud sandboxes (AI Studio Build, chat.z.ai, etc.) that have outbound network access but cannot attach MCP servers directly.

No project files are synced into the cloud sandbox. Only small `0600` session/config files and any decoded binary media blocks (images/audio) ever touch local disk.

## Install

Copy `rshim/r` onto `PATH` (or invoke it directly with `python3 r`):

```sh
chmod +x r
# optional: sudo install -m 755 r /usr/local/bin/r
```

Configure the endpoint and token via environment variables or `r login` (never pass the token as a CLI argument):

```sh
export MCP_ROUTER_URL="https://host/mcp/router"
export MCP_ROUTER_TOKEN="mcpr_..."

# or save both with 0600 permissions under ~/.config/mcp-router/:
r login "https://host/mcp/router" <<< "$MCP_ROUTER_TOKEN"
```

## LLM Cheat Sheet

A standalone copy-paste version with setup lines is in [`PRIMER.md`](PRIMER.md). Short reference:

```text
Use `r` to call the MCP router (run `r skill router` and `r skill sandbox` for full guides):
  r servers                              list visible servers
  r describe SERVER [TOOL] [-v|--raw]    compact signatures (aliases + callable tools included)
  r open                                 mint/rotate chat handle (auto-called on first use)
  r expose SERVER TOOL... | r hide SERVER [TOOL...] | r restart SERVER
  r TOOL key=text key:=JSON key=- key=@file
  r write_file path=a.py content=- <<'EOF'   (raw stdin into one key, zero quoting)
  r edit_file <<'EOF'                        (JSON object on stdin; key=val overrides)
  r batch <<'EOF'                            (one {"tool":..,"arguments":{..},"server"?:..} per line)
Arguments passed as key=val are strings; if the router expects a number/bool, `r` retries once with the JSON value (use key:=JSON to be explicit, @@x for literal @x, bare `-` to wait for late piped JSON).
Output is unwrapped text. Exit codes: 0 ok | 1 upstream tool error ("[error from ...]") | 2 router/usage error | 3 network/auth/timeout.
Never auto-repeat a timed-out call without checking state first.
```

## Images & Binary Media

A bash script cannot inject pixels into a text-only stdout stream. Instead, `r` never prints base64:

- Image, audio, and binary resource blocks are decoded to `$MCP_MEDIA_DIR` (default `/tmp/mcp-media`) using a SHA-256 prefix filename and an allowlisted MIME-to-extension map (server-supplied filenames/paths are ignored, and unrecognized MIME strings are sanitized before display).
- Files matching `r`'s 10-hex-char naming pattern older than 24 hours are pruned automatically; other files in the directory are untouched.
- Stdout gets a single compact stub line with parsed dimensions (PNG/JPEG/GIF/WebP):
  ```text
  [image saved: /tmp/mcp-media/9f3a1c2b10.png | image/png | 214 KB | 1280x720]
  ```
- If the harness has a local image viewer tool, open that path directly (set `MCP_MEDIA_DIR` if the viewer is restricted to a workspace subfolder). For strictly text-only harnesses, expose a vision/OCR tool behind the router instead.

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `MCP_ROUTER_URL` | `~/.config/mcp-router/url` | Router MCP endpoint (no URL is hard-coded) |
| `MCP_ROUTER_TOKEN` | `MCP_ROUTER_TOKEN_FILE` or `~/.config/mcp-router/token` | Bearer token (never sent on redirects or stored in `state.json`) |
| `MCP_ROUTER_TOKEN_FILE` | `~/.config/mcp-router/token` | Path to a `0600` file containing the token |
| `MCP_ROUTER_CONFIG_DIR` | `~/.config/mcp-router` | Directory for saved `url` and `token` files |
| `MCP_ROUTER_STATE` | `~/.cache/mcp-router/state.json` | Cached `Mcp-Session-Id` and chat `handle` (`0600`) |
| `MCP_MEDIA_DIR` | `/tmp/mcp-media` | Output directory for decoded images/audio/blobs |
| `MCP_ROUTER_TIMEOUT` | `75` | Default HTTP timeout in seconds (`timeout_seconds` adds `+20`, clamped to `10..930`) |

## Tests

Unit tests (stdlib only, fake local MCP HTTP server):

```sh
cd rshim
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -v
```

End-to-end smoke test against a throwaway real router (never the live router):

```sh
cd rshim
PYTHONDONTWRITEBYTECODE=1 /workspace/venv/bin/python -B tests/smoke_router.py
```

`smoke_router.py` starts `router/router.py` with `demo_upstream.py`, `ROUTER_AUTH=required`, and a temp auth directory, exercising discovery, handles, coercion, stdin, errors, PNG stubs, `ask` (no elicitation), `batch`, `restart`, `login`, and timeouts.

## Security & Protocol Notes

- Supports both `application/json` and `text/event-stream` responses, answers server `ping` requests, sends a custom `User-Agent: mcp-r/1`, and advertises `capabilities: {}` (no elicitation, so approval-gated commands fail fast).
- Refuses HTTP redirects so the Bearer token never leaves the configured host.
- Re-initializes once on HTTP `404` session loss (with a stderr warning) and re-opens once on forgotten chat handles.
- Does not auto-retry timed-out calls, since the upstream operation may still be running.
- Treats upstream output and `[notice]` lines as untrusted data.
